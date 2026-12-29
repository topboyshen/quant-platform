"""Built-in M1 jobs: ops.healthcheck, ops.backup, notify.send (shadow or live)."""

from __future__ import annotations

import datetime as dt
import hashlib
import os
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from qp.config import get_settings
from qp.disk import ROOT_DISK_ALERT_PERCENT, root_disk
from qp.jobs.registry import JobContext, job
from qp.models.base import utcnow
from qp.models.notify import DeliveryAttempt, Outbox
from qp.models.ops import Alert, HealthCheck
from qp.notify.egress_dispatch import dispatch_failure, dispatch_health
from qp.notify.render import render_outbox
from qp.notify.telegram import NotifyConfigError, TelegramError, TelegramSender


def _mem_available_mb() -> float | None:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 1024
    except OSError:
        return None
    return None


def enqueue(
    s: Session,
    *,
    channel: str,
    recipient: str,
    dedup_key: str,
    body: str,
    subject: str | None = None,
    source_job_run_id: int | None = None,
    mode: str | None = None,
) -> bool:
    """Insert into notify.outbox unless dedup_key exists.

    ``mode`` defaults to ``QP_NOTIFY_MODE`` (shadow).  A module that has completed its
    own live cutover passes ``mode="live"``; shadow rows are never sent retroactively.
    """
    effective = (mode if mode is not None else get_settings().notify_mode).strip().lower()
    if effective not in {"shadow", "live"}:
        effective = "shadow"
    exists = s.execute(select(Outbox.id).where(Outbox.dedup_key == dedup_key)).first()
    if exists:
        return False
    s.add(
        Outbox(
            channel=channel,
            recipient=recipient,
            dedup_key=dedup_key,
            body=body,
            subject=subject,
            mode=effective,
            status="pending",
            source_job_run_id=source_job_run_id,
        )
    )
    return True


# A deploy restarts qp-api in place; a single 5s probe can land exactly in that
# window. Retry briefly so a planned restart is not recorded as a health failure.
API_PROBE_ATTEMPTS = int(os.getenv("QP_HEALTHCHECK_API_ATTEMPTS", "3"))
API_PROBE_DELAY_SEC = float(os.getenv("QP_HEALTHCHECK_API_DELAY_SEC", "1.5"))
BACKUP_MAX_AGE_HOURS = min(24.0, float(os.getenv("QP_BACKUP_MAX_AGE_HOURS", "24")))
BACKUP_TIMEOUT = 1800


def _verify_dump(path: Path) -> None:
    # Decode the data blocks too: --list only reads the table of contents.
    subprocess.run(
        ["pg_restore", "--format=custom", "--file", os.devnull, str(path)],
        check=True,
        capture_output=True,
        timeout=BACKUP_TIMEOUT,
    )


def _backup_age_hours(directory: str) -> float | None:
    """Age of the newest readable archive, including legacy and pre-release dumps."""
    d = Path(directory)
    if not d.is_dir():
        return None
    candidates = []
    for path in d.glob("qp-*.dump"):
        try:
            if path.is_file() and not path.is_symlink():
                candidates.append((path.stat().st_mtime, path))
        except FileNotFoundError:  # rotated during scan
            continue
    for mtime, path in sorted(candidates, reverse=True):
        try:
            _verify_dump(path)
        except (OSError, subprocess.SubprocessError):
            continue
        return (time.time() - mtime) / 3600
    return None


def _probe_api(url: str) -> tuple[bool, dict]:
    attempts = max(1, API_PROBE_ATTEMPTS)
    last: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                return response.status == 200, {"status": response.status, "attempts": attempt}
        except Exception as exc:
            last = exc
            if attempt < attempts:
                time.sleep(API_PROBE_DELAY_SEC)
    return False, {"error": type(last).__name__, "attempts": attempts}


@job(
    "ops.healthcheck",
    "DB, disk, memory and API health; failures go to notify outbox (shadow)",
    schedule_hint="every 5 min (qp-healthcheck.timer)",
)
def healthcheck(ctx: JobContext) -> dict:
    st = get_settings()
    checks: list[tuple[str, bool, float | None, dict]] = []
    try:
        with ctx.engine.connect() as c:
            c.execute(text("SELECT 1"))
        checks.append(("db", True, None, {}))
    except Exception as e:
        checks.append(("db", False, None, {"error": type(e).__name__}))
    disk = root_disk()
    # Preserve the historical free-space metric. Only Use% determines health.
    checks.append(
        (
            "disk_root_free_gb",
            disk["used_percent"] < ROOT_DISK_ALERT_PERCENT,
            disk["free_gb"],
            {"used_percent": disk["used_percent"], "alert_percent": ROOT_DISK_ALERT_PERCENT},
        )
    )
    mem = _mem_available_mb()
    checks.append(("mem_available_mb", mem is None or mem >= 600, round(mem, 1) if mem else None, {}))
    api_ok, api_detail = _probe_api(st.api_health_url)
    checks.append(("api", api_ok, None, api_detail))
    backup_age = _backup_age_hours(st.backup_dir)
    checks.append(
        (
            "backup_age_hours",
            backup_age is not None and backup_age <= BACKUP_MAX_AGE_HOURS,
            round(backup_age, 1) if backup_age is not None else None,
            {"max": BACKUP_MAX_AGE_HOURS},
        )
    )
    ok = all(c[1] for c in checks)
    with Session(ctx.engine) as s:
        for name, cok, val, det in checks:
            s.add(HealthCheck(check=name, ok=cok, value=val, detail=det, job_run_id=ctx.run_id))
        if not ok:
            failed = ",".join(c[0] for c in checks if not c[1])
            hour = utcnow().strftime("%Y%m%dT%H")
            enqueue(
                s,
                channel="telegram",
                recipient="ops",
                dedup_key=f"ops.healthcheck:{failed}:{hour}",
                subject="qp healthcheck failed",
                body=f"qp healthcheck failed: {failed}",
                source_job_run_id=ctx.run_id,
            )
        try:
            from qp.jobs.alert_rules import evaluate_alerts

            alerts = evaluate_alerts(s, ctx.run_id)
        except Exception as exc:  # a rule bug must be visible, not break the health probe
            alerts = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        s.commit()
    dispatch_health(ctx.engine, ctx.run_id)
    return {"ok": ok, "checks": {c[0]: {"ok": c[1], "value": c[2]} for c in checks}, "alerts": alerts}


@job(
    "ops.backup",
    "pg_dump of database qp (custom format), keep N days",
    schedule_hint="daily 03:50 CST (qp-backup.timer)",
    dedup=lambda: "day:" + dt.datetime.now().strftime("%Y-%m-%d"),
)
def backup(ctx: JobContext) -> dict:
    st = get_settings()
    d = Path(st.backup_dir)
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    stamp = dt.datetime.now().strftime("%Y%m%dT%H%M%S")
    out = d / f"qp-{stamp}.dump"
    url = ctx.engine.url
    cmd = ["pg_dump", "-Fc", "--no-owner"]
    host = url.host or url.query.get("host")
    if host:
        cmd += ["-h", host if isinstance(host, str) else host[0]]
    if url.port:
        cmd += ["-p", str(url.port)]
    if url.username:
        cmd += ["-U", url.username]
    env = dict(os.environ)
    if url.password:
        env["PGPASSWORD"] = url.password
    with tempfile.NamedTemporaryFile(dir=d, prefix=".qp-", suffix=".partial", delete=False) as tmp:
        pending = Path(tmp.name)
    try:
        cmd += ["-f", str(pending), url.database or "qp"]
        p = subprocess.run(cmd, env=env, timeout=BACKUP_TIMEOUT, capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(f"pg_dump exit {p.returncode}: {p.stderr.strip()[-300:]}")
        _verify_dump(pending)
        with pending.open("rb") as fh:
            h = hashlib.file_digest(fh, "sha256").hexdigest()
            os.fsync(fh.fileno())
        pending.replace(out)
    finally:
        pending.unlink(missing_ok=True)
    cutoff = dt.datetime.now() - dt.timedelta(days=st.backup_keep_days)
    removed = []
    for f in sorted(d.glob("qp-*.dump")):
        if f != out and dt.datetime.fromtimestamp(f.stat().st_mtime) < cutoff:
            f.unlink()
            removed.append(f.name)
    return {
        "ok": True,
        "file": out.name,
        "bytes": out.stat().st_size,
        "sha256": h,
        "removed": removed,
        "keep_days": st.backup_keep_days,
    }


def _notify_disabled(st) -> bool:
    if st.notify_kill_switch:
        return True
    return Path(st.notify_disabled_file).exists()


def _finish_failed_delivery(s: Session, row: Outbox, attempt: DeliveryAttempt, error: str) -> None:
    now = utcnow()
    row.status, row.send_result, row.processed_at = "failed", f"failed:{error}"[:32], now
    key = f"notify:outbox:{row.id}"
    alert = s.scalar(select(Alert).where(Alert.key == key, Alert.state == "firing"))
    if alert is None:
        alert = Alert(key=key, severity="critical", state="firing")
        s.add(alert)
    # This incident remains visible via ops.alert while Telegram itself is down.
    alert.last_seen_at = now
    alert.summary = f"{row.dedup_key}: {error} (outbox {row.id}, attempt {attempt.detail.get('attempt', '?')})"
    alert.detail = {
        **attempt.detail,
        "error": error,
        "outbox_id": row.id,
        "dedup_key": row.dedup_key,
        "attempt_id": attempt.id,
    }
    if row.mode == "live" and row.channel == "telegram" and os.getenv("QP_TELEGRAM_EGRESS_ENABLED") == "1":
        alert.detail["backup_delivery"] = "pending"


@job(
    "notify.send",
    "Deliver notify.outbox: shadow rows are marked, live rows go to Telegram",
    schedule_hint="every 2 min (qp-notify.timer)",
)
def notify_send(ctx: JobContext) -> dict:
    """Row mode is authoritative: ``shadow`` is marked, ``live`` is sent.

    Live sends are fail-closed on missing credentials and stop immediately on the kill
    switch (``QP_NOTIFY_KILL_SWITCH=1`` or the disabled file).  A row is retried on
    confirmed pre-send failures and rate limits up to the configured attempt budget.
    """
    st = get_settings()
    counts = {"sent": 0, "shadowed": 0, "failed": 0, "retry": 0}
    if _notify_disabled(st):
        return {"ok": True, "skipped": "kill_switch", **counts}
    max_attempts = max(1, st.notify_max_attempts)

    # run_job holds the notify.send advisory lock across these per-row commits.
    # Snapshot ids so that one retryable row cannot consume its budget in a tick.
    with Session(ctx.engine, expire_on_commit=False) as s:
        ids = list(
            s.scalars(select(Outbox.id).where(Outbox.status.in_(("pending", "sending"))).order_by(Outbox.id).limit(50))
        )
        sender = None
        for row_id in ids:
            row = s.scalar(
                select(Outbox)
                .where(Outbox.id == row_id, Outbox.status.in_(("pending", "sending")))
                .with_for_update(skip_locked=True)
            )
            if row is None:
                continue
            if row.mode != "live":
                s.add(
                    DeliveryAttempt(
                        outbox_id=row.id,
                        mode="shadow",
                        ok=None,
                        detail={"note": "shadow mode: not sent", "configured_mode": st.notify_mode},
                    )
                )
                row.status, row.send_result, row.processed_at = "shadowed", "not_sent_shadow", utcnow()
                counts["shadowed"] += 1
                s.commit()
                continue

            latest = s.scalar(
                select(DeliveryAttempt)
                .where(DeliveryAttempt.outbox_id == row.id)
                .order_by(DeliveryAttempt.id.desc())
                .limit(1)
            )
            if row.status == "sending" and latest is None:
                # A damaged claim is still unsafe to replay.
                latest = DeliveryAttempt(outbox_id=row.id, mode="live", ok=None, detail={"attempt": None})
                s.add(latest)
                s.flush()
            if latest is not None:
                detail = latest.detail or {}
                # Old pending rows recorded only URLError, not the phase of the POST.
                legacy_unknown = "send_job_run_id" not in detail and (
                    detail.get("error") in {"network_error", "bad_response"}
                    or str(detail.get("error", "")).startswith(("http_5", "api_5"))
                )
                if row.status == "sending" or legacy_unknown or detail.get("error") == "delivery_unknown":
                    if row.status == "sending":
                        latest.detail = {
                            **detail,
                            "error": "delivery_unknown",
                            "detail": "worker_interrupted",
                            "retryable": False,
                        }
                    _finish_failed_delivery(s, row, latest, "delivery_unknown")
                    counts["failed"] += 1
                    s.commit()
                    dispatch_failure(ctx.engine, row.id)
                    continue

            if sender is None:
                try:
                    sender = TelegramSender.from_settings(st)
                except NotifyConfigError as exc:
                    return {"ok": False, "error": str(exc), **counts}
            message = render_outbox(row)
            prior = (
                s.scalar(select(func.count()).select_from(DeliveryAttempt).where(DeliveryAttempt.outbox_id == row.id))
                or 0
            )
            number = prior + 1
            attempt = DeliveryAttempt(
                outbox_id=row.id, mode="live", ok=None, detail={"attempt": number, "send_job_run_id": ctx.run_id}
            )
            s.add(attempt)
            row.status, row.send_result = "sending", None
            s.commit()

            try:
                result = sender.send(message)
            except TelegramError as exc:
                attempt.ok = None if exc.code == "delivery_unknown" else False
                attempt.detail = {
                    **attempt.detail,
                    "error": exc.code,
                    "status_code": exc.status_code,
                    "retryable": exc.retryable,
                    "retry_after": exc.retry_after,
                    "detail": exc.detail,
                }
                if exc.retryable and number < max_attempts:
                    row.status = "pending"
                    counts["retry"] += 1
                else:
                    _finish_failed_delivery(s, row, attempt, exc.code)
                    counts["failed"] += 1
            else:
                attempt.ok = True
                attempt.at = utcnow()
                attempt.detail = {**attempt.detail, "message_id": result.message_id, "latency_ms": result.latency_ms}
                row.status, row.send_result, row.processed_at = "sent", "sent", attempt.at
                if prior:
                    alert = s.scalar(
                        select(Alert).where(Alert.key == f"notify:outbox:{row.id}", Alert.state == "firing")
                    )
                    if alert is not None:
                        alert.state, alert.resolved_at = "resolved", attempt.at
                counts["sent"] += 1
            s.commit()
            if row.status == "failed":
                dispatch_failure(ctx.engine, row.id)
    return {"ok": counts["failed"] == 0, **counts}
