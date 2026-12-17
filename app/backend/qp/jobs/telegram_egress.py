"""Minute-level Telegram proxy observations and incident transitions.

The job runner serializes invocations. Each observation, its alert transition and
any recovery outbox entry commit together. A failed probe is a successful sample.
"""

from __future__ import annotations

import datetime as dt
import os

from sqlalchemy import select
from sqlalchemy.orm import Session

from qp.jobs.builtin import enqueue
from qp.jobs.registry import JobContext, job
from qp.models.base import utcnow
from qp.models.ops import Alert, HealthCheck

JOB = "ops.telegram_egress"
CHECK = "telegram.egress"
WATCHDOG = "telegram.egress.watchdog"
KEY = "egress:telegram_api"
STALE_KEY = "telegram:probe_stale"
FIVE_MINUTES = dt.timedelta(minutes=5)


def enabled() -> bool:
    return os.getenv("QP_TELEGRAM_EGRESS_ENABLED") == "1"


def _latest(s: Session, check: str) -> HealthCheck | None:
    return s.scalar(select(HealthCheck).where(HealthCheck.check == check).order_by(HealthCheck.id.desc()).limit(1))


def _open(s: Session, key: str) -> Alert | None:
    return s.scalar(select(Alert).where(Alert.key == key, Alert.state == "firing").with_for_update())


def _minute(at: dt.datetime) -> dt.datetime:
    return at.replace(second=0, microsecond=0)


def _record(s: Session, run_id: int, now: dt.datetime, sample: dict) -> dict:
    if type(sample.get("ok")) is not bool:
        raise ValueError("Telegram probe did not report a boolean result")
    previous = _latest(s, CHECK)
    prior = {}
    if previous:
        elapsed = _minute(now) - _minute(previous.at)
        if elapsed <= dt.timedelta(0):
            return {"ok": True, "skipped": "duplicate_minute"}
        # Missing observations don't prove either sustained failure or recovery.
        if elapsed == dt.timedelta(minutes=1):
            prior = previous.detail
    ok = sample["ok"]
    failures = 0 if ok else prior.get("failures", 0) + 1
    successes = prior.get("successes", 0) + 1 if ok else 0
    since = dt.datetime.fromisoformat(prior["failing_since"]) if failures > 1 else now
    alert = _open(s, KEY)
    event = None
    if failures >= 2 and alert is None:
        event = "warning"
        alert = Alert(
            key=KEY,
            severity=event,
            state="firing",
            created_at=now,
            summary="Telegram API 代理入口连续两轮探测失败",
            detail={"started_at": since.isoformat()},
        )
        s.add(alert)
        s.flush()
    if alert is not None and not ok:
        alert.last_seen_at = now
        if alert.severity != "critical" and now - since >= FIVE_MINUTES:
            event = alert.severity = "critical"
            alert.summary = "Telegram API 代理入口持续不可用，已达 5 分钟"
    if alert is not None and successes >= 2:
        event = "recovered"
        alert.state, alert.resolved_at = "resolved", now
        started_at = alert.detail.get("started_at") or alert.created_at.isoformat()
        start = dt.datetime.fromisoformat(started_at).astimezone(dt.timezone(dt.timedelta(hours=8)))
        enqueue(
            s,
            channel="telegram",
            recipient="ops",
            dedup_key=f"telegram.egress:recovered:{alert.id}",
            subject="[恢复] Telegram API 代理出口",
            body=(
                f"北京时间 {start:%m-%d %H:%M} 首次发现出口异常，最高级别 {alert.severity}。"
                "现已连续两轮探测成功。业务消息投递结果请查看运维页。"
            ),
            source_job_run_id=run_id,
        )
    detail = {
        **sample,
        "failures": failures,
        "successes": successes,
        "failing_since": since.isoformat() if failures else None,
        "event": event,
        "incident_id": alert.id if alert else None,
    }
    if event:
        detail["backup_delivery"] = "pending"
    else:
        detail.pop("backup_delivery", None)
    s.add(HealthCheck(check=CHECK, at=now, ok=ok, value=sample.get("ms"), detail=detail, job_run_id=run_id))
    if "healthy_routes" in sample:
        count = sample["healthy_routes"]
        s.add(
            HealthCheck(
                check="telegram.egress.routes",
                at=now,
                ok=count >= 2 and not sample.get("control_error") and sample.get("independent_ok") is not False,
                value=count,
                detail={
                    "selected": sample.get("selected"),
                    "control_error": sample.get("control_error"),
                    "independent_ok": sample.get("independent_ok"),
                },
                job_run_id=run_id,
            )
        )
    return {"ok": True, "reachable": ok, "degraded": sample.get("degraded"), "event": event}


@job(JOB, "Probe Telegram proxy routes and track incidents", schedule_hint="every minute")
def telegram_egress(ctx: JobContext) -> dict:
    if not enabled():
        return {"ok": True, "skipped": "disabled"}
    from qp.collect.telegram_egress import probe
    from qp.notify.egress_dispatch import dispatch_health

    now = utcnow()
    with Session(ctx.engine) as s:
        last = _latest(s, CHECK)
        if last and _minute(last.at) >= _minute(now):
            return {"ok": True, "skipped": "duplicate_minute"}
        previous = None
        if last:
            previous = {
                **last.detail,
                "sampled_at": last.at.astimezone(dt.UTC).isoformat(),
                "consecutive": _minute(now) - _minute(last.at) == dt.timedelta(minutes=1),
            }
    # Keep the runner's advisory lock, but close the read session during network I/O.
    sample = probe(previous)
    with Session(ctx.engine) as s, s.begin():
        result = _record(s, ctx.run_id, now, sample)
    if result.get("event"):
        dispatch_health(ctx.engine, ctx.run_id)
    return result


def check_heartbeat(s: Session, run_id: int, now: dt.datetime) -> None:
    """Run from ops.healthcheck even when the independent probe is stopped."""
    if not enabled():
        return
    last = _latest(s, CHECK)
    previous = _latest(s, WATCHDOG)
    if previous and previous.at >= now:
        return
    if last is not None:
        reference = last.at
    elif previous is not None:
        reference = dt.datetime.fromisoformat(previous.detail["reference"])
    else:
        # Give a newly enabled probe time to provide its first sample.
        reference = now
    stale = now - reference >= FIVE_MINUTES or reference > now
    alert = _open(s, STALE_KEY)
    event = None
    if stale:
        if alert is None:
            event = "critical"
            alert = Alert(
                key=STALE_KEY,
                severity=event,
                state="firing",
                created_at=now,
                summary="Telegram 独立探针缺少最近 5 分钟的有效采样",
            )
            s.add(alert)
            s.flush()
        alert.last_seen_at = now
    elif alert is not None and last is not None:
        # A fresh failure also proves the timer is alive. The outage stays open.
        event = "recovered"
        alert.state, alert.resolved_at = "resolved", now
    detail = {"reference": reference.isoformat(), "event": event, "incident_id": alert.id if alert else None}
    if event:
        detail["backup_delivery"] = "pending"
    s.add(HealthCheck(check=WATCHDOG, at=now, ok=not stale, detail=detail, job_run_id=run_id))
