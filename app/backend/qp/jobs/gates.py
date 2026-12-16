"""Same-day upstream job gates for the signal pipeline (P1).

Timers still trigger jobs, but a downstream job verifies that its upstream
``ops.job_run`` succeeded on the same Asia/Shanghai business day.  A missing,
failed, stale, or future run is returned as a structured block; the job runner
records the run with status ``blocked`` instead of silently doing work.
"""

from __future__ import annotations

import datetime as dt
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from qp.config import get_settings
from qp.market.trading_calendar import day_status as calendar_day_status
from qp.models.ops import JobRun
from qp.signals.chain_base import scheduled_run

CST = ZoneInfo("Asia/Shanghai")
MAX_FUTURE_SKEW = dt.timedelta(minutes=5)
ARTIFACT_DATE_KEYS = ("decision_date", "as_of", "business_date", "data_cutoff", "trade_date", "latest_eod", "date")


def _artifact_date(result: Any) -> dt.date | None:
    """Best-effort artifact cutoff from a job result; None means unknown."""
    if not isinstance(result, dict):
        return None
    candidates = [result]
    if isinstance(result.get("body"), dict):
        candidates.append(result["body"])
    for item in candidates:
        for key in ARTIFACT_DATE_KEYS:
            raw = item.get(key)
            if raw is None:
                continue
            try:
                return dt.date.fromisoformat(str(raw)[:10])
            except ValueError:
                continue
    return None


def require_job_success(
    engine: Any,
    upstream: str,
    *,
    now: dt.datetime | None = None,
    max_age_hours: float = 8.0,
    same_day: bool = True,
    expected_date: dt.date | None = None,
    require_latest_success: bool = False,
) -> dict[str, Any]:
    """Return ``{"ok": True, ...}`` only when the upstream succeeded today.

    When ``expected_date`` is supplied, the upstream's artifact date is part of
    the contract: missing, future, and stale dates all block with distinct
    reasons instead of only rejecting the stale case.
    """
    if not get_settings().job_gates:
        return {"ok": True, "gate": "disabled", "upstream": upstream}
    current = now or dt.datetime.now(CST)
    if current.tzinfo is None:
        current = current.replace(tzinfo=CST)
    current = current.astimezone(CST)
    with Session(engine) as session:
        run = session.scalar(
            select(JobRun)
            .where(JobRun.job_name == upstream, JobRun.status == "succeeded")
            .order_by(JobRun.finished_at.desc(), JobRun.id.desc())
            .limit(1)
        )
        latest = session.scalar(
            select(JobRun)
            .where(JobRun.job_name == upstream)
            .order_by(JobRun.started_at.desc(), JobRun.id.desc())
            .limit(1)
        )
    return _validate_run(
        upstream,
        run,
        latest,
        current=current,
        max_age_hours=max_age_hours,
        same_day=same_day,
        expected_date=expected_date,
        require_latest_success=require_latest_success,
    )


def _validate_run(
    upstream: str,
    run: JobRun | None,
    latest: JobRun | None,
    *,
    current: dt.datetime,
    max_age_hours: float,
    same_day: bool,
    expected_date: dt.date | None,
    require_latest_success: bool,
) -> dict[str, Any]:
    base: dict[str, Any] = {
        "upstream": upstream,
        "checked_at": current.isoformat(),
        "latest_run_id": latest.id if latest is not None else None,
        "latest_status": latest.status if latest is not None else None,
        "latest_started_at": latest.started_at.isoformat() if latest is not None and latest.started_at else None,
    }
    later_failure = None
    if run is not None and latest is not None and latest.id != run.id and latest.status in ("failed", "blocked"):
        later_failure = {
            "run_id": latest.id,
            "status": latest.status,
            "started_at": latest.started_at.isoformat() if latest.started_at else None,
            "error": (latest.error or "")[:200] or None,
        }
        base["later_failure"] = later_failure
    if run is None or run.finished_at is None:
        return {**base, "ok": False, "reason": "upstream_missing"}
    finished = run.finished_at
    if finished.tzinfo is None:
        finished = finished.replace(tzinfo=CST)
    finished = finished.astimezone(CST)
    if same_day and finished.date() != current.date():
        return {
            **base,
            "ok": False,
            "reason": "upstream_not_same_day",
            "upstream_run_id": run.id,
            "upstream_finished_at": finished.isoformat(),
        }
    age = current - finished
    if age < -MAX_FUTURE_SKEW:
        return {
            **base,
            "ok": False,
            "reason": "upstream_in_future",
            "upstream_run_id": run.id,
            "upstream_finished_at": finished.isoformat(),
        }
    if require_latest_success and later_failure is not None:
        return {
            **base,
            "ok": False,
            "reason": "upstream_superseded",
            "upstream_run_id": run.id,
            "upstream_finished_at": finished.isoformat(),
        }
    if age > dt.timedelta(hours=max_age_hours):
        return {
            **base,
            "ok": False,
            "reason": "upstream_stale",
            "upstream_run_id": run.id,
            "upstream_finished_at": finished.isoformat(),
            "age_hours": round(age.total_seconds() / 3600, 2),
        }
    artifact_date = _artifact_date(run.result)
    if expected_date is not None:
        if artifact_date is None:
            return {
                **base,
                "ok": False,
                "reason": "upstream_artifact_unknown",
                "upstream_run_id": run.id,
                "upstream_finished_at": finished.isoformat(),
                "artifact_date": None,
                "expected_date": expected_date.isoformat(),
            }
        if artifact_date > expected_date:
            return {
                **base,
                "ok": False,
                "reason": "upstream_artifact_future",
                "upstream_run_id": run.id,
                "upstream_finished_at": finished.isoformat(),
                "artifact_date": artifact_date.isoformat(),
                "expected_date": expected_date.isoformat(),
            }
        if artifact_date < expected_date:
            return {
                **base,
                "ok": False,
                "reason": "upstream_artifact_stale",
                "upstream_run_id": run.id,
                "upstream_finished_at": finished.isoformat(),
                "artifact_date": artifact_date.isoformat(),
                "expected_date": expected_date.isoformat(),
            }
    return {
        **base,
        "ok": True,
        "upstream_run_id": run.id,
        "upstream_finished_at": finished.isoformat(),
        "age_hours": round(age.total_seconds() / 3600, 2),
        "artifact_date": artifact_date.isoformat() if artifact_date is not None else None,
    }


def require_eod_success(
    engine: Any,
    *,
    now: dt.datetime,
    expected_date: dt.date,
    max_age_hours: float = 8.0,
    require_chain: bool = False,
) -> dict[str, Any]:
    """Adopt the latest actual EOD attempt across the first run and the retry."""
    if not get_settings().job_gates:
        return {"ok": True, "gate": "disabled", "upstream": "signals.eod"}
    current = now.astimezone(CST) if now.tzinfo else now.replace(tzinfo=CST)
    with Session(engine) as session:
        # A scheduled retry that did no work must neither replace a real
        # success nor hide a failure. A later failed or running attempt blocks.
        latest = session.scalar(
            select(JobRun)
            .where(
                JobRun.job_name.in_(("signals.eod", "signals.eod_retry")),
                JobRun.trigger == "timer",
                JobRun.status.in_(("succeeded", "failed", "blocked", "running")),
                or_(
                    JobRun.job_name != "signals.eod_retry",
                    JobRun.status != "succeeded",
                    JobRun.result["retried"].astext.is_distinct_from("false"),
                ),
            )
            .order_by(JobRun.started_at.desc(), JobRun.id.desc())
            .limit(1)
        )
        gate = _validate_run(
            latest.job_name if latest else "signals.eod",
            latest if latest and latest.status == "succeeded" else None,
            latest,
            current=current,
            max_age_hours=max_age_hours,
            same_day=True,
            expected_date=expected_date,
            require_latest_success=True,
        )
        if latest is None or not gate["ok"]:
            return gate
        if (
            expected_date != current.date()
            or latest.started_at.astimezone(CST).date() != expected_date
            or latest.finished_at is None
            or latest.finished_at < latest.started_at
        ):
            return {**gate, "ok": False, "reason": "upstream_not_same_day"}
        result = latest.result
        run_id = result.get("run_id")
        if (
            type(run_id) is not int
            or run_id <= 0
            or result.get("ok") is not True
            or result.get("status") != "success"
            or result.get("decision_date") != expected_date.isoformat()
            or (latest.job_name == "signals.eod_retry" and result.get("retried") is not True)
        ):
            return {**gate, "ok": False, "reason": "upstream_eod_invalid"}
        # EOD and retry use different job locks. A job that started first
        # may commit a later attempt, including a failed or skipped one.
        run = scheduled_run(session, expected_date)
        gate["eod_run_id"] = run_id
        if (
            run is None
            or run.run_id != run_id
            or run.decision_date != expected_date
            or run.data_date != expected_date
            or run.status != "success"
            or run.finished_at is None
            or run.started_at.astimezone(CST).date() != expected_date
            or run.finished_at.astimezone(CST).date() != expected_date
            or run.finished_at < run.started_at
            or run.finished_at > current + MAX_FUTURE_SKEW
            or current - run.finished_at > dt.timedelta(hours=max_age_hours)
            or run.failed_count != 0
            or run.target_count <= 0
            or run.evaluated_count != run.target_count
            or (latest.job_name == "signals.eod_retry" and run.attempt_no <= 1)
            or run.decision_outcome not in ("no_signal", "emitted", "blocked")
        ):
            return {**gate, "ok": False, "reason": "upstream_eod_invalid"}
        calendar = calendar_day_status(session, expected_date, origin="qp")
        if calendar.state == "unknown":
            return {
                **gate,
                "ok": False,
                "reason": "upstream_calendar_unknown",
                "calendar_reason": calendar.reason,
            }
        if calendar.state != "open":
            return {**gate, "ok": False, "reason": "upstream_not_open_day"}
        if require_chain:
            chain = result.get("record_chain")
            batch_key = chain.get("batch_key") if isinstance(chain, dict) else None
            if not isinstance(batch_key, str) or not session.scalar(
                text("""
                    SELECT count(DISTINCT d.code) = :targets
                      FROM signals.chain_batch b
                      JOIN signals.chain_decision d USING (batch_key)
                      JOIN signals.chain_decision_canonical_attempt a USING (decision_uid)
                      JOIN signals.target_decision t ON t.run_id = a.run_id AND t.code = d.code
                     WHERE b.batch_key = :batch AND b.source = 'timer' AND b.trade_date = :day
                       AND b.expected_target_count = :targets AND b.universe_version = d.universe_version
                       AND d.trade_date = :day AND d.origin = 'native' AND t.decision_date = :day
                       AND a.run_id = :run AND a.run_status = 'success'
                """),
                {"batch": batch_key, "day": expected_date, "run": run_id, "targets": run.target_count},
            ):
                return {**gate, "ok": False, "reason": "upstream_eod_batch_missing"}
            gate["batch_key"] = batch_key
        return gate
