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
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from qp.market.kline import KlineFetcher
from qp.models.market import TradingDay
from qp.models.signals import EodRun, ShadowOutcome, ShadowSignal, TargetDecision
from qp.signals.chain_base import scheduled_run_ids
from qp.signals.eod import now_cst
from qp.signals.outcome_pending import frame_with_basis_for
from qp.signals.outcomes import (
    DEFAULT_HISTORY_DAYS,
    DETAIL_LIMIT,
    HORIZONS,
    WINDOW_CALENDAR,
    OutcomeSettings,
    calendar_coverage,
    evaluate_decision,
    normalise_bars,
    rejection_map,
)
from qp.signals.return_roles import COUNTERFACTUAL_UNGATED, stamp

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


def active_sample_ids(*, run_ids: list[int] | None = None) -> Select[tuple[int]]:
    """Restrict shared readers to the source decision of the effective scheduled attempt.

    Window reports pass the attempt visible at their historical cutoff. A
    legacy sample without a run marker can still prove its origin via its FK.
    """
    return (
        select(ShadowSignal.id)
        .join(TargetDecision, TargetDecision.id == ShadowSignal.source_decision_id)
        .join(EodRun, EodRun.run_id == TargetDecision.run_id)
        .where(
            EodRun.run_id.in_(scheduled_run_ids(dt.date.max) if run_ids is None else run_ids),
            _blocked_trigger(),
            ShadowSignal.decision_date == TargetDecision.decision_date,
            ShadowSignal.code == TargetDecision.code,
            or_(ShadowSignal.source_run_id.is_(None), ShadowSignal.source_run_id == TargetDecision.run_id),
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


def _incomplete_samples(as_of: dt.date) -> Select[tuple[ShadowSignal]]:
    counts = (
        select(ShadowOutcome.shadow_id.label("shadow_id"), func.count().label("n"))
        .where(ShadowOutcome.horizon_sessions.in_(HORIZONS))
        .group_by(ShadowOutcome.shadow_id)
        .subquery()
    )
    return (
        select(ShadowSignal)
        .outerjoin(counts, counts.c.shadow_id == ShadowSignal.id)
        .where(
            ShadowSignal.decision_date < as_of,
            ShadowSignal.id.in_(active_sample_ids()),
            func.coalesce(counts.c.n, 0) < len(HORIZONS),
        )
    )


def _pending(session: Session, *, as_of: dt.date, limit: int) -> list[ShadowSignal]:
    query = _incomplete_samples(as_of).order_by(ShadowSignal.decision_date, ShadowSignal.code).limit(5000)
    rows = list(session.scalars(query))
    if not rows:
        return []
    completed: dict[int, set[int]] = {}
    for shadow_id, horizon in session.execute(
        select(ShadowOutcome.shadow_id, ShadowOutcome.horizon_sessions).where(
            ShadowOutcome.shadow_id.in_([row.id for row in rows])
        )
    ):
        completed.setdefault(int(shadow_id), set()).add(int(horizon))
    start = min(row.decision_date for row in rows)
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
        ).all()
    )
    due: list[ShadowSignal] = []
    for row in rows:
        sessions = sum(1 for day in days if day > row.decision_date)
        if any(horizon <= sessions and horizon not in completed.get(row.id, set()) for horizon in HORIZONS):
            due.append(row)
    return due[: max(1, int(limit))]


def _incomplete_sample_dates(session: Session, *, as_of: dt.date = dt.date.max) -> list[dt.date]:
    return list(session.scalars(_incomplete_samples(as_of).with_only_columns(ShadowSignal.decision_date)))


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
    missing_by_id: dict[int, list[int]] | None = None,
    sample_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Compare all effective samples with persisted horizons, independent of the collection limit."""
    samples: dict[int, tuple[dt.date, dict[int, str]]] = {}
    query = (
        select(ShadowSignal.id, ShadowSignal.decision_date, ShadowOutcome.horizon_sessions, ShadowOutcome.fill_status)
        .outerjoin(ShadowOutcome, ShadowOutcome.shadow_id == ShadowSignal.id)
        .where(ShadowSignal.decision_date < as_of, ShadowSignal.id.in_(active_sample_ids()))
    )
    if sample_ids is not None:
        query = query.where(ShadowSignal.id.in_(sample_ids))
    for sid, day, horizon, status in session.execute(query):
        _, outcomes = samples.setdefault(sid, (day, {}))
        if horizon is not None:
            outcomes[horizon] = status
    calendar, days, _ = calendar_coverage(session, decision_dates=(day for day, _ in samples.values()), as_of=as_of)
    if calendar in ("missing", "incomplete"):
        # Never infer maturity from the benchmark, or report unknown coverage as zero missing.
        return dict(
            calendar=calendar, expected=None, recorded=None, uncertain=None, missing=None, oldest_missing_date=None
        )
    expected = recorded = uncertain = 0
    oldest: dt.date | None = None
    for sid, (day, outcomes) in samples.items():
        start = bisect_right(days, day)
        for horizon in HORIZONS:
            if start + horizon > len(days):
                continue
            expected += 1
            if horizon in outcomes:
                recorded += 1
                uncertain += int(outcomes[horizon] == "uncertain")
            else:
                due = days[start + horizon - 1]
                oldest = min(oldest, due) if oldest else due
                if missing_by_id is not None:
                    missing_by_id.setdefault(sid, []).append(horizon)
    return {
        "calendar": calendar,
        "expected": expected,
        "recorded": recorded,
        "uncertain": uncertain,
        "missing": expected - recorded,
        "oldest_missing_date": oldest.isoformat() if oldest else None,
    }


def collection_ok(result: dict[str, Any]) -> bool:
    """Apply the same quality checks to new results and pre-upgrade job records."""
    coverage = result.get("coverage")
    if result.get("ok") is False or result.get("benchmark_ok") is not True or result.get("failed"):
        return False
    if isinstance(coverage, dict):
        return coverage.get("missing") == 0
    return not (result.get("data_gap_count") or result.get("waiting_data"))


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
    day = as_of or closed_through(now_cst())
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
    pending = _pending(session, as_of=as_of, limit=limit)
    sample_dates = _incomplete_sample_dates(session, as_of=as_of)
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
    if not pending and not sample_dates:
        summary["benchmark_ok"] = True
        return summary
    coverage, sessions_for_eval, holes = calendar_coverage(
        session, decision_dates=sample_dates or [row.decision_date for row in pending], as_of=as_of
    )
    if coverage == "missing":
        summary["skipped"] = "trading_calendar_missing"
        return summary
    if coverage == "incomplete":
        summary["skipped"] = "trading_calendar_incomplete"
        summary["calendar_holes"] = [day.isoformat() for day in holes[:DETAIL_LIMIT]]
        return summary
    if coverage == "not_mature" or not pending:
        summary["benchmark_ok"] = True
        return summary
    summary["window_basis"] = WINDOW_CALENDAR
    invalid_bars: list[dict[str, Any]] = []
    all_gaps: list[dict[str, Any]] = []
    try:
        result = fetcher.get(settings.benchmark_code)
        local: list[dict] = []
        benchmark = normalise_bars(result.bars, as_of=as_of, rejected=local)
        source = getattr(result, "source", "") or ""
        benchmark_rejected = list(getattr(result, "rejected", []) or []) + [
            {"code": settings.benchmark_code, "source": source, **item} for item in local
        ]
        invalid_bars.extend(benchmark_rejected)
        benchmark_rejections = rejection_map(benchmark_rejected)
        summary["benchmark_source"] = getattr(result, "source", "") or None
        summary["benchmark_attempts"] = getattr(result, "attempts", []) or []
    except Exception as exc:
        benchmark = []
        benchmark_rejections = {}
        summary["benchmark_error"] = type(exc).__name__
    if not benchmark:
        summary["failed"] = len(pending)
        return summary
    summary["benchmark_ok"] = True
    frames: dict[str, tuple[list[Any], dict[dt.date, str], str | None]] = {}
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
    for shadow_id, horizon in session.execute(
        select(ShadowOutcome.shadow_id, ShadowOutcome.horizon_sessions).where(
            ShadowOutcome.shadow_id.in_([row.id for row in pending])
        )
    ):
        completed.setdefault(int(shadow_id), set()).add(int(horizon))
    for row in pending:
        summary["checked"] += 1
        stage = "fetch"
        try:
            if row.code not in frames:
                frames[row.code] = frame_with_basis_for(fetcher, row.code, as_of=as_of, invalid=invalid_bars)
            code_bars, code_rejections, code_price_basis = frames[row.code]
            stage = "evaluate"
            payload = {
                "decision_id": row.id,
                "price_basis": basis_by_id[row.source_decision_id],
                "decision_date": row.decision_date,
                "reference_close": float(row.reference_close) if row.reference_close is not None else None,
                "completed_horizons": completed.get(row.id, set()),
            }
            gaps: list[dict[str, Any]] = []
            outcomes = evaluate_decision(
                payload,
                code_bars=code_bars,
                code_price_basis=code_price_basis,
                benchmark_bars=benchmark,
                as_of=as_of,
                settings=settings,
                sessions=sessions_for_eval,
                code_rejections=code_rejections,
                benchmark_rejections=benchmark_rejections,
                data_gaps=gaps,
            )
            for gap in gaps:
                gap["code"] = row.code
            all_gaps.extend(gaps)
            if not outcomes:
                summary["not_mature"] += 1
                if gaps:
                    summary["waiting_data"] += 1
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
