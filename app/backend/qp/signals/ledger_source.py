"""Scheduled ETF reminders and their visible, attempt-bound execution evidence.

One reminder per (decision, type, source bar). The account owns deduplication
across closes and allocation of cash. No acceptance, profitability or sample
eligibility verdict participates in this read.
"""

from __future__ import annotations

import datetime as dt
import math
from collections import Counter, defaultdict
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from qp.models.chain import ChainAttempt, ChainBatch, ChainDecision, ChainOutcome, ChainState, ChainUniverseMember
from qp.models.signals import DecisionOutcome, EodRun, TargetDecision
from qp.signals.chain_base import CST, natural_batch_key, scheduled_run_ids, session_window_ref
from qp.signals.data_quality import HORIZON, signal_source
from qp.signals.entry_basis import entry_conflict, entry_state
from qp.signals.return_convention import RETURN_CONVENTION_VERSION

Row = dict[str, Any]


def _reminders(db: Session, now: dt.datetime, *, valid_run_ids: set[int] | None = None) -> tuple[list[Row], Row]:
    # Select the latest scheduled attempt before testing completeness. A
    # failed timer retry must not resurrect the previous successful batch.
    ids = scheduled_run_ids(now.date(), cutoff=now + dt.timedelta(microseconds=1)).where(EodRun.started_at <= now)
    # Pre-chain imports may have no legacy_run_id on the original EOD row.
    # Start at the first frozen timer batch, retaining later gaps as incomplete.
    start = (
        select(func.min(ChainBatch.trade_date))
        .where(ChainBatch.source == "timer", ChainBatch.created_at <= now)
        .scalar_subquery()
    )
    runs = {
        r.run_id: r
        for r in db.scalars(
            select(EodRun).where(EodRun.run_id.in_(ids), EodRun.decision_date >= start, EodRun.status != "skipped")
        )
    }
    complete = {
        i
        for i, run in runs.items()
        if run.status == "success"
        and run.data_date == run.decision_date
        and run.finished_at
        and run.finished_at <= now
        and not run.failed_count
        and run.target_count == run.evaluated_count > 0
        and run.signal_count == run.allowed_signal_count + run.blocked_signal_count
    }

    def latest(aspect: str):
        return (
            select(ChainState.state)
            .where(
                ChainState.decision_uid == ChainAttempt.decision_uid,
                ChainState.source_attempt_id == ChainAttempt.attempt_id,
                ChainState.aspect == aspect,
                ChainState.observed_at <= now,
                ChainState.created_at <= now,
            )
            .correlate(ChainAttempt)
            .order_by(ChainState.state_seq.desc())
            .limit(1)
            .scalar_subquery()
        )

    # Matching every returned code is insufficient if the frozen pool has
    # extra members and the run and batch both report the same short count.
    sizes = (
        select(ChainUniverseMember.universe_version, func.count().label("size"))
        .group_by(ChainUniverseMember.universe_version)
        .subquery()
    )
    stmt = (
        select(
            TargetDecision,
            ChainAttempt.attempt_id,
            func.greatest(ChainAttempt.created_at, ChainAttempt.completed_at),
            ChainDecision.decision_uid,
            ChainBatch.batch_key,
            ChainBatch.expected_target_count,
            latest("data"),
            latest("signal"),
            latest("risk"),
        )
        .join(ChainAttempt, ChainAttempt.run_id == TargetDecision.run_id)
        .join(ChainDecision, ChainDecision.decision_uid == ChainAttempt.decision_uid)
        .join(ChainBatch, ChainBatch.batch_key == ChainDecision.batch_key)
        .join(
            sizes,
            (sizes.c.universe_version == ChainBatch.universe_version)
            & (sizes.c.size == ChainBatch.expected_target_count),
        )
        .join(
            ChainUniverseMember,
            (ChainUniverseMember.universe_version == ChainBatch.universe_version)
            & (ChainUniverseMember.code == TargetDecision.code),
        )
        .where(
            TargetDecision.run_id.in_(complete),
            ChainDecision.code == TargetDecision.code,
            ChainDecision.origin == "native",
            ChainDecision.attribution_status == "confirmed",
            ChainDecision.trade_date == TargetDecision.decision_date,
            ChainDecision.created_at <= now,
            ChainDecision.universe_version == ChainBatch.universe_version,
            ChainBatch.source == "timer",
            ChainBatch.created_at <= now,
            ChainBatch.trade_date == TargetDecision.decision_date,
            ChainAttempt.created_at <= now,
            ChainAttempt.started_at <= now,
            ChainAttempt.completed_at <= now,
            ChainAttempt.error_code.is_(None),
        )
        .order_by(TargetDecision.decision_date, TargetDecision.id)
    )
    codes: dict[int, set[str]] = defaultdict(set)
    reminders = []
    trigger_counts: Counter[tuple[int, str]] = Counter()
    invalid = 0
    for target, attempt, registered, uid, batch, size, data, signal, risk in db.execute(stmt):
        run = runs[target.run_id]
        triggered = target.raw_trigger_count > 0
        if (
            run.decision_date != target.decision_date
            or size != run.target_count
            or batch != natural_batch_key(run.decision_date)
            or target.code in codes[run.run_id]
            or target.data_status != "ok"
            or data != "complete"
            or signal != ("triggered" if triggered else "not_triggered")
            or risk != (target.risk_action if triggered else "allowed")
            or risk not in ("blocked", "allowed")
            or target.decision_state != (risk if triggered else "no_trigger")
            or (not triggered and target.risk_action != "not_applicable")
        ):
            complete.discard(run.run_id)
            continue
        codes[run.run_id].add(target.code)
        raw = target.raw_signals
        sources = {signal_source(item, target.decision_date) for item in raw} if isinstance(raw, list) else set()
        if not isinstance(raw, list) or len(raw) != target.raw_trigger_count or None in sources:
            invalid += 1
            continue
        trigger_counts[run.run_id, risk] += len(sources)
        if not triggered or risk != "allowed":
            continue
        for kind, day in sorted(s for s in sources if s):
            reminders.append(
                dict(
                    run_id=target.run_id,
                    decision_id=target.id,
                    decision_uid=uid,
                    attempt_id=attempt,
                    code=target.code,
                    name=target.name or target.code,
                    reference_basis=target.reference_price_basis
                    if target.reference_price_basis in ("raw", "qfq")
                    else "unknown",
                    kind=kind,
                    source=day,
                    trade_date=target.decision_date,
                    available_at=max(registered, run.finished_at),
                )
            )

    # Raw decisions also retain repeats omitted from notification counts.
    complete = {
        i
        for i in complete
        if len(codes[i]) == runs[i].target_count
        and trigger_counts[i, "allowed"] >= runs[i].allowed_signal_count
        and trigger_counts[i, "blocked"] >= runs[i].blocked_signal_count
    }
    if valid_run_ids is not None:
        # Reuse the exact scheduled pool for marks, including days without
        # a new trigger. Keep this internal set out of the JSON response.
        valid_run_ids.clear()
        valid_run_ids.update(complete)
    days = [run.decision_date for run in runs.values()]
    return [r for r in reminders if r["run_id"] in complete], {
        "first_day": min(days, default=None),
        "last_day": max(days, default=None),
        "runs": len(runs),
        "incomplete_runs": len(runs) - len(complete),
        "invalid_sources": invalid,
    }


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return n if math.isfinite(n) else None


def _valid_entry(o: ChainOutcome, entry: dt.date, schedule: dict[int, dt.date]) -> bool:
    # The native writer stores the *raw* open/close in entry_fill/exit_fill.
    # Do not use a price from an uncertain one-tick queue as a trade.
    if (
        o.entry_date != entry
        or (_number(o.entry_fill) or 0) <= 0
        or not o.exit_date
        or not o.evaluation_as_of
        or not entry <= o.exit_date <= o.evaluation_as_of
        or (o.expected_maturity_date and o.exit_date != o.expected_maturity_date)
        or (o.horizon_sessions == 1) != (o.exit_date == entry)
    ):
        return False
    if o.execution_state == "unfilled" and o.fill_reason == "limit_down_no_executable_liquidity":
        # The order to sell failed; the original purchase is still outstanding.
        return o.result_state == "invalid" and o.exit_date == o.expected_maturity_date
    if o.execution_state != "filled" or o.result_state != "matured" or o.return_convention != RETURN_CONVENTION_VERSION:
        return False
    if o.source_ref is not None:
        return o.source_ref == session_window_ref(o.horizon_sessions, entry, o.exit_date)
    return schedule.get(1) == entry and schedule.get(o.horizon_sessions) == o.exit_date


def _benchmark(result: Row, o: ChainOutcome, original: DecisionOutcome | None, now: dt.datetime) -> None:
    # Only the original decision has the benchmark bars. They can supplement
    # a chain revision only while its window, convention and net return match.
    if (
        original
        and original.fill_status == "filled"
        and original.return_convention == o.return_convention
        and original.entry_date == o.entry_date
        and original.exit_date == o.exit_date
        and o.benchmark_return is not None
        and original.benchmark_return == o.benchmark_return
        and isinstance(original.details, dict)
    ):
        details = original.details
        try:
            collected = dt.datetime.fromisoformat(details["collected_at"])
            evaluated = dt.date.fromisoformat(details["evaluation_as_of"])
        except (KeyError, TypeError, ValueError):
            return
        if (
            collected.utcoffset() is None
            or collected > now
            or not o.exit_date
            or not o.entry_date
            or not o.exit_date <= evaluated <= collected.astimezone(CST).date()
            or details.get("calendar_ref") not in (None, session_window_ref(HORIZON, o.entry_date, o.exit_date))
        ):
            return
        code = details.get("benchmark_code")
        if isinstance(code, str) and code and (not o.benchmark_code or o.benchmark_code == code):
            result.update(
                benchmark_code=code,
                benchmark_entry_open=_number(details.get("benchmark_entry_open")),
                benchmark_exit_close=_number(details.get("benchmark_exit_close")),
            )


def _execution(row: Row, history: list[ChainOutcome], original: DecisionOutcome | None, now: dt.datetime) -> Row:
    latest: dict[int, ChainOutcome] = {}
    schedule: dict[int, dt.date] = {}
    # Rank visible revisions first, including withdrawals without a binding.
    # A different attempt's revisions never supplied this reminder.
    for item in history:
        if item.source_attempt_id not in (None, row["attempt_id"]):
            continue
        latest[item.horizon_sessions] = item
        if (
            item.source_attempt_id
            and item.source_kind == "native"
            and item.result_state == "pending_maturity"
            and item.expected_maturity_date
        ):
            schedule[item.horizon_sessions] = item.expected_maturity_date
    bound = {h: o for h, o in latest.items() if o.source_kind == "native" and o.source_attempt_id == row["attempt_id"]}
    t20, first = bound.get(HORIZON), bound.get(1)
    entry = (first.expected_maturity_date if first else None) or schedule.get(1)
    expected = (t20.expected_maturity_date if t20 else None) or schedule.get(HORIZON)
    observed = [o for _, o in sorted(bound.items()) if o.execution_state in ("filled", "unfilled")]
    if not entry:
        entry = next((o.entry_date for o in observed if o.entry_date), None)
    result: Row = dict(
        entry_date=entry,
        expected_exit=expected,
        exit_date=None,
        entry_open=None,
        exit_close=None,
        benchmark_code=None,
        benchmark_return=None,
        benchmark_entry_open=None,
        benchmark_exit_close=None,
        net_return=None,
        t20_uid=t20.outcome_uid if t20 else None,
        t20_revision=t20.revision if t20 else None,
    )

    def status(state: str, reason: str | None, evidence: ChainOutcome | None) -> Row:
        return dict(
            result,
            state=state,
            reason=reason,
            outcome_uid=evidence.outcome_uid if evidence else None,
            revision=evidence.revision if evidence else None,
            horizon=evidence.horizon_sessions if evidence else None,
        )

    if not entry or entry <= row["trade_date"]:
        result["entry_date"] = None
        return status("unknown", "calendar_unknown", first)
    opening = dt.datetime.combine(entry, dt.time(9, 30), tzinfo=CST)
    if row["available_at"] >= opening:
        return status("unfilled", "late_reminder", first)
    if now < opening:
        return status("pending", "awaiting_open", first)
    if entry_conflict(observed) or any(o.entry_date and o.entry_date != entry for o in observed):
        return status("unknown", "entry_conflict", first)
    for o in observed:
        reason = o.fill_reason or o.invalid_reason
        action = entry_state(o.execution_state, reason)
        if action == "uncertain":
            return status("unknown", reason, o)
        if action == "not_entered" and o.entry_date == entry and o.evaluation_as_of and o.evaluation_as_of >= entry:
            return status("unfilled", (reason or "").split(":")[0], o)
    entered = [o for o in observed if _valid_entry(o, entry, schedule)]
    if not entered:
        reason = "unverified_outcome" if observed or len(latest) != len(bound) else "entry_missing"
        return status("unknown", reason, first)
    result["entry_open"] = _number(entered[0].entry_fill)
    if t20 and t20 in entered and t20.exit_date == expected:
        if t20.execution_state == "unfilled":
            return status("holding", "limit_down_no_executable_liquidity", t20)
        if (_number(t20.exit_fill) or 0) > 0 and _number(t20.net_return) is not None:
            result.update(
                exit_date=t20.exit_date,
                exit_close=_number(t20.exit_fill),
                net_return=_number(t20.net_return),
                benchmark_code=t20.benchmark_code,
                benchmark_return=_number(t20.benchmark_return),
            )
            _benchmark(result, t20, original, now)
            return status("settled", None, t20)
    if (
        t20
        and t20.result_state == "pending_maturity"
        and expected is not None
        and dt.datetime.combine(expected, dt.time(15), tzinfo=CST) > now
    ):
        return status("holding", "awaiting_exit", entered[0])
    return status("holding", "exit_missing", entered[0])


def read_ledger_source(session: Session, *, now: dt.datetime, valid_run_ids: set[int] | None = None) -> Row:
    """Read in the caller's repeatable-read snapshot, using Shanghai trading days."""
    if now.utcoffset() is None:
        raise ValueError("ledger cutoff must be timezone-aware")
    now = now.astimezone(CST)
    # An intraday read cannot have a same-day closing price, even if a
    # malformed import claims the daily bar was already complete.
    closed = now.date() if now.time() >= dt.time(15) else now.date() - dt.timedelta(days=1)
    with session.no_autoflush:
        reminders, coverage = _reminders(session, now, valid_run_ids=valid_run_ids)
        histories: dict[str, list[ChainOutcome]] = defaultdict(list)
        outcomes = (
            select(ChainOutcome)
            .where(
                ChainOutcome.decision_uid.in_({row["decision_uid"] for row in reminders}),
                ChainOutcome.created_at <= now,
                ChainOutcome.evaluation_as_of.is_(None) | (ChainOutcome.evaluation_as_of <= now.date()),
                ChainOutcome.entry_date.is_(None) | (ChainOutcome.entry_date <= now.date()),
                ChainOutcome.exit_date.is_(None) | (ChainOutcome.exit_date <= closed),
            )
            .order_by(ChainOutcome.revision)
        )
        for o in session.scalars(outcomes):
            histories[o.decision_uid].append(o)
        originals = {
            o.decision_id: o
            for o in session.scalars(
                select(DecisionOutcome).where(
                    DecisionOutcome.decision_id.in_({row["decision_id"] for row in reminders}),
                    DecisionOutcome.horizon_sessions == HORIZON,
                )
            )
        }
        for row in reminders:
            row.update(_execution(row, histories[row["decision_uid"]], originals.get(row["decision_id"]), now))
    return {"rows": reminders, "coverage": coverage}
