"""M4.4 recorded-outcome reconciliation against calendar windows."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from typing import Any

from sqlalchemy import cast, literal, select, union_all
from sqlalchemy.orm import Session

from qp.market.kline import DailyBar, KlineFetcher, KlineResult
from qp.models.chain import ChainOutcome
from qp.models.signals import DecisionOutcome, TargetDecision
from qp.signals import chain
from qp.signals.chain_writer import current_outcome_entries
from qp.signals.entry_basis import entry_conflict, entry_gaps
from qp.signals.eod import now_cst
from qp.signals.outcome_core import (
    DEFAULT_HISTORY_DAYS,
    DETAIL_LIMIT,
    PRICE_BASIS_CONFLICT_REASON,
    WINDOW_CALENDAR,
    OutcomeSettings,
    decision_close_matches_reference,
    evaluate_decision,
    normalise_bars,
)
from qp.signals.outcome_pending import calendar_coverage, frame_with_basis_for, rejection_map
from qp.signals.return_convention import RETURN_CONVENTION_VERSION

_PUBLISHED_NUMBERS = {
    "entry_price": ChainOutcome.entry_fill.type,
    "exit_price": ChainOutcome.exit_fill.type,
    "gross_return": ChainOutcome.gross_return.type,
    "net_return": ChainOutcome.net_return.type,
    "benchmark_return": ChainOutcome.benchmark_return.type,
    "excess_return": ChainOutcome.excess_return.type,
}


def _apply_storage_precision(session: Session, rows: dict[int, dict[str, Any]]) -> None:
    """Use the writer's PostgreSQL casts, once per decision, for both comparison and append."""
    if not rows:
        return
    projections = [
        select(
            literal(horizon).label("horizon"),
            *(cast(row[name], sql_type).label(name) for name, sql_type in _PUBLISHED_NUMBERS.items()),
        )
        for horizon, row in rows.items()
    ]
    for stored in session.execute(union_all(*projections)).mappings():
        rows[stored["horizon"]].update({name: stored[name] for name in _PUBLISHED_NUMBERS})


def _published_metrics(row: Mapping[str, Any]) -> dict[str, Any]:
    """Project an effective chain row or a new result to the fields the writer publishes."""
    state = row.get("execution_state") or ("filled" if row["fill_status"] == "filled" else "unfilled")
    metrics = {
        "fill_status": state,
        "result_state": row.get("result_state", "matured" if state == "filled" else "invalid"),
        "fill_reason": row["fill_reason"],
        "entry_date": row["entry_date"].isoformat() if row["entry_date"] else None,
        "exit_date": row["exit_date"].isoformat() if row["exit_date"] else None,
    }
    for field in _PUBLISHED_NUMBERS:
        metrics[field] = None if row[field] is None else format(row[field], "f")
    return metrics


def reconcile_recorded(
    session: Session,
    *,
    as_of: dt.date | None = None,
    limit: int = 200,
    fetcher: Any | None = None,
    decision_date: dt.date | None = None,
    settings: OutcomeSettings | None = None,
    dry_run: bool = False,
    recompute_legacy_returns: bool = False,
) -> dict[str, Any]:
    """Compare recorded outcomes with the calendar window and append chain revisions.

    ``decision_outcome`` is never updated. A horizon whose current published
    result differs from the calendar-based recomputation gets an append-only
    ``chain_outcome`` revision, so ``data_gaps`` that later fill in stay traceable
    and repeated runs do not append the same correction twice.  ``dry_run`` only
    lists the affected rows (impact assessment before a release).

    A published price basis conflict is kept until valid same-day prices match
    the stored reference close and its known basis.
    """
    settings = settings or OutcomeSettings()
    as_of = as_of or now_cst().date()
    summary: dict[str, Any] = {
        "ok": False,
        "dry_run": dry_run,
        "checked": 0,
        "affected": 0,
        "legacy_convention": 0,
        "revised": 0,
        "would_revise": 0,
        "unchanged": 0,
        "waiting_data": 0,
        "unavailable": 0,
        "failed": 0,
        "window_basis": WINDOW_CALENDAR,
        "affected_rows": [],
        "data_gap_count": 0,
    }
    if not chain.enabled():
        summary["skipped"] = "record_chain_disabled"
        return summary
    fetcher = fetcher or KlineFetcher(days=DEFAULT_HISTORY_DAYS)
    stmt = (
        select(TargetDecision)
        .join(DecisionOutcome, DecisionOutcome.decision_id == TargetDecision.id)
        .where(TargetDecision.decision_state == "allowed")
        .distinct()
        .order_by(TargetDecision.decision_date, TargetDecision.code, TargetDecision.id)
        .limit(max(1, int(limit)))
    )
    if decision_date is not None:
        stmt = stmt.where(TargetDecision.decision_date == decision_date)
    decisions = list(session.execute(stmt).scalars())
    if not decisions:
        summary["ok"] = True
        return summary
    coverage, sessions, holes = calendar_coverage(
        session, decision_dates=[decision.decision_date for decision in decisions], as_of=as_of
    )
    if coverage == "missing":
        summary["skipped"] = "trading_calendar_missing"
        return summary
    if coverage == "incomplete":
        summary["skipped"] = "trading_calendar_incomplete"
        return summary
    if coverage == "not_mature":
        summary["ok"] = True
        return summary
    invalid_bars: list[dict[str, Any]] = []
    try:
        result = fetcher.get(settings.benchmark_code)
        if not isinstance(result, KlineResult):
            raise TypeError("outcome fetcher must return KlineResult")
        local: list[dict] = []
        benchmark = normalise_bars(result.bars, as_of=as_of, rejected=local)
        benchmark_rejections = rejection_map(
            list(getattr(result, "rejected", []) or [])
            + [{"code": settings.benchmark_code, "source": result.source or "", **item} for item in local]
        )
    except Exception as exc:
        benchmark = []
        benchmark_rejections = {}
        summary["benchmark_error"] = type(exc).__name__
    if not benchmark:
        summary["skipped"] = "benchmark_unavailable"
        return summary
    gaps: list[dict[str, Any]] = []
    affected_rows: list[dict[str, Any]] = []
    frames: dict[str, tuple[list[DailyBar], dict[dt.date, str], str | None]] = {}
    for decision in decisions:
        summary["checked"] += 1
        try:
            if decision.code not in frames:
                frames[decision.code] = frame_with_basis_for(fetcher, decision.code, as_of=as_of, invalid=invalid_bars)
            code_bars, code_rejections, code_price_basis = frames[decision.code]
            binding = chain.outcome_binding(session, decision)
            current = current_outcome_entries(session, binding.decision_uid, lock=not dry_run) if binding else {}
            if not dry_run:
                session.execute(select(TargetDecision.id).where(TargetDecision.id == decision.id).with_for_update())
            recorded = (
                select(DecisionOutcome)
                .where(DecisionOutcome.decision_id == decision.id)
                .order_by(DecisionOutcome.horizon_sessions)
            )
            # Serialize competing reconciliations before reading the effective revisions.
            stored_rows = session.scalars(recorded if dry_run else recorded.with_for_update()).all()
            stored = {int(row.horizon_sessions): row for row in stored_rows}
            decision_gaps: list[dict[str, Any]] = []
            reference_close = float(decision.reference_close) if decision.reference_close is not None else None
            recomputed = {
                int(row["horizon_sessions"]): row
                for row in evaluate_decision(
                    {
                        "decision_id": decision.id,
                        "decision_date": decision.decision_date,
                        "reference_close": reference_close,
                        "price_basis": decision.reference_price_basis,
                        "completed_horizons": set(),
                    },
                    code_bars=code_bars,
                    benchmark_bars=benchmark,
                    as_of=as_of,
                    settings=settings,
                    sessions=sessions,
                    code_rejections=code_rejections,
                    benchmark_rejections=benchmark_rejections,
                    data_gaps=decision_gaps,
                    code_price_basis=code_price_basis,
                )
            }
            _apply_storage_precision(session, recomputed)
            gaps.extend(decision_gaps)
            if binding is None:
                summary["unavailable"] += len(stored.keys() & recomputed.keys())
                continue
            window = [day for day in sessions if day > decision.decision_date]
            changes: list[tuple[int, dict[str, Any], dt.date]] = []
            proposed = dict(current)
            details = []
            for horizon, row in sorted(recomputed.items()):
                stored_row = stored.get(horizon)
                if stored_row is None:
                    continue
                stored_convention = getattr(stored_row, "return_convention", None)
                if stored_convention is None and isinstance(stored_row.details, dict):
                    stored_convention = stored_row.details.get("return_convention")
                if stored_convention != RETURN_CONVENTION_VERSION and not recompute_legacy_returns:
                    # Legacy rows are immutable and were computed under the old
                    # deployed-cash/gross-benchmark convention; do not silently rewrite
                    # them.  A separately authorized backfill may pass the explicit flag.
                    summary["legacy_convention"] += 1
                    continue
                latest = current.get(horizon)
                # Older retry batches may have only the first attempt's
                # pending row. Use its existence to allow a correction, never
                # its metrics. outcome_binding already verified this attempt.
                if latest is None and not session.scalar(
                    select(ChainOutcome.revision)
                    .where(
                        ChainOutcome.decision_uid == binding.decision_uid,
                        ChainOutcome.horizon_sessions == horizon,
                    )
                    .limit(1)
                ):
                    summary["unavailable"] += 1
                    continue
                if (
                    latest is not None
                    and latest["fill_reason"] == PRICE_BASIS_CONFLICT_REASON
                    and row["fill_reason"] != PRICE_BASIS_CONFLICT_REASON
                    and not decision_close_matches_reference(
                        code_bars,
                        decision.decision_date,
                        reference_close,
                        reference_price_basis=decision.reference_price_basis,
                        code_price_basis=code_price_basis,
                    )
                ):
                    summary["waiting_data"] += 1
                    continue
                before = _published_metrics(dict(latest)) if latest is not None else None
                after = _published_metrics(row)
                # Legacy imports intentionally have no attempt on the original revision.
                # Native rows predating source attribution require one verified correction.
                same_source = latest is not None and (
                    latest["source_attempt_id"] == binding.attempt_id
                    or (latest["source_attempt_id"] is None and latest["source_kind"] == "migrated_v1")
                )
                if before == after and same_source:
                    summary["unchanged"] += 1
                    continue
                recomputed_metrics = {**after, "fill_status": row["fill_status"]}
                for name in ("decision_price_basis", "series_price_basis"):
                    if name in row["details"]:
                        recomputed_metrics[name] = row["details"][name]
                detail = {
                    "decision_id": decision.id,
                    "code": decision.code,
                    "horizon": horizon,
                    "stored": {
                        "entry_date": stored_row.entry_date.isoformat() if stored_row.entry_date else None,
                        "exit_date": stored_row.exit_date.isoformat() if stored_row.exit_date else None,
                        "fill_status": stored_row.fill_status,
                    },
                    "latest_revision": latest["revision"] if latest is not None else None,
                    "previous_attempt_id": latest["source_attempt_id"] if latest is not None else None,
                    "source_attempt_id": binding.attempt_id,
                    "published": before,
                    "recomputed": recomputed_metrics,
                }
                details.append(detail)
                changes.append((horizon, row, window[horizon - 1]))
                proposed[horizon] = row
            # A missing quote, a legacy return or an unresolved price-basis
            # check can leave part of the prior entry in force. Validate the
            # final view, not just the rows that were recomputed.
            if entry_conflict(proposed.values()):
                gaps.extend(entry_gaps(recomputed.values()))
                summary["failed"] += 1
                continue
            affected_rows.extend(details)
            summary["affected"] += len(changes)
            if dry_run:
                summary["would_revise"] += len(changes)
            elif changes:
                horizon, row, expected = changes[0]
                if chain.append_outcome_revision(
                    session,
                    decision_uid=binding.decision_uid,
                    source_attempt_id=binding.attempt_id,
                    horizon=horizon,
                    row=row,
                    expected=expected,
                    as_of=as_of,
                    related=changes[1:],
                ):
                    summary["revised"] += len(changes)
                else:
                    summary["unavailable"] += len(changes)
            for horizon in stored:
                if horizon not in recomputed:
                    summary["waiting_data"] += 1
        except Exception:
            summary["failed"] += 1
    summary["ok"] = summary["failed"] == 0
    summary["affected_rows"] = affected_rows[:DETAIL_LIMIT]
    summary["data_gap_count"] = len(gaps)
    summary["data_gaps"] = gaps[:DETAIL_LIMIT]
    summary["invalid_bar_count"] = len(invalid_bars)
    return summary
