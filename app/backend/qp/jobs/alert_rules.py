"""P1 operational alert rules.

These rules only enqueue through the existing ``notify.outbox`` path; delivery
still obeys ``QP_NOTIFY_MODE``, the kill switch and the disabled file.  They do
not write business tables, run jobs or send directly.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from qp.config import get_settings
from qp.jobs.telegram_egress import JOB as TELEGRAM_JOB
from qp.jobs.telegram_egress import check_heartbeat
from qp.models.base import utcnow
from qp.models.notify import Outbox
from qp.models.ops import JobRun
from qp.signals.pipeline_alerts import evaluate as evaluate_pipeline_alerts

SHADOW_JOB = "signals.shadow_outcomes"
RESEARCH_JOBS = frozenset({"research.freeze_daily", "research.dual_engine"})
_FAILURE_BODY_RE = re.compile(r"failed twice consecutively:\s*(\d+)/\S+\s+then\s+(\d+)/")


def shadow_failure(run: JobRun) -> bool:
    """Pre-upgrade jobs could report success even when individual samples failed."""
    from qp.signals.shadow import collection_ok

    return (
        run.job_name == SHADOW_JOB
        and run.status == "succeeded"
        and isinstance(run.result, dict)
        and not collection_ok(run.result)
    )


def _is_skipped_run(run: JobRun) -> bool:
    result = run.result if isinstance(run.result, dict) else None
    return bool(result and result.get("skipped"))


def _job_runs(session: Session, job_name: str, limit: int) -> list[JobRun]:
    stmt = select(JobRun).where(JobRun.job_name == job_name, JobRun.status.not_in(("skipped_locked", "skipped_dup")))
    if job_name == SHADOW_JOB or job_name in RESEARCH_JOBS:
        # A manual replay cannot confirm recovery of the scheduled collector or research job.
        stmt = stmt.where(JobRun.trigger == "timer")
    if job_name in RESEARCH_JOBS:
        # Holiday/closed-market skips (ok=true, skipped=...) are not business
        # successes or failures and must not close a pending incident.
        rows = list(session.scalars(stmt.order_by(JobRun.id.desc()).limit(max(limit, 200))))
        return [run for run in rows if not _is_skipped_run(run)][:limit]
    return list(session.scalars(stmt.order_by(JobRun.id.desc()).limit(limit)))


def _failure_notified_for_run(session: Session, name: str, mode: str, failed_run_id: int) -> bool:
    key = f"job_consecutive:{name}"
    prefix = f"ops.rule:{key}:"
    rows = session.scalars(
        select(Outbox)
        .where(
            Outbox.dedup_key.startswith(prefix, autoescape=True),
            Outbox.mode == mode,
        )
        .order_by(Outbox.id)
    ).all()
    for row in rows:
        match = _FAILURE_BODY_RE.search(str(row.body or ""))
        if match and int(match.group(2)) == failed_run_id:
            return True
        stamp = row.dedup_key[len(prefix) :] if row.dedup_key.startswith(prefix) else ""
        parts = stamp.split("-")
        if (
            len(parts) >= 3
            and parts[0] == "runs"
            and parts[1].isdigit()
            and parts[2].isdigit()
            and int(parts[2]) == failed_run_id
        ):
            return True
    return False


BUCKET_FORMATS = {"hour": "%Y%m%dT%H", "day": "%Y%m%d", "week": "%G-W%V"}


def _notify_mode() -> str:
    return "live" if get_settings().notify_mode.strip().lower() == "live" else "shadow"


def _shadow_pair_queued(session: Session, key: str, mode: str, headline: str) -> bool:
    # Hourly keys from before the upgrade only identify the timer pair in the body.
    existing = select(Outbox.id).where(
        Outbox.dedup_key.startswith(f"ops.rule:{key}:", autoescape=True),
        Outbox.mode == mode,
        Outbox.body.startswith(f"{headline} ", autoescape=True),
    )
    return session.scalar(existing.limit(1)) is not None


def _research_failure_queued(session: Session, key: str, mode: str, body: str) -> bool:
    existing = select(Outbox.id).where(
        Outbox.dedup_key.startswith(f"ops.rule:{key}:", autoescape=True),
        Outbox.mode == mode,
        Outbox.body.startswith(body, autoescape=True),
    )
    return session.scalar(existing.limit(1)) is not None


def _enqueue(
    session: Session,
    *,
    key: str,
    subject: str,
    body: str,
    run_id: int,
    now: dt.datetime,
    bucket: str = "hour",
    stamp: str | None = None,
    mode: str | None = None,
    subject_prefix: str = "[warning] ",
) -> bool:
    from qp.jobs.builtin import enqueue

    if stamp is None:
        stamp = "once" if bucket == "once" else now.strftime(BUCKET_FORMATS.get(bucket, BUCKET_FORMATS["hour"]))
    return enqueue(
        session,
        channel="telegram",
        recipient="ops",
        dedup_key=f"ops.rule:{key}:{stamp}",
        subject=f"{subject_prefix}{subject}",
        body=body,
        source_job_run_id=run_id,
        mode=mode,
    )


def _evaluate_research_job(
    session: Session,
    name: str,
    runs: list[JobRun],
    *,
    run_id: int,
    now: dt.datetime,
    enqueued: list[str],
) -> None:
    """Deduplicate freeze/dual failures by timer run pair and notification mode.

    A systemd service recovery or a manual rerun cannot announce business recovery;
    only a successful scheduled business run sends one recovery notice.
    """
    key = f"job_consecutive:{name}"
    mode = _notify_mode()
    if len(runs) == 2 and all(run.status in {"failed", "blocked"} for run in runs):
        older, newer = runs[1], runs[0]
        body = f"{name} failed twice consecutively: {older.id}/{older.status} then {newer.id}/{newer.status}"
        if _research_failure_queued(session, key, mode, body):
            return
        stamp = f"runs-{older.id}-{newer.id}-{mode}"
        if _enqueue(session, key=key, subject=key, body=body, run_id=run_id, now=now, stamp=stamp, mode=mode):
            enqueued.append(key)
        return
    if (
        len(runs) == 2
        and runs[0].status == "succeeded"
        and runs[1].status in {"failed", "blocked"}
        and isinstance(runs[0].result, dict)
        and runs[0].result.get("ok") is True
    ):
        if not _failure_notified_for_run(session, name, mode, runs[1].id):
            return
        recovery_key = f"job_recovered:{name}"
        stamp = f"runs-{runs[1].id}-{runs[0].id}-{mode}"
        body = (
            f"{name} recovered by scheduled run: {runs[0].id}/{runs[0].status} succeeded after "
            f"{runs[1].id}/{runs[1].status}"
        )
        if _enqueue(
            session,
            key=recovery_key,
            subject=recovery_key,
            body=body,
            run_id=run_id,
            now=now,
            stamp=stamp,
            mode=mode,
            subject_prefix="[info] ",
        ):
            enqueued.append(recovery_key)


def evaluate_alerts(session: Session, run_id: int, *, now: dt.datetime | None = None) -> dict[str, Any]:
    """Deduplicate shadow collector failures by timer pair and other rules by their configured buckets."""
    from qp.jobs.registry import JOBS

    current = now or utcnow()
    enqueued: list[str] = []
    check_heartbeat(session, run_id, current)

    for name in sorted(JOBS):
        if name in {"ops.healthcheck", "ops.backup", TELEGRAM_JOB}:
            continue
        runs = _job_runs(session, name, 2)
        if name in RESEARCH_JOBS:
            _evaluate_research_job(session, name, runs, run_id=run_id, now=current, enqueued=enqueued)
            continue
        if len(runs) == 2 and all(run.status in {"failed", "blocked"} or shadow_failure(run) for run in runs):
            key = f"job_consecutive:{name}"
            body = (
                f"{name} failed twice consecutively: {runs[1].id}/{runs[1].status} then {runs[0].id}/{runs[0].status}"
            )
            stamp = None
            if name == SHADOW_JOB:
                mode = "live" if get_settings().notify_mode.strip().lower() == "live" else "shadow"
                if _shadow_pair_queued(session, key, mode, body):
                    continue
                stamp = f"runs-{runs[1].id}-{runs[0].id}-{mode}"
                latest = runs[0].result if isinstance(runs[0].result, dict) else {}
                coverage = latest.get("coverage")
                if not isinstance(coverage, dict):
                    coverage = {}
                body += (
                    f" failed={latest.get('failed')} missing={coverage.get('missing')}"
                    f" oldest_missing_date={coverage.get('oldest_missing_date')} calendar={coverage.get('calendar')}"
                )
            if _enqueue(session, key=key, subject=key, body=body, run_id=run_id, now=current, stamp=stamp):
                enqueued.append(key)

    backup_runs = _job_runs(session, "ops.backup", 1)
    if backup_runs and backup_runs[0].status in {"failed", "blocked"}:
        key = "backup_failure"
        run = backup_runs[0]
        body = f"ops.backup latest run {run.id} status={run.status} finished={run.finished_at}"
        if _enqueue(session, key=key, subject=key, body=body, run_id=run_id, now=current):
            enqueued.append(key)

    source_runs = _job_runs(session, "market.sources", 1)
    if source_runs:
        result = source_runs[0].result if isinstance(source_runs[0].result, dict) else {}
        failed = [str(item) for item in (result.get("failed") or [])]
        # Eastmoney is the documented fallback (KL-001); do not page for it alone.
        bad = sorted({item for item in failed if "eastmoney" not in item.lower()})
        if bad:
            key = "market_source_failure"
            body = "market.sources failed: " + ", ".join(bad)
            if _enqueue(session, key=key, subject=key, body=body, run_id=run_id, now=current):
                enqueued.append(key)

    for alert in evaluate_pipeline_alerts(session, now=current):
        if _enqueue(
            session,
            key=alert.key,
            subject=alert.subject,
            body=alert.body,
            run_id=run_id,
            now=current,
            bucket=alert.bucket,
        ):
            enqueued.append(alert.key)

    return {"ok": True, "enqueued": enqueued, "checked_at": current.isoformat()}
