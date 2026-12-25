"""Counterfactual "shadow allowed" samples.

When the macro gate blocks a triggered entry there is no forward return to judge
the trend rule.  This module copies those blocked-but-triggered decisions into
``signals.shadow_signal`` and records their 1/3/5/10/20-session outcomes with the
same execution model as ``decision_outcome``.

Validation only: nothing here is notified, counted in production statistics or
fed to the record chain.
"""

from __future__ import annotations

import datetime as dt
from bisect import bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from qp.market.kline import KlineFetcher
from qp.models.market import TradingDay
from qp.models.signals import EodRun, ShadowOutcome, ShadowSignal, TargetDecision
from qp.signals.chain_base import scheduled_run_ids
from qp.signals.entry_basis import entry_conflict, entry_gaps
from qp.signals.eod import now_cst
from qp.signals.outcomes import (
    DEFAULT_HISTORY_DAYS,
    DETAIL_LIMIT,
    HORIZONS,
    WINDOW_CALENDAR,
    OutcomeSettings,
    evaluate_decision,
    weekday_calendar_holes,
)
from qp.signals.return_roles import COUNTERFACTUAL_UNGATED, stamp
from qp.signals.shadow_quotes import Series, SettlementWindow, fetch_series, select_series, settlement_window

_COLUMNS = [
    "decision_date",
    "code",
    "name",
    "sector",
    "source_decision_id",
    "source_run_id",
    "risk_level",
    "reason_code",
    "raw_trigger_count",
    "raw_signals",
    "reference_close",
]


def _blocked_trigger() -> ColumnElement[bool]:
    return and_(
        EodRun.status.in_(("success", "partial")),
        EodRun.decision_date == TargetDecision.decision_date,
        TargetDecision.decision_state == "blocked",
        TargetDecision.raw_trigger_count > 0,
        TargetDecision.data_status == "ok",
    )


def _matches_source() -> ColumnElement[bool]:
    """A legacy copy may lack a run marker, but its source FK must still agree."""
    return and_(
        ShadowSignal.source_decision_id == TargetDecision.id,
        ShadowSignal.decision_date == TargetDecision.decision_date,
        ShadowSignal.code == TargetDecision.code,
        or_(ShadowSignal.source_run_id.is_(None), ShadowSignal.source_run_id == TargetDecision.run_id),
    )


def active_sample_ids(*, run_ids: list[int] | None = None) -> Select[tuple[int]]:
    """Restrict shared readers to the source decision of the effective scheduled attempt.

    Window reports pass the attempt visible at their historical cutoff. A
    legacy sample without a run marker can still prove its origin via its FK.
    """
    return (
        select(ShadowSignal.id)
        .join(TargetDecision, _matches_source())
        .join(EodRun, EodRun.run_id == TargetDecision.run_id)
        .where(
            EodRun.run_id.in_(scheduled_run_ids(dt.date.max) if run_ids is None else run_ids),
            _blocked_trigger(),
        )
        .correlate(None)
    )


def record(session: Session, *, since: dt.date | None = None, decision_date: dt.date | None = None) -> dict[str, Any]:
    """Copy blocked-but-triggered decisions of the last scheduled attempt per date.

    Each source decision has its own idempotent sample and outcome history.
    """
    # Select before checking status. A later failed or skipped timer must
    # not restore a superseded sample, even when it produced no decisions.
    latest = scheduled_run_ids(decision_date or dt.date.max)
    selectable = (
        select(
            TargetDecision.decision_date,
            TargetDecision.code,
            TargetDecision.name,
            TargetDecision.sector,
            TargetDecision.id,
            TargetDecision.run_id,
            TargetDecision.risk_level,
            TargetDecision.reason_code,
            TargetDecision.raw_trigger_count,
            TargetDecision.raw_signals,
            TargetDecision.reference_close,
        )
        .join(EodRun, EodRun.run_id == TargetDecision.run_id)
        .where(EodRun.run_id.in_(latest), _blocked_trigger())
    )
    if since is not None:
        selectable = selectable.where(TargetDecision.decision_date >= since)
    if decision_date is not None:
        selectable = selectable.where(TargetDecision.decision_date == decision_date)
    stmt = (
        pg_insert(ShadowSignal)
        .from_select(_COLUMNS, selectable)
        .on_conflict_do_nothing(index_elements=["source_decision_id"])
        .returning(ShadowSignal.id)
    )
    inserted = len(session.execute(stmt).all())
    total = session.scalar(select(func.count()).select_from(active_sample_ids().subquery()))
    return {"ok": True, "inserted": inserted, "total": total}


@dataclass
class _Calendar:
    status: str
    days: list[dt.date]
    windows: dict[dt.date, list[dt.date] | None]
    holes: list[dt.date]


def _sample_calendar(session: Session, decision_dates: Iterable[dt.date], as_of: dt.date) -> _Calendar:
    """Prove each holding window once, sharing calendar reads across all decisions."""
    dates = set(decision_dates)
    if not dates:
        return _Calendar("ready", [], {}, [])
    first = session.scalar(select(func.min(TradingDay.date)).where(TradingDay.origin == "qp"))
    windows: dict[dt.date, list[dt.date] | None] = dict.fromkeys(dates)
    covered = {day for day in dates if first is not None and day >= first}
    if not covered:
        return _Calendar("missing", [], windows, [])
    start = min(covered)
    days = list(
        session.scalars(
            select(TradingDay.date)
            .where(
                TradingDay.origin == "qp",
                TradingDay.is_open.is_(True),
                TradingDay.date > start,
                TradingDay.date <= as_of,
            )
            .order_by(TradingDay.date)
        )
    )
    holes = weekday_calendar_holes(session, start=start, as_of=as_of)
    relevant: set[dt.date] = set()
    for day in covered:
        index = bisect_right(days, day)
        window = days[index : index + max(HORIZONS)]
        # After the last exit, an absent weekday can no longer shift this decision.
        end = window[-1] if len(window) == max(HORIZONS) else as_of
        left, right = bisect_right(holes, day), bisect_right(holes, end)
        if left < right:
            relevant.update(holes[left : min(right, left + DETAIL_LIMIT)])
        else:
            windows[day] = window
    status = "ready" if days else "not_mature"
    if relevant:
        status = "incomplete"
    if covered != dates:
        status = "missing"
    return _Calendar(status, days, windows, sorted(relevant)[:DETAIL_LIMIT])


def _incomplete_samples(as_of: dt.date) -> Select[tuple[int, dt.date, Sequence[int]]]:
    # Project the effective-source join directly. Re-checking every ID against
    # that same table can cause a nested scan per sample after a large backfill.
    return (
        active_sample_ids()
        .with_only_columns(ShadowSignal.id, ShadowSignal.decision_date, func.array_agg(ShadowOutcome.horizon_sessions))
        .outerjoin(
            ShadowOutcome,
            and_(ShadowOutcome.shadow_id == ShadowSignal.id, ShadowOutcome.horizon_sessions.in_(HORIZONS)),
        )
        .where(ShadowSignal.decision_date < as_of)
        .group_by(ShadowSignal.id, ShadowSignal.decision_date)
        .having(func.count(ShadowOutcome.id) < len(HORIZONS))
    )


def _incomplete_sample_dates(session: Session, *, as_of: dt.date = dt.date.max) -> list[dt.date]:
    return list(session.scalars(_incomplete_samples(as_of).with_only_columns(ShadowSignal.decision_date).distinct()))


def _pending(session: Session, *, as_of: dt.date, limit: int) -> tuple[_Calendar, list[ShadowSignal]]:
    # Inspect only IDs and maturity metadata before limiting. A cap on candidates
    # would hide current maturities behind indefinitely unfillable old positions.
    candidates = session.execute(_incomplete_samples(as_of).order_by(ShadowSignal.id)).all()
    calendar = _sample_calendar(session, (day for _, day, _ in candidates), as_of)
    if not calendar.days:
        return calendar, []
    fresh: list[int] = []
    backlog: list[int] = []
    for sid, day, completed in candidates:
        window = calendar.windows.get(day)
        if not window:
            continue
        due = [window[h - 1] for h in HORIZONS if h <= len(window) and h not in completed]
        if due:
            (fresh if due[-1] == calendar.days[-1] else backlog).append(sid)

    # Reserve up to half the run for newly due samples. Rotate the remaining
    # budget by trading session so old failures cannot pin the queue forever.
    capacity = max(1, int(limit))
    reserved = min(len(fresh), (capacity + 1) // 2)
    chosen = fresh[:reserved]
    backlog.extend(fresh[reserved:])
    slots = capacity - reserved
    if len(backlog) > slots:
        cursor = (len(calendar.days) * slots) % len(backlog)
        backlog = backlog[cursor:] + backlog[:cursor]
    chosen.extend(backlog[:slots])
    if not chosen:
        return calendar, []
    rows = session.scalars(select(ShadowSignal).where(ShadowSignal.id.in_(chosen)).order_by(ShadowSignal.id))
    return calendar, list(rows)


def _persist(session: Session, rows: list[dict[str, Any]]) -> dict[int, str]:
    inserted: dict[int, str] = {}
    for row in rows:
        payload = {
            "shadow_id": row["decision_id"],
            "horizon_sessions": row["horizon_sessions"],
            "entry_date": row["entry_date"],
            "exit_date": row["exit_date"],
            "entry_price": row["entry_price"],
            "exit_price": row["exit_price"],
            "gross_return": row["gross_return"],
            "net_return": row["net_return"],
            "benchmark_return": row["benchmark_return"],
            "excess_return": row["excess_return"],
            "fill_status": row["fill_status"],
            "fill_reason": row["fill_reason"],
            "return_convention": row.get("return_convention") or row["details"].get("return_convention"),
            "details": row["details"],
        }
        stmt = (
            pg_insert(ShadowOutcome)
            .values(**payload)
            .on_conflict_do_nothing(index_elements=["shadow_id", "horizon_sessions"])
            .returning(ShadowOutcome.horizon_sessions)
        )
        if session.execute(stmt).first() is not None:
            inserted[int(row["horizon_sessions"])] = str(row["fill_status"])
    return inserted


def outcome_coverage(
    session: Session,
    *,
    as_of: dt.date,
    missing_by_id: dict[int, list[int] | None] | None = None,
    sample_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Reconcile eligible scheduled decisions, their shadow copies and persisted horizons."""
    # Start at the source so a missed record job cannot silently shrink the denominator.
    # The decision ID distinguishes absent copies even when all their shadow IDs are NULL.
    samples: dict[tuple[int, int | None], tuple[dt.date, dict[int, dict[str, Any]]]] = {}
    query = (
        select(
            TargetDecision.id,
            ShadowSignal.id,
            TargetDecision.decision_date,
            ShadowOutcome.horizon_sessions,
            ShadowOutcome.fill_status,
            ShadowOutcome.fill_reason,
            ShadowOutcome.entry_date,
            ShadowOutcome.entry_price,
        )
        .select_from(TargetDecision)
        .join(EodRun, EodRun.run_id == TargetDecision.run_id)
        .outerjoin(ShadowSignal, _matches_source())
        .outerjoin(ShadowOutcome, ShadowOutcome.shadow_id == ShadowSignal.id)
        .where(TargetDecision.decision_date < as_of, EodRun.run_id.in_(scheduled_run_ids(as_of)), _blocked_trigger())
    )
    if sample_ids is not None:
        query = query.where(ShadowSignal.id.in_(sample_ids))
    for decision_id, sid, day, horizon, status, reason, entry, price in session.execute(query):
        _, outcomes = samples.setdefault((decision_id, sid), (day, {}))
        if horizon is not None:
            outcomes[horizon] = {
                "fill_status": status,
                "fill_reason": reason,
                "entry_date": entry,
                "entry_price": price,
            }
    unrecorded = sorted(decision_id for decision_id, sid in samples if sid is None)
    upstream = {"unrecorded_samples": len(unrecorded), "unrecorded_decision_ids": unrecorded[:DETAIL_LIMIT]}
    calendar = _sample_calendar(session, (day for day, _ in samples.values()), as_of)
    expected = recorded = uncertain = 0
    conflicted: list[int] = []
    oldest: dt.date | None = None
    for (_, sid), (day, outcomes) in samples.items():
        window = calendar.windows[day]
        if window is None:
            if missing_by_id is not None and sid is not None:
                missing_by_id[sid] = None
            continue
        if sid is not None and entry_conflict(outcomes[h] for h in HORIZONS if h <= len(window) and h in outcomes):
            conflicted.append(sid)
        missing: list[int] = []
        for horizon in HORIZONS:
            if horizon > len(window):
                continue
            expected += 1
            if horizon in outcomes:
                recorded += 1
                uncertain += int(outcomes[horizon]["fill_status"] == "uncertain")
            else:
                due = window[horizon - 1]
                oldest = min(oldest, due) if oldest else due
                missing.append(horizon)
        if missing_by_id is not None and sid is not None:
            missing_by_id[sid] = missing
    # Keep the job totals unknown if even one window is unproven, without
    # erasing independently proven maturities from other samples on an API page.
    known = calendar.status not in ("missing", "incomplete")
    return {
        **upstream,
        "calendar": calendar.status,
        "entry_conflicts": len(conflicted),
        "entry_conflict_ids": sorted(conflicted)[:DETAIL_LIMIT],
        "expected": expected if known else None,
        "recorded": recorded if known else None,
        "uncertain": uncertain if known else None,
        "missing": expected - recorded if known else None,
        "oldest_missing_date": oldest.isoformat() if known and oldest else None,
    }


def collection_ok(result: dict[str, Any]) -> bool:
    """Apply the same quality checks to new results and pre-upgrade job records."""
    coverage = result.get("coverage")
    if result.get("ok") is False or result.get("benchmark_ok") is not True or result.get("failed"):
        return False
    if result.get("data_gap_count") or result.get("waiting_data"):
        return False
    return not isinstance(coverage, dict) or (coverage.get("missing") == 0 and not coverage.get("entry_conflicts"))


def closed_through(now: dt.datetime, requested: dt.date | None = None) -> dt.date:
    """Cap live inputs at the last Shanghai close. The calendar resolves non-trading days."""
    last = now.date() if now.time() >= dt.time(15) else now.date() - dt.timedelta(days=1)
    return min(requested, last) if requested else last


def collect(
    session: Session,
    *,
    as_of: dt.date | None = None,
    limit: int = 500,
    fetcher: Any | None = None,
    settings: OutcomeSettings | None = None,
) -> dict[str, Any]:
    day = closed_through(now_cst(), as_of)
    result = _collect(session, as_of=day, limit=limit, fetcher=fetcher, settings=settings)
    result["coverage"] = outcome_coverage(session, as_of=day)
    result["ok"] = collection_ok(result)
    return result


def _collect(
    session: Session,
    *,
    as_of: dt.date,
    limit: int,
    fetcher: Any | None,
    settings: OutcomeSettings | None,
) -> dict[str, Any]:
    """Record matured forward returns for shadow samples; idempotent per horizon."""
    settings = settings or OutcomeSettings()
    fetcher = fetcher or KlineFetcher(days=DEFAULT_HISTORY_DAYS)
    summary: dict[str, Any] = {
        "checked": 0,
        "inserted": 0,
        "not_mature": 0,
        "waiting_data": 0,
        "unfilled": 0,
        "uncertain": 0,
        "failures": [],
        "failed": 0,
        "benchmark_ok": False,
        "as_of": as_of.isoformat(),
        "benchmark_code": settings.benchmark_code,
        "benchmark_source": None,
        "benchmark_attempts": [],
        "benchmark_error": None,
        "window_basis": None,
        "invalid_bars": [],
        "invalid_bar_count": 0,
        "data_gaps": [],
        "data_gap_count": 0,
    }
    calendar, pending = _pending(session, as_of=as_of, limit=limit)
    if calendar.holes:
        summary["calendar_holes"] = [day.isoformat() for day in calendar.holes]
    if not pending:
        if calendar.status in ("missing", "incomplete"):
            summary["skipped"] = f"trading_calendar_{calendar.status}"
        else:
            summary["benchmark_ok"] = True
        return summary
    summary["window_basis"] = WINDOW_CALENDAR
    invalid_bars: list[dict[str, Any]] = []
    all_gaps: list[dict[str, Any]] = []
    frames: dict[str, tuple[list[Series], list[dict]]] = {}
    # Each shadow is bound to a single decision, including after a same-day retry.
    basis_by_id = dict(
        session.execute(
            select(TargetDecision.id, TargetDecision.reference_price_basis).where(
                TargetDecision.id.in_([row.source_decision_id for row in pending])
            )
        )
        .tuples()
        .all()
    )
    completed: dict[int, set[int]] = {}
    entries: dict[int, set[tuple[dt.date, Decimal]]] = {}
    for shadow_id, horizon, entry_date, price in session.execute(
        select(
            ShadowOutcome.shadow_id, ShadowOutcome.horizon_sessions, ShadowOutcome.entry_date, ShadowOutcome.entry_price
        ).where(ShadowOutcome.shadow_id.in_([row.id for row in pending]))
    ):
        completed.setdefault(int(shadow_id), set()).add(int(horizon))
        if entry_date is not None and price is not None:
            entries.setdefault(shadow_id, set()).add((entry_date, Decimal(str(price))))
    # Union required dates before the first fetch: a single symbol may have
    # several active samples with different entry and exit dates.
    needed: dict[str, set[dt.date]] = {}
    known_entries: dict[str, dict[dt.date, Decimal | None]] = {}
    benchmark_dates: set[dt.date] = set()
    windows: dict[int, SettlementWindow] = {}
    for row in pending:
        window = calendar.windows[row.decision_date]
        assert window  # _pending only admits proven, due windows
        due = settlement_window(row.decision_date, window, set(HORIZONS).difference(completed.get(row.id, set())))
        assert due is not None
        windows[row.id] = due
        needed.setdefault(row.code, set()).update(due.target_dates)
        prices = known_entries.setdefault(row.code, {})
        prices.setdefault(due.entry, None)
        prices.update(entries.get(row.id, set()))
        benchmark_dates.update(due.benchmark_dates)
    try:
        benchmarks, summary["benchmark_attempts"] = fetch_series(
            fetcher,
            settings.benchmark_code,
            benchmark_dates | needed.get(settings.benchmark_code, set()),
            as_of,
            invalid_bars,
            known_entries.get(settings.benchmark_code),
        )
    except Exception as exc:
        benchmarks = []
        summary["benchmark_error"] = type(exc).__name__
    if not benchmarks:
        summary["invalid_bars"] = invalid_bars[:DETAIL_LIMIT]
        summary["invalid_bar_count"] = len(invalid_bars)
        summary["failed"] = len(pending)
        return summary
    summary["benchmark_ok"] = True
    frames[settings.benchmark_code] = benchmarks, summary["benchmark_attempts"]
    benchmark_sources: set[str] = set()
    for row in pending:
        summary["checked"] += 1
        stage = "fetch"
        try:
            if row.code not in frames:
                frames[row.code] = fetch_series(
                    fetcher, row.code, needed[row.code], as_of, invalid_bars, known_entries[row.code]
                )
            series, attempts = frames[row.code]
            if not series:
                summary["failed"] += 1
                if len(summary["failures"]) < DETAIL_LIMIT:
                    summary["failures"].append(
                        {"shadow_id": row.id, "stage": stage, "error": "no_target_bars", "attempts": attempts}
                    )
                continue
            stage = "evaluate"
            window = calendar.windows[row.decision_date]
            assert window
            gaps: list[dict[str, Any]] = []
            due = windows[row.id]
            frame = select_series(series, due, entries.get(row.id, set()), gaps)
            entry, due_dates = due.entry, set(due.exits.values())
            benchmark = (
                frame
                if row.code == settings.benchmark_code
                else max(benchmarks, key=lambda b: (entry in b.opens, len(due_dates & b.opens.keys())))
            )
            benchmark_sources.add(benchmark.source)
            deferred = {gap["horizon"] for gap in gaps}
            payload = {
                "decision_id": row.id,
                "price_basis": basis_by_id[row.source_decision_id],
                "decision_date": row.decision_date,
                "reference_close": float(row.reference_close) if row.reference_close is not None else None,
                "completed_horizons": completed.get(row.id, set()) | deferred,
            }
            outcomes = evaluate_decision(
                payload,
                code_bars=frame.bars,
                code_price_basis=frame.price_basis,
                benchmark_bars=benchmark.bars,
                as_of=as_of,
                settings=settings,
                sessions=window,
                code_rejections=frame.rejections,
                benchmark_rejections=benchmark.rejections,
                data_gaps=gaps,
            )
            if outcomes:
                # Quotes can change without changing the open. Lock the
                # parent even when no horizon existed at the first read.
                session.execute(select(ShadowSignal.id).where(ShadowSignal.id == row.id).with_for_update())
                recorded = session.scalars(select(ShadowOutcome).where(ShadowOutcome.shadow_id == row.id))
                if entry_conflict([*recorded, *outcomes]):
                    gaps.extend(entry_gaps(outcomes))
                    outcomes = []
            for gap in gaps:
                gap["decision_id"] = row.id
                gap["code"] = row.code
            all_gaps.extend(gaps)
            if gaps:
                summary["waiting_data"] += 1
            if not outcomes:
                if not gaps:
                    summary["not_mature"] += 1
                continue
            for item in outcomes:
                item["details"] = stamp(item.get("details"), COUNTERFACTUAL_UNGATED)
            # A failed write must roll back every horizon of this sample only.
            stage = "persist"
            with session.begin_nested():
                inserted = _persist(session, outcomes)
            summary["inserted"] += len(inserted)
            summary["unfilled"] += sum(1 for status in inserted.values() if status == "unfilled")
            summary["uncertain"] += sum(1 for status in inserted.values() if status == "uncertain")
        except Exception as exc:
            summary["failed"] += 1
            if len(summary["failures"]) < DETAIL_LIMIT:
                summary["failures"].append({"shadow_id": row.id, "stage": stage, "error": type(exc).__name__})
    summary["benchmark_source"] = ",".join(sorted(benchmark_sources)) or benchmarks[0].source or None
    summary["invalid_bars"] = invalid_bars[:DETAIL_LIMIT]
    summary["invalid_bar_count"] = len(invalid_bars)
    summary["data_gaps"] = all_gaps[:DETAIL_LIMIT]
    summary["data_gap_count"] = len(all_gaps)
    return summary


def summary(session: Session) -> dict[str, Any]:
    samples, outcomes, last, last_outcome = session.execute(
        select(
            func.count(ShadowSignal.id.distinct()),
            func.count(ShadowOutcome.id),
            func.max(ShadowSignal.decision_date),
            func.max(ShadowSignal.decision_date).filter(ShadowOutcome.id.is_not(None)),
        )
        .select_from(ShadowSignal)
        .outerjoin(ShadowOutcome, ShadowOutcome.shadow_id == ShadowSignal.id)
        .where(ShadowSignal.id.in_(active_sample_ids()))
    ).one()
    return {
        "samples": int(samples),
        "outcomes": int(outcomes),
        "last_sample_date": last.isoformat() if last else None,
        "last_outcome_date": last_outcome.isoformat() if last_outcome else None,
        "return_role": "counterfactual_ungated",
        "executable": False,
    }
