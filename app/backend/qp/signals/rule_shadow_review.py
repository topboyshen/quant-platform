"""Read-only audit of scheduled rule-shadow coverage and settlement at 17:00 Shanghai time."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
from collections import Counter, defaultdict
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from qp.db import get_engine
from qp.market.trading_calendar import day_status
from qp.models.ops import JobRun
from qp.models.signals import RuleShadowOutcome, RuleShadowSignal
from qp.signals.outcomes import HORIZONS
from qp.signals.return_convention import RETURN_CONVENTION_VERSION
from qp.signals.rule_shadow import V2_RULE, V2_SIGNAL_TYPE, entry_conflict
from qp.signals.universe import TARGETS

CST = ZoneInfo("Asia/Shanghai")
CUTOFF = dt.time(17)
GENERATE = "signals.rule_shadow"
COLLECT = "signals.rule_shadow_outcomes"
DIAGNOSTICS = (
    "conflicts invalid_bar_count benchmark_error calendar_holes covered_by_job_id "
    "blocked skipped inserted triggered skipped_cooldown bound due remaining error"
).split()


def _at(day, clock=CUTOFF):
    return dt.datetime.combine(day, clock, tzinfo=CST)


def _attempt(job, day, primary=None):
    data = job.result if isinstance(job.result, dict) else {}
    generation = job.job_name == GENERATE
    expected = {"day" if generation else "as_of": day.isoformat(), "ok": True}
    gate = data.get("upstream_gate") if isinstance(data.get("upstream_gate"), dict) else {}
    noop = bool(primary and data.get("skipped") == "already_covered")
    if noop:
        expected["covered_by_job_id"] = primary["job_id"]
    elif generation:
        expected.update(
            checked=len(TARGETS),
            expected=len(TARGETS),
            no_bar=0,
            insufficient_history=0,
            invalid_volume=0,
            failed=0,
            issues=[],
        )
    else:
        expected.update(
            benchmark_ok=True, data_gap_count=0, waiting_data=0, remaining=0, failed=0, failures=[], data_gaps=[]
        )
    errors = [key for key, val in expected.items() if type(data.get(key)) is not type(val) or data[key] != val]
    if (
        job.error
        or job.status != "succeeded"
        or not job.finished_at
        or not job.started_at <= job.finished_at <= _at(day)
    ):
        errors.append("job_not_completed")
    if generation:
        if type(gate.get("eod_run_id")) is not int or gate["eod_run_id"] <= 0 or gate.get("ok") is not True:
            errors.append("upstream_gate")
        if noop and (primary["errors"] or gate.get("eod_run_id") != primary["eod_run_id"]):
            errors.append("invalid_coverage")
    if generation and not noop:
        for key in ("triggered", "inserted", "skipped_cooldown"):
            if type(data.get(key)) is not int or not 0 <= data[key] <= len(TARGETS):
                errors.append(key)
        if not errors and data["inserted"] + data["skipped_cooldown"] > data["triggered"]:
            errors.append("trigger_count_mismatch")
    if data.get("skipped") and not noop:
        errors.append("skipped")
    for key in ("blocked", "error", "benchmark_error", "conflicts", "calendar_holes"):
        if data.get(key):
            errors.append(key)
    if isinstance(data.get("gate"), dict) and data["gate"].get("reason"):
        errors.append(data["gate"]["reason"])
    return {
        "job_id": job.id,
        "job": job.job_name,
        "status": job.status,
        "errors": errors,
        "started_at": job.started_at.astimezone(CST).isoformat(),
        **({"eod_run_id": gate.get("eod_run_id")} if generation else {}),
        **{key: data[key] for key in (*expected, *DIAGNOSTICS) if key in data},
    }


def _review_day(day, jobs, samples):
    row = {"date": day.isoformat(), "attempts": [], "issues": [], "new_samples": 0, "zero_trigger": False}
    primary = None
    chosen = {}
    for job in jobs:
        clock = job.started_at.astimezone(CST).time()
        if job.job_name == GENERATE:
            if not dt.time(15, 37) <= clock < dt.time(16, 17):
                continue
            retry = clock >= dt.time(16)
            attempt = _attempt(job, day, primary if retry else None)
            if not retry:
                primary = attempt
        elif dt.time(16, 17) <= clock < CUTOFF:
            attempt = _attempt(job, day)
        else:
            continue
        row["attempts"].append(attempt)
        if attempt.get("skipped") == "already_covered" and not attempt["errors"]:
            continue
        chosen[job.job_name] = (job, attempt)
    for name, label in ((GENERATE, "generation"), (COLLECT, "outcomes")):
        job, attempt = chosen.get(name, (None, None))
        row[f"{label}_job_id"] = job.id if job else None
        row[label] = "missing" if not job else "failed" if attempt["errors"] else "ok"
        if row[label] != "ok":
            row["issues"].append({"reason": f"{label}_{row[label]}"})
    if row["generation"] != "ok":
        return row, []
    job, attempt = chosen[GENERATE]
    if attempt is not primary:
        row["generation"] = "recovered"
        if primary is None:
            row["issues"].append({"reason": "primary_missing"})
    gate_id = attempt["eod_run_id"]
    row["eod_run_id"] = gate_id
    new = [
        sample
        for sample in samples
        if isinstance(sample.detail, dict)
        and type(sample.detail.get("generation_job_id")) is int
        and type(sample.detail.get("eod_run_id")) is int
        and sample.detail.get("generation_job_id") == job.id
        and sample.detail.get("eod_run_id") == gate_id
        and job.started_at <= sample.recorded_at <= job.finished_at
    ]
    row.update(triggered=attempt["triggered"], new_samples=len(new), zero_trigger=attempt["triggered"] == 0)
    if len(new) != attempt["inserted"] or len(new) > attempt["triggered"]:
        row["issues"].append({"reason": "sample_binding_mismatch", "codes": [s.code for s in samples]})
        row.update(generation="failed", zero_trigger=False, new_samples=0)
        return row, []
    row["new_sample_codes"] = [s.code for s in new]
    return row, new


def _valid(outcome, entry, due):
    if (
        outcome.entry_date != entry
        or not isinstance(outcome.details, dict)
        or outcome.details.get("window_basis") != "calendar"
        or outcome.return_convention != RETURN_CONVENTION_VERSION
    ):
        return False
    if outcome.fill_status == "filled":
        return (
            outcome.exit_date == due
            and outcome.fill_reason == "next_session_open"
            and outcome.net_return is not None
            and math.isfinite(outcome.net_return)
        )
    return (
        outcome.fill_status in ("uncertain", "unfilled")
        and bool(outcome.fill_reason)
        and (outcome.exit_date == due or (outcome.fill_status == "unfilled" and outcome.exit_date is None))
        and outcome.net_return is None
        and outcome.excess_return is None
    )


def _settlements(session, days, unknown, samples):
    totals = Counter(due=0, settled=0, missing_outcomes=0, invalid_outcomes=0, immature=0, unknown_horizons=0)
    if not samples:
        return totals
    results = {
        (r.signal_id, r.horizon_sessions): r
        for r in session.scalars(
            select(RuleShadowOutcome).where(RuleShadowOutcome.signal_id.in_([s.id for s in samples]))
        )
    }
    for sample in samples:
        # A missing weekday must not shift every subsequent due date.
        gap = next((d for d in unknown if d > sample.decision_date), None)
        sessions = [d for d in days if sample.decision_date < d and (gap is None or d < gap)]
        accepted = []
        for horizon in HORIZONS:
            if len(sessions) < horizon:
                totals["unknown_horizons" if gap else "immature"] += 1
                continue
            due = sessions[horizon - 1]
            totals["due"] += 1
            outcome = results.get((sample.id, horizon))
            if not outcome or outcome.created_at > _at(due):
                reason = "missing_outcomes"
            elif outcome.created_at < _at(due, dt.time(15)) or not _valid(outcome, sessions[0], due):
                reason = "invalid_outcomes"
            elif entry_conflict([*accepted, outcome]):
                totals["invalid_outcomes"] += 1
                days[due]["issues"].append(
                    {"reason": "target_entry_conflict", "code": sample.code, "signal_id": sample.id, "horizon": horizon}
                )
                continue
            else:
                accepted.append(outcome)
                totals["settled"] += 1
                continue
            totals[reason] += 1
            days[due]["issues"].append(
                {"reason": reason, "code": sample.code, "signal_id": sample.id, "horizon": horizon}
            )
    return totals


def review(session: Session, *, start: dt.date, end: dt.date, now: dt.datetime | None = None) -> dict:
    """Evaluate only elapsed local cutoffs. This report does not assess returns or promote rules."""
    if end < start:
        raise ValueError("end must be on or after start")
    if now is not None and now.tzinfo is None:
        raise ValueError("now must be timezone aware")
    local = (now or dt.datetime.now(CST)).astimezone(CST)
    as_of = min(end, local.date() - dt.timedelta(days=int(local.time() < CUTOFF)))
    jobs, signals = defaultdict(list), defaultdict(list)
    for job in session.scalars(
        select(JobRun)
        .where(
            JobRun.trigger == "timer",
            JobRun.job_name.in_([GENERATE, COLLECT]),
            JobRun.started_at.between(_at(start, dt.time()), _at(as_of)),
        )
        .order_by(JobRun.started_at, JobRun.id)
    ):
        jobs[job.started_at.astimezone(CST).date()].append(job)
    for signal in session.scalars(
        select(RuleShadowSignal)
        .where(
            RuleShadowSignal.rule_version == V2_RULE,
            RuleShadowSignal.signal_type == V2_SIGNAL_TYPE,
            RuleShadowSignal.decision_date.between(start, as_of),
        )
        .order_by(RuleShadowSignal.id)
    ):
        signals[signal.decision_date].append(signal)

    days, unknown, samples = {}, [], []
    for offset in range((as_of - start).days + 1):
        day = start + dt.timedelta(days=offset)
        status = day_status(session, day)
        if not status.is_known:
            unknown.append(day)
        elif status.is_open:
            days[day], new = _review_day(day, jobs[day], signals[day])
            samples.extend(new)
    summary = _settlements(session, days, unknown, samples)
    rows = list(days.values())
    summary.update(
        trading_days=len(rows),
        missing_days=sum(
            "missing" in (r["generation"], r["outcomes"]) or {"reason": "primary_missing"} in r["issues"] for r in rows
        ),
        failed_days=sum("failed" in (r["generation"], r["outcomes"]) for r in rows),
        recovered_days=sum(r["generation"] == "recovered" for r in rows),
        zero_trigger_days=sum(r["zero_trigger"] for r in rows),
        new_samples=len(samples),
    )
    issues = bool(unknown or any(r["issues"] for r in rows))
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "as_of": as_of.isoformat(),
        "status": "issues" if issues else "healthy" if as_of == end and rows else "pending",
        "summary": dict(summary),
        "calendar_unknown": [d.isoformat() for d in unknown],
        "days": rows,
    }


def main(argv=None, *, now=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=dt.date.fromisoformat, required=True)
    parser.add_argument("--end", type=dt.date.fromisoformat, required=True)
    args = parser.parse_args(argv)
    if args.start > args.end:
        parser.error("--start must not be later than --end")
    with Session(get_engine(), autoflush=False) as session:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        result = review(session, start=args.start, end=args.end, now=now)
    print(json.dumps(result, ensure_ascii=False))
    return int(result["status"] == "issues")


if __name__ == "__main__":
    raise SystemExit(main())
