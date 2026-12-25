"""M4.4 pending outcome collection, calendar windows and persistence."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from qp.market.kline import DailyBar, KlineFetcher, KlineResult
from qp.market.trading_calendar import calendar_bounds as trading_calendar_bounds
from qp.market.trading_calendar import list_open_days as trading_calendar_open_days
from qp.market.trading_calendar import weekday_gaps as trading_calendar_weekday_gaps
from qp.models.market import TradingDay
from qp.models.signals import DecisionOutcome, TargetDecision
from qp.signals import chain
from qp.signals.chain_base import session_window_ref
from qp.signals.chain_writer import current_outcome_entries
from qp.signals.entry_basis import conflicting_decision_ids, entry_conflict, entry_gaps
from qp.signals.eod import now_cst
from qp.signals.outcome_core import (
    DEFAULT_HISTORY_DAYS,
    DETAIL_LIMIT,
    HORIZONS,
    WINDOW_CALENDAR,
    OutcomeSettings,
    evaluate_decision,
    normalise_bars,
)
from qp.signals.return_roles import role_for_decision, stamp


def _persist(session: Session, rows: Sequence[dict[str, Any]]) -> dict[int, str]:
    """Insert missing horizons; return ``{horizon: fill_status}`` for inserted rows."""
    inserted: dict[int, str] = {}
    for row in rows:
        payload = {
            "decision_id": row["decision_id"],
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
            # Unchained outcomes have no created_at column. Preserve actual collection
            # time separately from the caller-provided historical evaluation date.
            "details": {**row["details"], "collected_at": dt.datetime.now(dt.UTC).isoformat()},
        }
        stmt = (
            pg_insert(DecisionOutcome)
            .values(**payload)
            .on_conflict_do_nothing(index_elements=["decision_id", "horizon_sessions"])
            .returning(DecisionOutcome.horizon_sessions)
        )
        if session.execute(stmt).first() is not None:
            inserted[int(row["horizon_sessions"])] = str(row["fill_status"])
    return inserted


def _pending_decisions(
    session: Session,
    *,
    limit: int,
    decision_date: dt.date | None = None,
    allowed_only: bool = False,
    as_of: dt.date | None = None,
) -> list[TargetDecision]:
    counts = (
        select(DecisionOutcome.decision_id.label("decision_id"), func.count().label("n"))
        .group_by(DecisionOutcome.decision_id)
        .subquery()
    )
    stmt = (
        select(TargetDecision)
        .outerjoin(counts, counts.c.decision_id == TargetDecision.id)
        .where(func.coalesce(counts.c.n, 0) < len(HORIZONS))
    )
    if decision_date is not None:
        stmt = stmt.where(TargetDecision.decision_date == decision_date)
    if allowed_only:
        # record-chain semantics: only allowed signals materialise results
        stmt = stmt.where(TargetDecision.decision_state == "allowed")
    if allowed_only and as_of is not None:
        # due-date queue: never let old incomplete decisions consume the limit
        stmt = stmt.order_by(TargetDecision.decision_date, TargetDecision.code, TargetDecision.id).limit(5000)
        return _filter_due(session, list(session.execute(stmt).scalars()), as_of)[: max(1, int(limit))]
    stmt = stmt.order_by(TargetDecision.decision_date, TargetDecision.code, TargetDecision.id).limit(max(1, int(limit)))
    return list(session.execute(stmt).scalars())


def _filter_due(session: Session, decisions: Sequence[TargetDecision], as_of: dt.date) -> list[TargetDecision]:
    if not decisions:
        return []
    ids = [decision.id for decision in decisions]
    completed: dict[int, set[int]] = {}
    for decision_id, horizon in session.execute(
        select(DecisionOutcome.decision_id, DecisionOutcome.horizon_sessions).where(
            DecisionOutcome.decision_id.in_(ids)
        )
    ):
        completed.setdefault(int(decision_id), set()).add(int(horizon))
    start = min(decision.decision_date for decision in decisions)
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
    due: list[TargetDecision] = []
    for decision in decisions:
        sessions = sum(1 for day in days if day > decision.decision_date)
        if any(horizon <= sessions and horizon not in completed.get(decision.id, set()) for horizon in HORIZONS):
            due.append(decision)
    return due


def _completed_horizons(session: Session, decision_ids: Sequence[int]) -> dict[int, set[int]]:
    if not decision_ids:
        return {}
    result: dict[int, set[int]] = {}
    for decision_id, horizon in session.execute(
        select(DecisionOutcome.decision_id, DecisionOutcome.horizon_sessions).where(
            DecisionOutcome.decision_id.in_(decision_ids)
        )
    ):
        result.setdefault(int(decision_id), set()).add(int(horizon))
    return result


def load_trading_sessions(session: Session, *, decision_dates: Iterable[dt.date], as_of: dt.date) -> list[dt.date]:
    """Open ``qp`` sessions after the earliest decision, bounded by ``as_of``.

    Empty is ambiguous: the calendar may be missing, or it may be usable and
    simply have no open day in ``(decision, as_of]`` yet. Writers must use
    ``calendar_coverage`` to tell those apart. This function does not invent
    sessions from target or benchmark bars. ``evaluate_decision`` still falls
    back to benchmark dates only when its caller passes ``sessions=None``.
    """
    dates = list(decision_dates)
    if not dates:
        return []
    start = min(dates)
    # A calendar that begins after the decision cannot prove the next session.
    # Return empty so evaluate_pending and reconcile_recorded skip instead of
    # falling back to benchmark dates. evaluate_decision shifts only when the
    # caller passes sessions=None.
    first, _last = trading_calendar_bounds(session, origin="qp")
    if first is None or first > start:
        return []
    return trading_calendar_open_days(
        session,
        origin="qp",
        start=start + dt.timedelta(days=1),
        end=as_of,
    )


def weekday_calendar_holes(session: Session, *, start: dt.date, as_of: dt.date) -> list[dt.date]:
    """Weekdays in ``(start, as_of]`` with no ``qp`` trading-day row at all.

    An explicit ``is_open=False`` row is a recorded closure, not a hole. This does
    not invent sessions and does not read target or benchmark bars. A weekend
    without a row is not a hole: the Dolt calendar stores those as closed rows,
    and a missing weekend must not be required here.
    """
    return trading_calendar_weekday_gaps(session, start=start, as_of=as_of, origin="qp")


def calendar_coverage(
    session: Session, *, decision_dates: Iterable[dt.date], as_of: dt.date
) -> tuple[str, list[dt.date], list[dt.date]]:
    """Classify a qp calendar window without inventing sessions.

    ``missing`` means there are no qp rows, or the first row is after the
    earliest decision. ``incomplete`` means a weekday in ``(decision, as_of]``
    has no row. ``not_mature`` means the calendar can prove the span and has no
    weekday hole, but no open day has arrived yet, including a recorded
    ``is_open=False`` stretch. ``ready`` returns those open days.
    """
    dates = list(decision_dates)
    if not dates:
        return "ready", [], []
    start = min(dates)
    first, _last = trading_calendar_bounds(session, origin="qp")
    if first is None or first > start:
        return "missing", [], []
    holes = weekday_calendar_holes(session, start=start, as_of=as_of)
    if holes:
        return "incomplete", [], holes
    sessions = trading_calendar_open_days(
        session,
        origin="qp",
        start=start + dt.timedelta(days=1),
        end=as_of,
    )
    if not sessions:
        return "not_mature", [], []
    return "ready", sessions, []


def rejection_map(rejected: Iterable[dict]) -> dict[dt.date, str]:
    reasons: dict[dt.date, str] = {}
    for item in rejected:
        try:
            reasons[dt.date.fromisoformat(str(item["date"])[:10])] = str(item["reason"])
        except (KeyError, ValueError):
            continue
    return reasons


def frame_with_basis_for(
    fetcher: Any,
    code: str,
    *,
    as_of: dt.date,
    invalid: list[dict[str, Any]] | None = None,
) -> tuple[list[DailyBar], dict[dt.date, str], str | None]:
    """Fetch one symbol with its verified price basis and rejected rows."""
    result = fetcher.get(code)
    if not isinstance(result, KlineResult):
        raise TypeError("outcome fetcher must return KlineResult")
    local: list[dict] = []
    bars = normalise_bars(result.bars, as_of=as_of, rejected=local)
    source = getattr(result, "source", "") or ""
    rejected = list(getattr(result, "rejected", []) or []) + [
        {"code": code, "source": source, **item} for item in local
    ]
    if invalid is not None:
        invalid.extend(rejected)
    return bars, rejection_map(rejected), result.price_basis


def frame_for(
    fetcher: Any,
    code: str,
    *,
    as_of: dt.date,
    invalid: list[dict[str, Any]] | None = None,
) -> tuple[list[DailyBar], dict[dt.date, str]]:
    """Fetch one symbol for callers that only need prices and rejections."""
    bars, rejections, _ = frame_with_basis_for(fetcher, code, as_of=as_of, invalid=invalid)
    return bars, rejections


def collection_ok(result: dict[str, Any]) -> bool:
    return (
        result.get("ok") is not False
        and result.get("benchmark_ok") is True
        and not any(
            result.get(field)
            for field in ("failed", "chain_unavailable", "waiting_data", "data_gap_count", "entry_conflicts")
        )
    )


def evaluate_pending(
    session: Session,
    *,
    as_of: dt.date | None = None,
    limit: int = 500,
    fetcher: Any | None = None,
    decision_date: dt.date | None = None,
    settings: OutcomeSettings | None = None,
) -> dict[str, Any]:
    """Collect matured outcomes for pending decisions; idempotent per horizon."""
    settings = settings or OutcomeSettings()
    as_of = as_of or now_cst().date()
    fetcher = fetcher or KlineFetcher(days=DEFAULT_HISTORY_DAYS)
    chain_on = chain.enabled()
    if chain_on:
        chain.reconcile_expired(session, as_of=as_of)
    decisions = _pending_decisions(
        session, limit=limit, decision_date=decision_date, allowed_only=chain_on, as_of=as_of
    )
    conflicts = conflicting_decision_ids(session, as_of=as_of, decision_date=decision_date)
    summary: dict[str, Any] = {
        "entry_conflicts": len(conflicts),
        "entry_conflict_ids": conflicts[:DETAIL_LIMIT],
        "checked": 0,
        "inserted": 0,
        "chain_unavailable": 0,
        "not_mature": 0,
        "waiting_data": 0,
        "unfilled": 0,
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
    if not decisions:
        summary["benchmark_ok"] = True
        summary["ok"] = collection_ok(summary)
        return summary
    # A missing calendar must not fall through to benchmark dates. A complete
    # calendar with no open day yet is not mature, not missing.
    coverage, sessions_for_eval, holes = calendar_coverage(
        session, decision_dates=[decision.decision_date for decision in decisions], as_of=as_of
    )
    if coverage == "missing":
        summary["ok"] = False
        summary["skipped"] = "trading_calendar_missing"
        return summary
    if coverage == "incomplete":
        summary["ok"] = False
        summary["skipped"] = "trading_calendar_incomplete"
        summary["calendar_holes"] = [day.isoformat() for day in holes[:DETAIL_LIMIT]]
        return summary
    if coverage == "not_mature":
        summary["benchmark_ok"] = True
        summary["ok"] = collection_ok(summary)
        return summary
    summary["window_basis"] = WINDOW_CALENDAR
    invalid_bars: list[dict[str, Any]] = []
    all_gaps: list[dict[str, Any]] = []
    try:
        result = fetcher.get(settings.benchmark_code)
        if not isinstance(result, KlineResult):
            raise TypeError("outcome fetcher must return KlineResult")
        local: list[dict] = []
        benchmark = normalise_bars(result.bars, as_of=as_of, rejected=local)
        source = result.source or ""
        benchmark_rejected = list(getattr(result, "rejected", []) or []) + [
            {"code": settings.benchmark_code, "source": source, **item} for item in local
        ]
        invalid_bars.extend(benchmark_rejected)
        benchmark_rejections = rejection_map(benchmark_rejected)
        summary["benchmark_source"] = result.source or None
        summary["benchmark_attempts"] = result.attempts or []
    except Exception as exc:
        benchmark = []
        benchmark_rejections = {}
        summary["benchmark_error"] = type(exc).__name__
    if not benchmark:
        summary["ok"] = False
        summary["failed"] = len(decisions)
        summary["invalid_bars"] = invalid_bars[:DETAIL_LIMIT]
        summary["invalid_bar_count"] = len(invalid_bars)
        return summary
    summary["benchmark_ok"] = True
    completed = _completed_horizons(session, [decision.id for decision in decisions])
    frames: dict[str, tuple[list[DailyBar], dict[dt.date, str], str | None]] = {}
    for decision in decisions:
        summary["checked"] += 1
        try:
            if decision.code not in frames:
                frames[decision.code] = frame_with_basis_for(fetcher, decision.code, as_of=as_of, invalid=invalid_bars)
            code_bars, code_rejections, code_price_basis = frames[decision.code]
            payload = {
                "decision_id": decision.id,
                "decision_date": decision.decision_date,
                "reference_close": (float(decision.reference_close) if decision.reference_close is not None else None),
                "price_basis": decision.reference_price_basis,
                "completed_horizons": completed.get(decision.id, set()),
            }
            gaps: list[dict[str, Any]] = []
            outcomes = evaluate_decision(
                payload,
                code_bars=code_bars,
                benchmark_bars=benchmark,
                as_of=as_of,
                settings=settings,
                sessions=sessions_for_eval,
                code_rejections=code_rejections,
                benchmark_rejections=benchmark_rejections,
                data_gaps=gaps,
                code_price_basis=code_price_basis,
            )
            binding = None
            if outcomes:
                # Re-read after the fetch. A competing collector can have
                # inserted an entirely different horizon of this purchase.
                binding = chain.outcome_binding(session, decision) if chain_on else None
                current = current_outcome_entries(session, binding.decision_uid) if binding else {}
                session.execute(select(TargetDecision.id).where(TargetDecision.id == decision.id).with_for_update())
                recorded = session.scalars(select(DecisionOutcome).where(DecisionOutcome.decision_id == decision.id))
                if entry_conflict([*recorded, *outcomes]) or entry_conflict([*current.values(), *outcomes]):
                    gaps.extend(entry_gaps(outcomes))
                    outcomes = []
            for gap in gaps:
                gap["code"] = decision.code
            all_gaps.extend(gaps)
            if gaps:
                summary["waiting_data"] += 1
            if not outcomes:
                if not gaps:
                    summary["not_mature"] += 1
                continue
            role = role_for_decision(decision.decision_state, decision.risk_action)
            window = [day for day in sessions_for_eval if day > decision.decision_date]
            for row in outcomes:
                row["details"] = stamp(row.get("details"), role)
                horizon = int(row["horizon_sessions"])
                if row["fill_status"] == "filled" and len(window) >= horizon:
                    row["details"]["calendar_ref"] = session_window_ref(horizon, window[0], window[horizon - 1])
            with session.begin_nested():
                inserted = _persist(session, outcomes)
                if binding and inserted:
                    changes = [
                        (row["horizon_sessions"], row, window[row["horizon_sessions"] - 1])
                        for row in outcomes
                        if row["horizon_sessions"] in inserted
                    ]
                    horizon, row, expected = changes[0]
                    if not chain.append_outcome_revision(
                        session,
                        decision_uid=binding.decision_uid,
                        source_attempt_id=binding.attempt_id,
                        horizon=horizon,
                        row=row,
                        expected=expected,
                        as_of=as_of,
                        related=changes[1:],
                    ):
                        summary["chain_unavailable"] += len(changes)
                elif chain_on:
                    summary["chain_unavailable"] += len(inserted)
            summary["inserted"] += len(inserted)
            summary["unfilled"] += sum(1 for status in inserted.values() if status == "unfilled")
        except Exception:
            summary["failed"] += 1
    summary["invalid_bars"] = invalid_bars[:DETAIL_LIMIT]
    summary["invalid_bar_count"] = len(invalid_bars)
    summary["data_gaps"] = all_gaps[:DETAIL_LIMIT]
    summary["data_gap_count"] = len(all_gaps)
    summary["ok"] = collection_ok(summary)
    return summary
