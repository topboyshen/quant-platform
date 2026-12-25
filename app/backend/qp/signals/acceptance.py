"""M4 live acceptance: invariants that replace the legacy shadow comparison.

The legacy chain stopped on 2026-11-13, so "compare against legacy" can no longer
validate a live day.  These checks assert what a correct EOD day must satisfy on
its own: full universe, self-consistent counts, fresh inputs, matured outcomes
materialised, and the daily notification actually sent.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from qp.config import get_settings
from qp.market.trading_calendar import list_open_days as trading_calendar_open_days
from qp.models.market import IndexClose, TradingDay
from qp.models.notify import DeliveryAttempt, Outbox
from qp.models.ops import JobRun
from qp.models.signals import (
    DecisionOutcome,
    EodRun,
    RiskSnapshot,
    TargetDecision,
    TrendSignal,
)
from qp.signals import shadow as shadow_channel
from qp.signals.chain_base import scheduled_run, scheduled_run_filter, scheduled_run_ids
from qp.signals.entry_basis import conflicting_decision_ids
from qp.signals.eod import signal_key
from qp.signals.universe import TARGETS

CST = ZoneInfo("Asia/Shanghai")
HORIZONS = (1, 3, 5, 10, 20)
DUE_MIN_RATIO = 0.8
OUTCOME_LOOKBACK_SESSIONS = 30
INDEX_SYMBOLS_EXPECTED = 4
STRATEGY_WINDOW_SESSIONS = 20


def _check(cid: str, status: str, detail: str, **metrics: Any) -> dict[str, Any]:
    return {"id": cid, "status": status, "detail": detail, "metrics": metrics}


def _open_days(session: Session, today: dt.date) -> list[dt.date]:
    return trading_calendar_open_days(session, origin="qp", end=today)


def _strategy_summary(session: Session, today: dt.date) -> dict[str, Any]:
    """Observation only: how often the strategy actually produces allowed entries.

    A month without an allowed decision makes the outcome checks vacuous, so the
    acceptance report carries the window counts and the last allowed/trigger dates.
    """
    open_days = _open_days(session, today)
    position = {d: i for i, d in enumerate(open_days)}
    window = open_days[-STRATEGY_WINDOW_SESSIONS:]
    selected = TargetDecision.run_id.in_(scheduled_run_ids(today))
    counts: dict[str, int] = {}
    if window:
        for state, n in session.execute(
            select(TargetDecision.decision_state, func.count())
            .where(selected, TargetDecision.decision_date.in_(window))
            .group_by(TargetDecision.decision_state)
        ).all():
            counts[str(state)] = int(n)

    def elapsed(day: dt.date | None) -> int | None:
        if day is None or day not in position:
            return None
        return len(open_days) - 1 - position[day]

    last_allowed = session.scalar(
        select(func.max(TargetDecision.decision_date)).where(
            selected, TargetDecision.decision_state == "allowed", TargetDecision.decision_date <= today
        )
    )
    last_trigger = session.scalar(
        select(func.max(TargetDecision.decision_date)).where(
            selected, TargetDecision.raw_trigger_count > 0, TargetDecision.decision_date <= today
        )
    )
    return {
        "window_sessions": len(window),
        "window_start": window[0].isoformat() if window else None,
        "counts": counts,
        "last_allowed_date": last_allowed.isoformat() if last_allowed else None,
        "sessions_since_allowed": elapsed(last_allowed),
        "last_trigger_date": last_trigger.isoformat() if last_trigger else None,
        "sessions_since_trigger": elapsed(last_trigger),
        "shadow": shadow_channel.summary(session),
    }


def _outcome_backlog(session: Session, today: dt.date) -> dict[str, Any]:
    """Allowed decisions whose horizon has matured vs the outcomes materialised.

    Uses the qp trading calendar, so a Friday decision matured by Monday counts one
    session.  Limited to the last ``OUTCOME_LOOKBACK_SESSIONS`` open sessions: older
    holes are history, not an operational signal.
    """
    open_days = _open_days(session, today)
    position = {d: i for i, d in enumerate(open_days)}
    window_start = open_days[max(0, len(open_days) - OUTCOME_LOOKBACK_SESSIONS)] if open_days else None

    selected = TargetDecision.run_id.in_(scheduled_run_ids(today))
    allowed: dict[dt.date, int] = {}
    if window_start is not None:
        allowed = {
            row[0]: int(row[1])
            for row in session.execute(
                select(TargetDecision.decision_date, func.count())
                .where(
                    TargetDecision.decision_state == "allowed",
                    selected,
                    TargetDecision.decision_date >= window_start,
                    TargetDecision.decision_date <= today,
                )
                .group_by(TargetDecision.decision_date)
            ).all()
        }

    materialised: dict[dt.date, dict[int, int]] = {}
    if window_start is not None:
        for day, horizon, count in session.execute(
            select(TargetDecision.decision_date, DecisionOutcome.horizon_sessions, func.count())
            .join(DecisionOutcome, DecisionOutcome.decision_id == TargetDecision.id)
            .where(
                TargetDecision.decision_state == "allowed",
                selected,
                TargetDecision.decision_date >= window_start,
                TargetDecision.decision_date <= today,
            )
            .group_by(TargetDecision.decision_date, DecisionOutcome.horizon_sessions)
        ).all():
            materialised.setdefault(day, {})[int(horizon)] = int(count)

    expected = actual = 0
    detail: list[dict[str, Any]] = []
    for day, allowed_count in allowed.items():
        idx = position.get(day)
        if idx is None:
            continue
        elapsed = len(open_days) - 1 - idx
        due = [h for h in HORIZONS if h <= elapsed]
        day_expected = int(allowed_count) * len(due)
        day_actual = sum(materialised.get(day, {}).get(h, 0) for h in due)
        expected += day_expected
        actual += day_actual
        if day_expected != day_actual:
            detail.append({"date": day.isoformat(), "due": due, "expected": day_expected, "actual": day_actual})
    return {
        "expected": expected,
        "actual": actual,
        "entry_conflict_ids": conflicting_decision_ids(session, as_of=today, start=window_start, scheduled_only=True)
        if allowed
        else [],
        "short_days": detail[:10],
        "lookback_sessions": OUTCOME_LOOKBACK_SESSIONS,
        "window_start": window_start.isoformat() if window_start else None,
    }


def execution_source(run: JobRun | None) -> str:
    """Explicit source label for a job run; never infer manual from timing alone."""
    if run is None:
        return "unknown"
    trigger = str(run.trigger or "").lower()
    if trigger == "timer":
        return "scheduled_retry" if "retry" in str(run.job_name or "").lower() else "scheduled"
    if trigger in ("manual", "api"):
        return "manual"
    if trigger == "replay":
        return "replay"
    return trigger or "unknown"


def delivery_summaries(session: Session, rows: list[Outbox]) -> dict[int, dict[str, Any]]:
    """Batch the overview history without changing the delivery proof rules."""
    if not rows:
        return {}
    grouped: dict[int, list[DeliveryAttempt]] = {row.id: [] for row in rows}
    job_ids = {row.source_job_run_id for row in rows if row.source_job_run_id}
    for attempt in session.scalars(
        select(DeliveryAttempt)
        .where(DeliveryAttempt.outbox_id.in_(list(grouped)))
        .order_by(DeliveryAttempt.at, DeliveryAttempt.id)
    ):
        grouped[attempt.outbox_id].append(attempt)
        sender = (attempt.detail or {}).get("send_job_run_id")
        if type(sender) is int:
            job_ids.add(sender)
    jobs = {job.id: job for job in session.scalars(select(JobRun).where(JobRun.id.in_(job_ids)))}
    return {row.id: delivery_summary(session, row, attempts=grouped[row.id], jobs=jobs) for row in rows}


def delivery_summary(
    session: Session,
    outbox: Outbox,
    *,
    attempts: list[DeliveryAttempt] | None = None,
    jobs: dict[int, JobRun] | None = None,
) -> dict[str, Any]:
    """Describe how a live notification was delivered, including recovery mode.

    ``natural`` = first attempt succeeded from a scheduled run.  ``retry`` =
    automatic retry recovered.  ``manual`` = the outbox was produced by a manual
    job run, or (only when the source is unknown) the attempt pattern exceeded
    the automatic budget.  Timing alone is never presented as proof of manual
    recovery for a known scheduled run.
    """

    def lookup(job_id: int) -> JobRun | None:
        return session.get(JobRun, job_id) if jobs is None else jobs.get(job_id)

    if attempts is None:
        attempts = list(
            session.scalars(
                select(DeliveryAttempt)
                .where(DeliveryAttempt.outbox_id == outbox.id)
                .order_by(DeliveryAttempt.at, DeliveryAttempt.id)
            )
        )
    max_attempts = get_settings().notify_max_attempts

    def number(attempt: DeliveryAttempt, index: int) -> int:
        value = (attempt.detail or {}).get("attempt")
        if value is None:
            return index
        try:
            return int(value)
        except (TypeError, ValueError):
            return index

    successes = [attempt for attempt in attempts if attempt.ok is True]
    failures = [attempt for attempt in attempts if attempt.ok is False]
    first_attempt_ok = bool(attempts and attempts[0].ok is True)
    last_ok = successes[-1] if successes else None
    last_ok_no = number(last_ok, len(attempts)) if last_ok is not None else None
    gap_hours = None
    if last_ok is not None and outbox.created_at is not None:
        gap_hours = round((last_ok.at - outbox.created_at).total_seconds() / 3600, 2)
    source_run = lookup(outbox.source_job_run_id) if outbox.source_job_run_id else None
    source = execution_source(source_run)
    source_known = source not in ("unknown", "test")
    heuristic_manual = bool(
        successes
        and not first_attempt_ok
        and ((last_ok_no is not None and last_ok_no > max_attempts) or (gap_hours is not None and gap_hours > 1))
    )
    last_detail = (last_ok.detail or {}) if last_ok is not None else {}
    send_run_id = last_detail.get("send_job_run_id")
    send_run = lookup(send_run_id) if type(send_run_id) is int else None
    send_source = execution_source(send_run) if send_run and send_run.job_name == "notify.send" else "unknown"
    message_id = last_detail.get("message_id")
    if not successes:
        recovery = "failed" if attempts else "unknown"
    elif source in ("manual", "replay") or send_source in ("manual", "replay"):
        recovery = "manual"
    elif first_attempt_ok:
        proven = (
            len(attempts) == 1
            and last_ok_no == 1
            and source == "scheduled"
            and send_source == "scheduled"
            and type(message_id) is int
            and message_id > 0
        )
        recovery = "natural" if proven else "unknown"
    elif send_source == "unknown" and not source_known and heuristic_manual:
        recovery = "manual"
    else:
        recovery = "retry"
    return {
        "execution_source": source,
        "send_execution_source": send_source,
        "send_job_run_id": send_run_id,
        "message_id": message_id,
        "recovery_basis": "execution_source" if source_known or send_source != "unknown" else "attempt_heuristic",
        "source_job_run_id": outbox.source_job_run_id,
        "attempts": len(attempts),
        "failed": len(failures),
        "successful": len(successes),
        "first_attempt_ok": first_attempt_ok,
        "last_ok_attempt": last_ok_no,
        "first_attempt_at": attempts[0].at.isoformat() if attempts else None,
        "first_failed_at": failures[0].at.isoformat() if failures else None,
        "last_ok_at": last_ok.at.isoformat() if last_ok is not None else None,
        "gap_hours": gap_hours,
        "max_auto_attempts": max_attempts,
        "recovery": recovery,
    }


def _report_matches(session: Session, outbox: Outbox, run: EodRun) -> bool:
    """Both daily report formats carry the EOD attempt in the stored JSON."""
    try:
        body = json.loads(outbox.body)
    except (ValueError, TypeError):
        return False
    if not isinstance(body, dict):
        return False
    if "attempts" not in body and "report_type" not in body:
        # Pre-v2 deliveries have no attempt field. Only an unambiguous day
        # can be attributed from the date in the delivery key alone.
        return (
            session.scalar(select(func.count()).select_from(EodRun).where(EodRun.decision_date == run.decision_date))
            == 1
        )
    attempts = body.get("attempts")
    latest = attempts.get("latest") if isinstance(attempts, dict) else None
    return (
        isinstance(latest, dict)
        and latest.get("run_id") == run.run_id
        and body.get("trade_date") == run.decision_date.isoformat()
    )


def formal_evaluation(run: JobRun | None, day: dt.date) -> bool:
    if run is None or run.job_name != "signals.acceptance" or run.trigger != "timer":
        return False
    started = run.started_at.astimezone(CST)
    return started.date() == day and (started.hour, started.minute) == (17, 50)


def accepted_timer_run(run: EodRun | None, acceptance: JobRun | None) -> bool:
    """A formal pass must attest to the exact scheduled EOD attempt being displayed."""
    if run is None or acceptance is None or acceptance.status != "succeeded":
        return False
    result = acceptance.result
    if (
        not isinstance(result, dict)
        or not formal_evaluation(acceptance, run.decision_date)
        or result.get("formal_evaluation") is not True
        or result.get("evaluation_run_id") != acceptance.id
        or result.get("verdict") != "PASS"
        or result.get("ok") is not True
        or result.get("date") != run.decision_date.isoformat()
        or result.get("run_quality") not in ("natural", "retry_recovered")
        or not isinstance(result.get("checks"), list)
    ):
        return False
    # Historical jobs may have had their result replaced by a later re-evaluation.
    try:
        generated = dt.datetime.fromisoformat(result["generated_at"])
        if not (
            acceptance.finished_at
            and run.finished_at
            and run.finished_at <= generated <= acceptance.finished_at
            and acceptance.started_at <= generated
        ):
            return False
        if result["run_quality"] == "retry_recovered":
            delivery = result["delivery"]
            delivered = dt.datetime.fromisoformat(delivery["last_ok_at"])
            if not (
                delivery["recovery"] == "retry"
                and delivery["execution_source"] in ("scheduled", "scheduled_retry")
                and delivery["send_execution_source"] == "scheduled"
                and type(delivery["message_id"]) is int
                and delivery["message_id"] > 0
                and delivered.astimezone(CST).date() == run.decision_date
                and delivered <= acceptance.started_at
            ):
                return False
    except (KeyError, ValueError, TypeError):
        return False
    evidence = [item for item in result["checks"] if isinstance(item, dict) and item.get("id") == "A1_run"]
    return (
        len(evidence) == 1
        and evidence[0].get("status") == "PASS"
        and isinstance(evidence[0].get("metrics"), dict)
        and evidence[0]["metrics"].get("run_id") == run.run_id
    )


def _trigger_keys(rows: list[TargetDecision]) -> set[tuple[str, str, str, str]]:
    return {
        key
        for row in rows
        if row.data_status == "ok" and row.raw_trigger_count > 0
        for signal in row.raw_signals or []
        if isinstance(signal, dict) and (key := signal_key({**signal, "code": row.code})) is not None
    }


def evaluate(
    session: Session, day: dt.date, *, today: dt.date | None = None, evaluation_run_id: int | None = None
) -> dict[str, Any]:
    today = today or dt.date.today()
    checks: list[dict[str, Any]] = []
    run = scheduled_run(session, day)
    current = (TargetDecision.decision_date == day, TargetDecision.run_id == (run.run_id if run else None))
    decisions = list(session.scalars(select(TargetDecision).where(*current)))
    by_state: dict[str, int] = {}
    for row in decisions:
        by_state[row.decision_state] = by_state.get(row.decision_state, 0) + 1
    triggered = [row for row in decisions if (row.raw_trigger_count or 0) > 0]

    # A1 — the day has a terminal, successful (or explicitly partial) run
    if run is None:
        checks.append(_check("A1_run", "FAIL", "no EOD run for this date"))
    else:
        ok = run.status in ("success", "partial") and run.finished_at is not None
        checks.append(
            _check(
                "A1_run",
                "PASS" if ok else "FAIL",
                f"run {run.run_id} attempt {run.attempt_no}: "
                f"{run.status}/{run.decision_outcome}, finished={run.finished_at is not None}",
                run_id=run.run_id,
                attempt=run.attempt_no,
                state=run.status,
            )
        )

    # A2 — every universe member has a decision row
    expected_codes = {t.code for t in TARGETS}
    codes = {row.code for row in decisions}
    missing = sorted(expected_codes - codes)
    extra = sorted(codes - expected_codes)
    target_count = run.target_count if run is not None else 0
    ok = target_count == len(TARGETS) and len(decisions) == len(TARGETS) and not missing and not extra
    checks.append(
        _check(
            "A2_universe",
            "PASS" if ok else "FAIL",
            f"target={target_count} decisions={len(decisions)} missing={len(missing)} extra={len(extra)}",
            universe=len(TARGETS),
            missing=missing[:10],
            extra=extra[:10],
        )
    )

    # A3 — run counts agree with the decision rows
    failed_rows = by_state.get("data_failed", 0)
    evaluated_rows = len([row for row in decisions if row.data_status == "ok"])
    if run is None:
        checks.append(_check("A3_counts", "FAIL", "no run"))
    else:
        ok = (
            run.failed_count == failed_rows
            and run.evaluated_count == evaluated_rows
            and run.signal_count == (run.allowed_signal_count + run.blocked_signal_count)
            and (run.signal_count == 0 or by_state.get("allowed", 0) + by_state.get("blocked", 0) > 0)
            and sum(by_state.values()) == len(decisions)
        )
        checks.append(
            _check(
                "A3_counts",
                "PASS" if ok else "FAIL",
                f"failed={run.failed_count}/{failed_rows} "
                f"evaluated={run.evaluated_count}/{evaluated_rows} "
                f"signals={run.signal_count}="
                f"{run.allowed_signal_count}+{run.blocked_signal_count}",
                states=by_state,
            )
        )

    # A4 — data failures are only acceptable on a partial run
    if run is None:
        checks.append(_check("A4_data", "FAIL", "no run"))
    elif failed_rows == 0 and run.failed_count == 0:
        checks.append(_check("A4_data", "PASS", "no data failures", failed=0))
    elif run.status == "partial":
        checks.append(_check("A4_data", "WARN", f"partial run with {failed_rows} data failures", failed=failed_rows))
    else:
        checks.append(
            _check("A4_data", "FAIL", f"{failed_rows} data failures on a {run.status} run", failed=failed_rows)
        )

    # A5 — risk gate snapshot exists and is interpretable
    if run is None:
        checks.append(_check("A5_risk", "FAIL", "no run"))
    else:
        risk = session.scalar(
            select(RiskSnapshot).where(RiskSnapshot.run_id == run.run_id).order_by(RiskSnapshot.id.desc()).limit(1)
        )
        if risk is None:
            checks.append(_check("A5_risk", "WARN", "no risk snapshot"))
        elif risk.level == "unavailable":
            checks.append(_check("A5_risk", "WARN", "risk level unavailable"))
        else:
            checks.append(_check("A5_risk", "PASS", f"risk level {risk.level}", level=risk.level))

    # A6 — stored trend signals are consistent with the decisions that triggered
    signals = list(session.scalars(select(TrendSignal).where(TrendSignal.decision_date == day)))
    triggered_codes = {row.code for row in triggered if row.data_status == "ok"}
    # Only scheduled attempts write shared signals. Match the storage key,
    # including bar date, so a different signal for the same ETF cannot hide an orphan.
    current_keys = _trigger_keys(triggered)
    previous = list(
        session.scalars(
            select(TargetDecision)
            .join(EodRun, EodRun.run_id == TargetDecision.run_id)
            .where(
                TargetDecision.decision_date == day,
                EodRun.decision_date == day,
                TargetDecision.run_id != (run.run_id if run else None),
                scheduled_run_filter(),
                EodRun.status.in_(("success", "partial")),
                TargetDecision.data_status == "ok",
                TargetDecision.raw_trigger_count > 0,
            )
        )
    )
    previous_keys = _trigger_keys(previous)
    stored = {(s.code, s.signal_type, s.period, s.data_date.isoformat() if s.data_date else ""): s for s in signals}
    orphans = sorted({key[0] for key in stored.keys() - current_keys - previous_keys})
    signals = [s for key, s in stored.items() if key in current_keys]
    if run is None:
        checks.append(_check("A6_signals", "FAIL", "no run"))
    elif orphans:
        checks.append(
            _check("A6_signals", "FAIL", f"{len(orphans)} codes have signals without a trigger", orphans=orphans[:10])
        )
    elif run.signal_count > 0 and not signals:
        checks.append(
            _check(
                "A6_signals",
                "WARN",
                f"{run.signal_count} planned signals but no rows stored (fully deduplicated against earlier dates?)",
                signals=0,
            )
        )
    else:
        checks.append(
            _check(
                "A6_signals",
                "PASS",
                f"{len(signals)} stored signals, {len(triggered_codes)} triggering codes",
                signals=len(signals),
                triggered=len(triggered_codes),
            )
        )

    # A7 — matured allowed decisions have their outcome rows (global backlog)
    backlog = _outcome_backlog(session, today)
    if conflicts := backlog["entry_conflict_ids"]:
        checks.append(
            _check(
                "A7_outcomes",
                "FAIL",
                f"{len(conflicts)} allowed decisions have conflicting entry evidence across horizons",
                expected=backlog["expected"],
                actual=backlog["actual"],
                entry_conflicts=len(conflicts),
                entry_conflict_ids=conflicts[:10],
                short_days=backlog["short_days"],
            )
        )
    elif backlog["expected"] == 0:
        checks.append(_check("A7_outcomes", "PASS", "no matured horizon in the lookback window", expected=0, actual=0))
    else:
        ratio = backlog["actual"] / backlog["expected"]
        status = "PASS" if ratio >= 1 else ("WARN" if ratio >= DUE_MIN_RATIO else "FAIL")
        checks.append(
            _check(
                "A7_outcomes",
                status,
                f"{backlog['actual']}/{backlog['expected']} due outcomes "
                f"materialised ({ratio:.0%}, last {backlog['lookback_sessions']} sessions)",
                expected=backlog["expected"],
                actual=backlog["actual"],
                ratio=round(ratio, 4),
                short_days=backlog["short_days"],
            )
        )

    # A8 — the daily notification for this date was actually sent.  Depending on
    # the report mode at the time, the delivery is either the dedicated watchdog
    # row or the combined 17:40 row; both are valid daily deliveries.
    daily_keys = (f"watchdog:{day.isoformat()}:daily", f"daily-combined:{day.isoformat()}")
    candidates = list(
        session.scalars(select(Outbox).where(Outbox.dedup_key.in_(daily_keys)).order_by(Outbox.id.desc()))
    )
    outbox = next(
        (row for row in candidates if row.status == "sent" and row.mode == "live"),
        candidates[0] if candidates else None,
    )
    live_mode = get_settings().signals_notify_mode.strip().lower() == "live"
    delivery = delivery_summary(session, outbox) if outbox is not None else None
    evaluation = session.get(JobRun, evaluation_run_id) if evaluation_run_id is not None else None
    formal = formal_evaluation(evaluation, day) and today == day
    if outbox is None:
        checks.append(_check("A8_notify", "WARN", "no daily notification row (watchdog or combined)"))
    elif outbox.mode != "live" or not live_mode:
        checks.append(
            _check(
                "A8_notify",
                "WARN",
                "signal notifications are shadow",
                mode=outbox.mode,
                outbox_status=outbox.status,
                dedup_key=outbox.dedup_key,
                delivery=delivery,
            )
        )
    elif (
        formal
        and evaluation is not None
        and delivery
        and delivery["last_ok_at"]
        and dt.datetime.fromisoformat(delivery["last_ok_at"]) > evaluation.started_at
    ):
        checks.append(_check("A8_notify", "FAIL", "delivery receipt after formal acceptance cutoff", delivery=delivery))
    elif formal and run is not None and not _report_matches(session, outbox, run):
        checks.append(
            _check("A8_notify", "FAIL", "daily report does not attest to this EOD attempt", delivery=delivery)
        )
    elif outbox.status == "sent":
        attempts = delivery["successful"] if delivery is not None else 0
        recovery = delivery["recovery"] if delivery is not None else "unknown"
        checks.append(
            _check(
                "A8_notify",
                "PASS" if attempts else "WARN",
                f"sent via {outbox.dedup_key}, {attempts} successful delivery attempt(s), recovery={recovery}",
                mode=outbox.mode,
                attempts=attempts,
                dedup_key=outbox.dedup_key,
                delivery=delivery,
            )
        )
    else:
        checks.append(
            _check(
                "A8_notify",
                "FAIL",
                f"daily notification {outbox.status} via {outbox.dedup_key}",
                mode=outbox.mode,
                outbox_status=outbox.status,
                dedup_key=outbox.dedup_key,
                delivery=delivery,
            )
        )

    # A9 — one decision per code, one row per attempt number
    dup_codes = session.execute(
        select(TargetDecision.code, func.count()).where(*current).group_by(TargetDecision.code).having(func.count() > 1)
    ).all()
    runs = list(session.scalars(select(EodRun).where(EodRun.decision_date == day, scheduled_run_filter())))
    attempts = [r.attempt_no for r in runs]
    ok = not dup_codes and len(set(attempts)) == len(attempts)
    checks.append(
        _check(
            "A9_duplicates",
            "PASS" if ok else "FAIL",
            f"runs={len(runs)} attempts={sorted(attempts)} duplicate_codes={len(dup_codes)}",
            duplicate_codes=[c for c, _ in dup_codes][:10],
        )
    )

    # A10 — the market inputs for the day exist
    index_rows = (
        session.scalar(
            select(func.count(func.distinct(IndexClose.symbol))).where(
                IndexClose.origin == "qp", IndexClose.trade_date == day
            )
        )
        or 0
    )
    open_day = (
        session.scalar(
            select(func.count())
            .select_from(TradingDay)
            .where(TradingDay.origin == "qp", TradingDay.date == day, TradingDay.is_open.is_(True))
        )
        or 0
    )
    if not open_day:
        status = "FAIL"
    elif index_rows >= INDEX_SYMBOLS_EXPECTED:
        status = "PASS"
    else:
        # market.index_close runs at 16:30; an intraday check must not fail on that.
        status = "WARN" if day >= today else "FAIL"
    checks.append(
        _check(
            "A10_inputs",
            status,
            f"index_close symbols={index_rows} (>= {INDEX_SYMBOLS_EXPECTED}), open calendar day={open_day}",
            index_symbols=index_rows,
            open_day=open_day,
        )
    )

    failed = [c["id"] for c in checks if c["status"] == "FAIL"]
    warned = [c["id"] for c in checks if c["status"] == "WARN"]
    verdict = "FAIL" if failed else ("WARN" if warned else "PASS")
    recovery = delivery["recovery"] if delivery is not None else "unknown"
    if verdict == "FAIL":
        run_quality = "failed"
    elif verdict == "WARN":
        run_quality = "warn"
    elif recovery == "manual":
        run_quality = "manual_recovered"
    elif recovery == "retry":
        run_quality = "retry_recovered"
    elif not formal:
        run_quality = "reassessed"
    elif recovery != "natural" or delivery is None or evaluation is None:
        run_quality = "unverified"
    else:
        delivered = dt.datetime.fromisoformat(delivery["last_ok_at"])
        on_time = delivered.astimezone(CST).date() == day and delivered <= evaluation.started_at
        run_quality = "natural" if on_time else "unverified"
    return {
        "date": day.isoformat(),
        "verdict": verdict,
        "run_quality": run_quality,
        "natural_pass": run_quality == "natural",
        "evaluation_run_id": evaluation_run_id,
        "formal_evaluation": formal,
        "failed": failed,
        "warned": warned,
        "checks": checks,
        "delivery": delivery,
        "strategy": _strategy_summary(session, today),
        "generated_at": dt.datetime.now(dt.UTC).isoformat(),
    }


def latest_decision_date(session: Session, on_or_before: dt.date) -> dt.date | None:
    return session.scalar(
        select(func.max(EodRun.decision_date)).where(EodRun.decision_date <= on_or_before, scheduled_run_filter())
    )
