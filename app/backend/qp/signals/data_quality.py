"""Read-only signal collection diagnostics for historical and weekly reports.

Count repeated daily decisions for (code, signal_type, data_date) once, using
the earliest usable T+20 fill. All observations respect the reporting cutoff.
"""

from __future__ import annotations

import datetime as dt
import math
import statistics
from collections import defaultdict
from collections.abc import Mapping
from typing import Any

from sqlalchemy import Date, cast, func, select
from sqlalchemy.orm import Session

from qp.models.market import TradingDay
from qp.models.ops import JobRun
from qp.models.signals import EodRun, RiskSnapshot
from qp.signals.acceptance import accepted_timer_run
from qp.signals.chain_base import CST, natural_batch_key, scheduled_run_filter
from qp.signals.chain_read import day_end, decision_rows, unverified_native_fill

EventKey = tuple[str, str, str]
MACRO_FIELDS = frozenset({"vix", "us_10y", "crude_oil"})
HORIZON = 20


def signal_source(signal: object, trade_date: dt.date) -> tuple[str, dt.date] | None:
    """Daily bars belong to the close. A weekly bar can repeat on later closes."""
    if not isinstance(signal, dict):
        return None
    kind, detail = signal.get("signal_type"), signal.get("detail")
    if not isinstance(kind, str) or not (kind := kind.strip()):
        return None
    outer = signal.get("data_date")
    inner = detail.get("data_date") if isinstance(detail, dict) else None
    if inner is not None and outer is not None and inner != outer:
        return None
    stamp = inner if inner is not None else outer
    if not isinstance(stamp, str):
        return None
    try:
        day = dt.date.fromisoformat(stamp)
    except ValueError:
        return None
    daily = kind == "volume_breakout_ma60" or signal.get("period") == "D"
    if day.isoformat() != stamp or day > trade_date or (daily and day != trade_date):
        return None
    return kind, day


def _event_keys(row: Mapping[str, Any]) -> set[EventKey]:
    """Collapse daily decisions to unique signal events."""
    keys: set[EventKey] = set()
    raw = row["raw_signals"]
    if not isinstance(raw, list) or len(raw) != row["raw_trigger_count"]:
        return set()
    for signal in raw:
        source = signal_source(signal, row["trade_date"])
        if source is None:
            return set()
        kind, day = source
        keys.add((row["code"], kind, day.isoformat()))
    return keys


def _stats(event_rows: Mapping[EventKey, dict[str, Any]]) -> dict[str, Any]:
    values = list(event_rows.values())
    net = [float(item["net_return"]) for item in values]
    excess = [float(item["excess_return"]) for item in values]
    entries = [item["entry_date"] for item in values if item["entry_date"] is not None]
    latest_exit = max((item["exit_date"] for item in values), default=None)
    latest_collection = max((item["collected_at"] for item in values), default=None)
    return {
        "latest_exit_date": latest_exit.isoformat() if latest_exit else None,
        "latest_collected_at": latest_collection.astimezone(CST).isoformat() if latest_collection else None,
        "matured_t20_events": len(values),
        "avg_net_return": statistics.mean(net) if net else None,
        "median_net_return": statistics.median(net) if net else None,
        "avg_excess_return": statistics.mean(excess) if excess else None,
        "median_excess_return": statistics.median(excess) if excess else None,
        "win_rate": (sum(1 for value in net if value > 0) / len(net)) if net else None,
        "latest_entry_date": max(entries).isoformat() if entries else None,
    }


def _allowed_decision(row: Mapping[str, Any]) -> bool:
    return (
        row["batch_key"] == natural_batch_key(row["trade_date"])
        and row["run_status"] == "success"
        and row["failed_count"] == 0
        and row["decision_state"] == "allowed"
        and row["raw_trigger_count"] > 0
        and row["signal_state"] == "triggered"
        and row["risk_state"] == "allowed"
        and row["verdict"] == "eligible"
        and row["eligibility_run_id"] == str(row["run_id"])
    )


def _outcome_status(row: Mapping[str, Any]) -> str:
    # Check validity *after* revision selection. A withdrawn fill must never
    # reappear via the legacy outcome table or a search for earlier fills.
    if row["result_state"] in ("invalid", "expired_uncollected"):
        return str(row["result_state"])
    if row["result_state"] in (None, "pending_maturity"):
        return "pending"
    entry, exit_day = row["entry_date"], row["exit_date"]
    if (
        not unverified_native_fill(row)
        and row["source_kind"] == "native"
        and row["result_state"] == "matured"
        and row["execution_state"] == "filled"
        and entry
        and exit_day
        and row["evaluation_as_of"]
        and row["trade_date"] < entry
        and row.get("session_window_verified") is True
        and exit_day <= row["evaluation_as_of"]
        and all(row[key] is not None and math.isfinite(row[key]) for key in ("net_return", "excess_return"))
    ):
        return "matured"
    return "unverified"


def _complete_runs(rows: list[dict[str, Any]]) -> set[int]:
    """Verify coverage using the frozen universe and the actual per-attempt decisions."""
    by_run: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_run[row["run_id"]].append(row)
    complete = set()
    for run_id, batch in by_run.items():
        first = batch[0]
        if (
            first["batch_key"] == natural_batch_key(first["trade_date"])
            and first["expected_target_count"] == first["target_count"] == first["evaluated_count"] == len(batch)
            and all(row["universe_version"] == first["batch_universe"] and row["data_status"] == "ok" for row in batch)
        ):
            complete.add(run_id)
    return complete


def _event_summary(rows: list[dict[str, Any]], today: dt.date, complete: set[int]) -> dict[str, Any]:
    live = [row for row in rows if row["run_id"] in complete and _allowed_decision(row)]
    # Rows are ordered by decision date and id. Keep the earliest usable fill
    # per event. If there is none, surface outstanding collection before a
    # terminal unfilled result from another repetition of the same signal.
    rank = {"matured": 0, "unverified": 1, "expired_uncollected": 2, "pending": 3, "invalid": 4}
    events: dict[EventKey, tuple[str, dict[str, Any]]] = {}
    for row in live:
        status = _outcome_status(row)
        keys = _event_keys(row)
        if not keys:
            # Preserve the gap without inventing a usable event.
            events[row["code"], "unverified", row["attempt_id"]] = ("unverified", row)
        for key in keys:
            if key not in events or rank[status] < rank[events[key][0]]:
                events[key] = (status, row)
    filled = {key: row for key, (state, row) in events.items() if state == "matured"}
    due = overdue = unknown_date = unresolved = 0
    evidence = []
    for key, (state, row) in sorted(events.items()):
        expected = row["expected_maturity_date"] or row["exit_date"]
        if expected is None:
            unknown_date += 1
            # A fresh decision cannot yet have seen 20 sessions. Once that
            # is possible, a missing calendar must not hide stalled collection.
            if state == "pending" and (today - row["trade_date"]).days >= HORIZON:
                unresolved += 1
        elif expected <= today:
            due += 1
        if state == "expired_uncollected" or (state == "pending" and expected and expected < today):
            overdue += 1
        evidence.append(
            {
                "event": list(key),
                "state": state,
                "decision_uid": row["decision_uid"],
                "run_id": row["run_id"],
                "attempt_id": row["attempt_id"],
                "outcome_uid": row["outcome_uid"],
                "revision": row["revision"],
                "expected_maturity_date": expected.isoformat() if expected else None,
            }
        )
    latest = max((row["trade_date"] for row in live), default=None)
    return {
        "live_allowed_decisions": len(live),
        "live_allowed_events": len(events),
        "latest_allowed_date": latest.isoformat() if latest else None,
        "pending_events": sum(state in ("pending", "expired_uncollected") for state, _ in events.values()),
        "invalid_events": sum(state == "invalid" for state, _ in events.values()),
        "unverified_events": sum(state == "unverified" for state, _ in events.values()),
        "due_events": due,
        "overdue_events": overdue,
        "unknown_maturity_events": unknown_date,
        "unresolved_maturity_events": unresolved,
        "event_evidence": evidence,
        **_stats(filled),
    }


def latest_run(session: Session, today: dt.date, cutoff: dt.datetime) -> EodRun | None:
    # Never let an untracked run silently fall back to an older healthy one.
    closed_skip = (
        select(TradingDay.date)
        .where(
            TradingDay.origin == "qp",
            TradingDay.date == EodRun.decision_date,
            TradingDay.is_open.is_(False),
            cast(func.timezone("Asia/Shanghai", EodRun.started_at), Date) == EodRun.decision_date,
            EodRun.status == "skipped",
            EodRun.failed_count == 0,
            EodRun.reason_codes == ["non_trading_day"],
            EodRun.finished_at < cutoff,
        )
        .correlate(EodRun)
        .exists()
    )
    result = session.scalar(
        select(EodRun)
        .where(
            scheduled_run_filter(cutoff=cutoff),
            ~closed_skip,
            EodRun.decision_date <= today,
            EodRun.started_at < cutoff,
        )
        .order_by(EodRun.decision_date.desc(), EodRun.attempt_no.desc(), EodRun.run_id.desc())
        .limit(1)
    )
    if not result or result.finished_at is None or result.finished_at >= cutoff:
        # A later completion must not reveal a final status in yesterday's report.
        return None
    return result


def missing_macro(snapshot: RiskSnapshot | None, cutoff: dt.datetime) -> list[str]:
    if snapshot is None:
        return sorted(MACRO_FIELDS)
    missing = set(snapshot.missing_fields or [])
    for field in MACRO_FIELDS:
        value = snapshot.values.get(field)
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
            missing.add(field)
            continue
        # Current producers use Unix seconds. Older snapshots have only
        # decision_at and the EOD completion time as visibility evidence.
        for times in (snapshot.available_at, snapshot.observed_at):
            if field not in times:
                continue
            try:
                stamp = float(times[field])
                if not (
                    math.isfinite(stamp) and stamp <= snapshot.decision_at.timestamp() and stamp < cutoff.timestamp()
                ):
                    missing.add(field)
            except (TypeError, ValueError):
                missing.add(field)
    return sorted(missing)


def _holiday_receipt(session: Session, job: JobRun, cutoff: dt.datetime) -> bool:
    """Only a confirmed closure can defer to the prior trading day's acceptance."""
    if not job.finished_at or job.finished_at >= cutoff or not isinstance(job.result, dict):
        return False
    day = job.started_at.astimezone(CST).date()
    result = job.result
    if result.get("date") != day.isoformat():
        return False
    calendar = session.get(TradingDay, ("qp", day))
    if not calendar or calendar.is_open is not False:
        return False
    if job.status == "succeeded":
        return (
            result.get("ok") is True
            and result.get("skipped") == "non_trading_day"
            and result.get("calendar_source") == "qp_calendar"
        )
    # Older builds evaluated a skipped EOD as if a market session existed.
    # Preserve any unrelated failure, malformed receipt or mismatched run.
    checks = result.get("checks")
    if (
        job.status != "failed"
        or result.get("formal_evaluation") is not True
        or result.get("ok") is not False
        or not isinstance(checks, list)
        or not all(isinstance(c, dict) and c.get("status") in ("PASS", "WARN", "FAIL") for c in checks)
    ):
        return False
    failures = [c for c in checks if c["status"] == "FAIL"]
    if any(c.get("id") not in ("A1_run", "A2_universe", "A10_inputs") for c in failures):
        return False
    runs = [c.get("metrics") for c in failures if c.get("id") == "A1_run"]
    if len(runs) != 1 or not isinstance(runs[0], dict) or runs[0].get("state") != "skipped":
        return False
    run_id = runs[0].get("run_id")
    if type(run_id) is not int:
        return False
    skipped = session.scalar(
        select(EodRun.run_id).where(
            scheduled_run_filter(cutoff=cutoff),
            EodRun.decision_date == day,
            EodRun.status == "skipped",
            EodRun.reason_codes == ["non_trading_day"],
            EodRun.finished_at <= job.started_at,
            EodRun.run_id == run_id,
        )
    )
    return skipped is not None


def review(session: Session, *, as_of: dt.date) -> dict[str, Any]:
    """Report EOD, timer, input and collection issues independently of performance."""
    cutoff = day_end(as_of)
    rows = decision_rows(session, horizon=HORIZON, as_of=as_of, natural_only=True)
    complete = _complete_runs(rows)
    live_run = latest_run(session, as_of, cutoff)
    verified = live_run is not None and live_run.run_id in complete
    issues = []
    if not verified or live_run is None or live_run.status != "success" or live_run.failed_count:
        issues.append("eod")

    receipts = session.scalars(
        select(JobRun)
        .where(
            JobRun.job_name == "signals.acceptance",
            JobRun.trigger == "timer",
            JobRun.status.in_(("succeeded", "failed", "blocked", "running")),
            JobRun.started_at < cutoff,
        )
        .order_by(JobRun.started_at.desc(), JobRun.id.desc())
        .execution_options(yield_per=4)
    )
    try:
        acceptance = next((job for job in receipts if not _holiday_receipt(session, job, cutoff)), None)
    finally:
        receipts.close()
    if acceptance and (acceptance.finished_at is None or acceptance.finished_at >= cutoff):
        acceptance = None
    if not verified or not accepted_timer_run(live_run, acceptance):
        issues.append("acceptance")

    snapshot = (
        session.scalars(
            select(RiskSnapshot).where(
                RiskSnapshot.run_id == live_run.run_id,
                RiskSnapshot.decision_at < cutoff,
            )
        ).first()
        if live_run is not None and verified
        else None
    )
    missing = missing_macro(snapshot, cutoff)
    if MACRO_FIELDS <= set(missing):
        issues.append("macro")

    return {
        "issues": issues,
        "missing_fields": missing,
        "events": _event_summary(rows, as_of, complete),
    }
