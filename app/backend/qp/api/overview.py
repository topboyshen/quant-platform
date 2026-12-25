"""Read-only business overview for the home page.

The overview is a business read model, not a dump of job tables.  It answers:
what is due today, what completed, what is still open, why, and where is the
evidence.  Modules are filtered by the caller's domain scopes so a service token
cannot use the overview to read a domain it could not read directly.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from qp.api.main import Principal, get_db, require_auth
from qp.jobs.alert_rules import SHADOW_JOB, shadow_failure
from qp.jobs.reviews import REVIEW_JOB
from qp.market.trading_calendar import day_status as trading_calendar_day_status
from qp.market.trading_calendar import list_open_days as trading_calendar_open_days
from qp.models.market import HealthResult, QlibStatus
from qp.models.notify import Outbox
from qp.models.ops import Alert, JobRun
from qp.models.reports import Report
from qp.models.signals import EodRun
from qp.release import release_info
from qp.research import etf_score
from qp.signals.acceptance import accepted_timer_run, delivery_summaries, delivery_summary
from qp.signals.chain_base import scheduled_run, scheduled_run_filter

router = APIRouter(prefix="/api/overview")

CST = dt.timezone(dt.timedelta(hours=8))
MODULE_SCOPES = {
    "market": "market:read",
    "signals": "signals:read",
    "research": "research:read",
    "reports": "reports:read",
    "ops": "ops:read",
}
DEADLINES = {"market": "07:05", "signals": "17:50", "research": "18:10", "reports": "17:40"}
DAILY_PREFIXES = ("watchdog:", "daily-combined:")
SAME_DAY_ACK_FIELD = "same_day_failure"
SAME_DAY_ACK_VALUE = "acknowledged"


def _allowed(principal: Principal, module: str) -> bool:
    return principal.kind == "user" or MODULE_SCOPES[module] in (principal.scopes or [])


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, (dt.date, dt.datetime)) else value


def _now() -> dt.datetime:
    return dt.datetime.now(CST)


def _open_days(session: Session, end: dt.date, limit: int = 10) -> list[dt.date]:
    return list(
        reversed(
            trading_calendar_open_days(
                session,
                origin="qp",
                end=end,
                limit=limit,
                descending=True,
            )
        )
    )


def _business_context(session: Session, now: dt.datetime) -> tuple[dt.date, str, str]:
    """Return business date, session and label.

    A missing calendar row is *not* a holiday.  Only an explicit ``is_open=False``
    row may suppress today's work; missing coverage stays visible as
    ``calendar_unknown`` so a collector gap cannot be mistaken for a normal
    non-trading day.
    """
    today = now.date()
    status = trading_calendar_day_status(session, today, origin="qp")
    days = _open_days(session, today, limit=1)
    business_date = today if status.state == "open" else (days[-1] if days else today)
    if status.state == "unknown":
        session_name = "calendar_unknown"
    elif status.state == "closed":
        session_name = "non_trading"
    elif now.time() < dt.time(9, 30):
        session_name = "pre_open"
    elif now.time() < dt.time(15, 0):
        session_name = "open"
    else:
        session_name = "closed"
    labels = {
        "pre_open": "盘前",
        "open": "交易中",
        "closed": "已收盘",
        "non_trading": "休市",
        "calendar_unknown": "日历未知",
    }
    return business_date, session_name, labels[session_name]


def _due(business_date: dt.date, deadline: str, now: dt.datetime) -> bool:
    if business_date < now.date():
        return True
    hour, minute = (int(part) for part in deadline.split(":"))
    return business_date == now.date() and now.time() >= dt.time(hour, minute)


def _latest_job(session: Session, name: str, day: dt.date | None = None) -> JobRun | None:
    stmt = select(JobRun).where(JobRun.job_name == name)
    if day is not None:
        stmt = stmt.where(JobRun.result["date"].astext == day.isoformat())
    return session.scalar(stmt.order_by(JobRun.started_at.desc(), JobRun.id.desc()).limit(1))


def _job_day(job: JobRun | None) -> dt.date | None:
    if job is None or job.started_at is None:
        return None
    return job.started_at.astimezone(CST).date()


def _result_failed(run: JobRun) -> bool:
    result = run.result if isinstance(run.result, dict) else {}
    if run.job_name == "research.compare" and result.get("overall") == "BLOCKED":
        return True
    return result.get("overall") == "FAIL" or result.get("verdict") == "FAIL" or shadow_failure(run)


def _acknowledged_run_ids(session: Session, run_ids: list[int]) -> set[int]:
    """Run ids explicitly acknowledged by an append-only job review.

    The review row is the only place that can acknowledge a failure; the
    original ``ops.job_run`` is never edited.  Only the documented field/value
    pair counts, so a free-form review cannot silently hide a failure.
    """
    if not run_ids:
        return set()
    results = session.scalars(
        select(JobRun.result).where(
            JobRun.job_name == REVIEW_JOB,
            JobRun.result["review_of_run_id"].astext.in_([str(run_id) for run_id in run_ids]),
        )
    )
    acknowledged: set[int] = set()
    for result in results:
        if not isinstance(result, dict):
            continue
        fields = result.get("fields")
        if isinstance(fields, dict) and fields.get(SAME_DAY_ACK_FIELD) == SAME_DAY_ACK_VALUE:
            try:
                acknowledged.add(int(result["review_of_run_id"]))
            except (KeyError, TypeError, ValueError):
                continue
    return acknowledged


def _same_day_failures(
    session: Session, day: dt.date, *, now: dt.datetime | None = None, principal: Principal | None = None
) -> list[dict[str, Any]]:
    """Failures earlier today that a later success for the same job superseded.

    The module status uses the latest run; this list keeps the earlier internal
    failure visible instead of letting a later PASS erase it.  A run can exit
    ``succeeded`` while its own verdict is FAIL (research.compare), so the job
    status alone is not enough.

    A failure can be explicitly acknowledged by an append-only
    ``ops.job_run_review`` row with ``fields.same_day_failure=acknowledged``.
    The original run and verdict stay unchanged; only this card stops repeating
    the acknowledged failure.
    """
    start = dt.datetime.combine(day, dt.time.min, tzinfo=CST)
    end = start + dt.timedelta(days=1)
    statement = select(JobRun).where(
        JobRun.started_at >= start,
        JobRun.started_at < end,
        JobRun.status.in_(("failed", "blocked", "succeeded")),
        JobRun.job_name != REVIEW_JOB,
    )
    # Operations can read the complete job history. All other service tokens
    # must be restricted before exposing even ids or timestamps.
    if principal is not None and not _allowed(principal, "ops"):
        domains = [domain for domain in MODULE_SCOPES if _allowed(principal, domain)]
        if not domains:
            return []
        statement = statement.where(or_(*(JobRun.job_name.startswith(domain + ".") for domain in domains)))
    rows = session.scalars(statement.order_by(JobRun.started_at.desc(), JobRun.id.desc()))
    # Scan the whole business day once, newest first. An unrelated burst of
    # jobs cannot evict an unacknowledged incident. Track timer recoveries
    # independently so manual runs cannot repair scheduled research evidence.
    recovered: dict[tuple[str, bool], JobRun] = {}
    out: list[dict[str, Any]] = []
    at = now or _now()
    for run in rows:
        internal_failure = _result_failed(run)
        name = run.job_name
        if run.status == "succeeded" and not internal_failure:
            if name != "research.compare" or _research_compare_gap(run, day, at, scheduled=False) is None:
                recovered[name, False] = run
            if run.trigger == "timer" and (name != "research.compare" or _research_compare_gap(run, day, at) is None):
                recovered[name, True] = run
            continue
        require_timer = name in (SHADOW_JOB, "research.compare") and run.trigger == "timer"
        recovered_by = recovered.get((name, require_timer))
        if recovered_by is None:
            continue
        out.append(
            {
                "job_name": run.job_name,
                "run_id": run.id,
                "status": run.status,
                "result_failed": internal_failure,
                "started_at": _iso(run.started_at),
                "recovered_by_run_id": recovered_by.id,
            }
        )
    acknowledged = _acknowledged_run_ids(session, [item["run_id"] for item in out])
    return [item for item in out if item["run_id"] not in acknowledged]


def _outbox_summary(session: Session, outbox: Outbox | None) -> dict[str, Any] | None:
    if outbox is None:
        return None
    delivery = delivery_summary(session, outbox)
    return {
        **delivery,
        "id": outbox.id,
        "dedup_key": outbox.dedup_key,
        "mode": outbox.mode,
        "status": outbox.status,
        "send_result": outbox.send_result,
        "receipt_status": outbox.receipt_status or "unknown",
        "failed_attempts": delivery["failed"],
        "successful_attempts": delivery["successful"],
        "processed_at": _iso(outbox.processed_at),
    }


def _daily_outbox(session: Session, day: dt.date, prefix: str) -> Outbox | None:
    if prefix == "etf":
        keys = [f"etf-shadow:{day.isoformat()}"]
    else:
        keys = [f"watchdog:{day.isoformat()}:daily", f"daily-combined:{day.isoformat()}"]
    rows = list(session.scalars(select(Outbox).where(Outbox.dedup_key.in_(keys)).order_by(Outbox.id.desc())))
    return next((row for row in rows if row.mode == "live" and row.status == "sent"), rows[0] if rows else None)


def _module(available: bool, status: str, **kwargs: Any) -> dict[str, Any]:
    if not available:
        return {"available": False, "required_scope": kwargs.pop("required_scope", None)}
    labels = {
        "ok": "正常",
        "warning": "需关注",
        "failed": "失败",
        "pending": "待运行",
        "unknown": "未知",
    }
    return {
        "available": True,
        "status": status,
        "status_label": labels.get(status, status),
        **kwargs,
    }


def _market_module(session: Session, day: dt.date, now: dt.datetime, due: bool) -> dict[str, Any]:
    job = _latest_job(session, "market.health")
    result = (job.result or {}) if job is not None else {}
    checks = result.get("checks") or {}
    run_day = _job_day(job)
    health_at = job.started_at if job is not None else None
    if not checks:
        legacy_at = session.scalar(select(func.max(HealthResult.run_at)))
        if legacy_at is not None:
            rows = session.execute(
                select(HealthResult.check, HealthResult.status).where(HealthResult.run_at == legacy_at)
            ).all()
            checks = {check: status for check, status in rows}
            health_at = legacy_at
            run_day = legacy_at.astimezone(CST).date()
    qlib = _latest_job(session, "market.qlib_check")
    qlib_result = (qlib.result or {}) if qlib is not None else {}
    latest_catalog = session.scalar(
        select(QlibStatus)
        .where(QlibStatus.kind == "catalog")
        .order_by(QlibStatus.at.desc(), QlibStatus.id.desc())
        .limit(1)
    )
    gaps = [name for name, status in checks.items() if status != "ok"]
    if qlib is not None and not qlib_result.get("ok", True):
        gaps.append("qlib_check")
    stale = bool(due and run_day is not None and run_day < day)
    if stale:
        gaps.append("health_run_stale")
    if not due:
        status = "pending"
    elif not checks:
        status = "warning"
    elif gaps:
        status = "warning"
    else:
        status = "ok"
    return _module(
        True,
        status,
        deadline=DEADLINES["market"],
        actual_at=_iso(health_at),
        summary=(
            f"市场检查 {sum(1 for value in checks.values() if value == 'ok')}/{len(checks)} 正常"
            if checks
            else "没有市场检查记录"
        ),
        metrics={
            "checks": checks,
            "qlib_latest_eod": qlib_result.get("latest_eod"),
            "qlib_source": qlib_result.get("latest_eod_source"),
            "qlib_checked_at": _iso(qlib.started_at) if qlib is not None else None,
            "qlib_catalog": latest_catalog.data if latest_catalog is not None else None,
        },
        gaps=gaps,
        evidence={"api": "/api/market/health", "job_run_id": job.id if job is not None else None},
    )


def _acceptance_result(run: JobRun, day: dt.date, eod: EodRun | None = None) -> dict:
    result = dict(run.result) if isinstance(run.result, dict) else {}
    scheduled = run.trigger == "timer" and _job_day(run) == day
    if scheduled and (run.status in ("failed", "blocked") or result.get("verdict") == "FAIL"):
        return {"verdict": "FAIL", "run_quality": "failed", "natural_pass": False}
    if accepted_timer_run(eod, run) and run.finished_at and run.finished_at.astimezone(CST).date() == day:
        result["natural_pass"] = result.get("run_quality") == "natural"
        return result

    # Retain a manual review for the history strip, but never turn it into a
    # natural pass. A stale timer PASS for a different attempt is not today's verdict.
    result["natural_pass"] = False
    result["formal_evaluation"] = False
    if scheduled and result.get("verdict") != "WARN":
        result["verdict"] = None
        if result.get("run_quality") != "manual_recovered":
            result["run_quality"] = "unverified"
    elif result.get("run_quality") == "natural":
        result["run_quality"] = "reassessed"
    return result


def _signals_module(session: Session, day: dt.date, due: bool) -> dict[str, Any]:
    run = scheduled_run(session, day)
    acceptance, acceptance_result = _quality_sample(session, day, run)
    window, window_status = _window_sample(session, day)
    gaps: list[str] = []
    if not due:
        status = "pending"
    elif run is None:
        status = "warning"
        gaps.append("eod_missing")
    elif run.status not in ("success", "partial") or run.finished_at is None:
        status = "failed"
        gaps.append(f"eod_{run.status}")
    else:
        status = "ok"
    acceptance_verdict = acceptance_result.get("verdict")
    run_quality = acceptance_result.get("run_quality")
    if due:
        if acceptance is None:
            gaps.append("acceptance_missing")
            status = "warning" if status == "ok" else status
        elif acceptance_verdict == "FAIL":
            gaps.append("acceptance_fail")
            status = "failed"
        elif acceptance_verdict == "WARN":
            gaps.append("acceptance_warn")
            status = "warning" if status == "ok" else status
        elif run_quality == "manual_recovered":
            gaps.append("notification_manual_recovery")
            status = "warning" if status == "ok" else status
        elif acceptance_verdict != "PASS" or not acceptance_result.get("formal_evaluation"):
            gaps.append("acceptance_unverified")
            status = "warning" if status == "ok" else status
        # The window table covers the first five native sessions; a completed
        # window legitimately has no row for today.  Presence is about today's
        # job run, not about today appearing in the historical rows.
        if window is None:
            gaps.append("chain_window_missing")
            status = "warning" if status == "ok" else status
        elif window_status == "FAIL":
            gaps.append("chain_window_fail")
            status = "failed"
        elif window_status != "PASS":
            gaps.append("chain_window_unverified")
            status = "warning" if status == "ok" else status
    summary = "今日 EOD 尚未到点" if not due else "无 EOD 运行"
    if run is not None:
        summary = (
            f"{run.decision_date} {run.status}/{run.decision_outcome or '—'}；"
            f"{run.evaluated_count}/{run.target_count} 评估，信号 {run.signal_count}"
        )
    return _module(
        True,
        status,
        deadline=DEADLINES["signals"],
        actual_at=_iso(
            acceptance.finished_at if acceptance is not None else run.finished_at if run is not None else None
        ),
        summary=summary,
        metrics={
            "run_id": run.run_id if run is not None else None,
            "run_status": run.status if run is not None else None,
            "decision_outcome": run.decision_outcome if run is not None else None,
            "targets": run.target_count if run is not None else None,
            "evaluated": run.evaluated_count if run is not None else None,
            "signals": run.signal_count if run is not None else None,
            "allowed": run.allowed_signal_count if run is not None else None,
            "blocked": run.blocked_signal_count if run is not None else None,
            "acceptance_verdict": acceptance_verdict,
            "run_quality": run_quality,
            "natural_pass": acceptance_result.get("natural_pass"),
            "chain_window": window_status,
        },
        gaps=gaps,
        evidence={
            "api": "/api/signals/runs",
            "acceptance_job_run_id": acceptance.id if acceptance is not None else None,
            "chain_window_job_run_id": window.id if window is not None else None,
        },
    )


def _research_timer(session: Session, day: dt.date) -> JobRun | None:
    """Use the first daily timer, matching the report index's first_scheduled entry."""
    start = dt.datetime.combine(day, dt.time.min, tzinfo=CST)
    timers = select(JobRun).where(JobRun.job_name == "research.compare", JobRun.trigger == "timer")
    first = session.scalar(
        timers.where(JobRun.started_at >= start, JobRun.started_at < start + dt.timedelta(days=1))
        .order_by(JobRun.started_at, JobRun.id)
        .limit(1)
    )
    if first is not None:
        return first
    # Keep yesterday's evidence distinguishable from never having run.
    return session.scalar(
        timers.where(JobRun.started_at < start).order_by(JobRun.started_at.desc(), JobRun.id.desc()).limit(1)
    )


def _research_compare_gap(run: JobRun | None, day: dt.date, now: dt.datetime, *, scheduled: bool = True) -> str | None:
    """A completed job and a passing comparison are separate requirements."""
    if run is None:
        return "research_compare_missing"
    if _job_day(run) != day:
        return "research_compare_stale"
    if scheduled and (run.trigger != "timer" or not _due(day, DEADLINES["research"], run.started_at.astimezone(CST))):
        return "research_compare_unscheduled"
    if run.started_at > now:
        return "research_compare_incomplete"
    if run.status == "failed":
        return "research_compare_failed"
    if run.status == "blocked":
        return "research_compare_blocked"
    if (
        run.status != "succeeded"
        or run.finished_at is None
        or not run.started_at <= run.finished_at <= now
        or run.finished_at.astimezone(CST).date() != day
    ):
        return "research_compare_incomplete"
    if run.error is not None:
        return "research_compare_failed"
    result = run.result if isinstance(run.result, dict) else {}
    verdict = result.get("overall")
    if verdict == "PASS":
        # Older receipts only stored the combined verdict. If a breakdown
        # is supplied, conflicting or partial evidence cannot certify a pass.
        fields = ("business_overall", "notification_overall")
        if any(field in result for field in fields) and not all(result.get(field) == "PASS" for field in fields):
            return "research_compare_unverified"
        return None
    if verdict == "FAIL":
        return "research_compare_fail"
    if verdict == "BLOCKED":
        return "research_compare_blocked"
    if verdict == "WARN":
        return "research_compare_warn"
    return "research_compare_unverified"


def _research_module(session: Session, now: dt.datetime) -> dict[str, Any]:
    # research.compare runs every calendar day. Scores follow the trading calendar.
    day = now.date()
    due = dt.datetime.combine(day, dt.time.fromisoformat(DEADLINES["research"]), tzinfo=CST)
    feeds: dict[str, Any] = {}
    gaps: list[str] = []
    for horizon in (20, 5):
        data = etf_score.latest(session, horizon=horizon, now=now)
        run = data.get("run")
        scores = data.get("scores") or []
        if run is None:
            gaps.append(f"score_{horizon}d_missing")
            feeds[f"{horizon}d"] = None
            continue
        if run.get("stale"):
            gaps.append(f"score_{horizon}d_stale")
        elif run["data_cutoff"] != run["expected_cutoff"]:
            gaps.append(f"score_{horizon}d_cutoff")
        try:
            etf_score.validate_scores(scores)
        except etf_score.ScorePayloadError:
            gaps.append(f"score_{horizon}d_incomplete")
        feeds[f"{horizon}d"] = {
            "run_id": run.get("id"),
            "model_version": run.get("model_version"),
            "data_cutoff": run.get("data_cutoff"),
            "eligible": sum(1 for row in scores if row.get("eligible")),
            "scores": len(scores),
            "stale": bool(run.get("stale")),
        }
    compare = _research_timer(session, day)
    # qp-research-compare.timer uses AccuracySec=30s. A later start due to
    # queuing remains eligible, but a missed trigger must become visible.
    waiting = _job_day(compare) != day and now < due + dt.timedelta(seconds=30)
    gap = _research_compare_gap(compare, day, now)
    if now < due or waiting:
        status = "pending"
        gaps = []
        summary = "研究比对尚未到点" if now < due else "等待研究比对定时任务启动"
    else:
        if gap:
            gaps.append(gap)
        status = "warning" if gaps else "ok"
        if gap in ("research_compare_failed", "research_compare_fail"):
            status = "failed"
        summary = "评分或研究比对仍有缺口" if gaps else "5d/20d 评分快照已导入，研究比对通过，仅供观察"
    compare_result = (
        compare.result
        if compare is not None
        and isinstance(compare.result, dict)
        and status != "pending"
        and gap not in ("research_compare_stale", "research_compare_unscheduled", "research_compare_incomplete")
        else {}
    )
    return _module(
        True,
        status,
        deadline=DEADLINES["research"],
        actual_at=_iso(compare.finished_at if compare is not None else None),
        summary=summary,
        metrics={
            "feeds": feeds,
            "compare": compare_result.get("overall"),
            "compare_status": compare.status if compare is not None else None,
            "compare_trigger": compare.trigger if compare is not None else None,
            "business_overall": compare_result.get("business_overall"),
            "notification_overall": compare_result.get("notification_overall"),
            "compare_at": _iso(compare.started_at) if compare is not None else None,
            "read_only": True,
            "promotion": "not_promoted",
        },
        gaps=gaps,
        evidence={
            "api": "/api/research/etf-score",
            "compare_job_run_id": compare.id if compare is not None else None,
        },
    )


def _reports_module(session: Session, day: dt.date, due: bool) -> dict[str, Any]:
    daily = _outbox_summary(session, _daily_outbox(session, day, "daily"))
    etf = _outbox_summary(session, _daily_outbox(session, day, "etf"))
    gaps: list[str] = []
    if not due:
        status = "pending"
    elif daily is None:
        status = "warning"
        gaps.append("daily_notification_missing")
    elif daily["status"] == "failed":
        status = "failed"
        gaps.append("daily_notification_failed")
    elif daily["status"] in ("pending", "sending"):
        status = "warning"
        gaps.append("daily_notification_pending")
    elif daily["mode"] != "live":
        status = "warning"
        gaps.append("daily_notification_shadow")
    elif daily["recovery"] == "manual":
        status = "warning"
        gaps.append("daily_notification_manual_recovery")
    else:
        status = "ok"
    if due and etf is not None and etf["status"] == "failed":
        status = "warning" if status == "ok" else status
        gaps.append("etf_notification_failed")
    latest_report = session.scalar(select(func.max(Report.business_date)))
    report_count = session.scalar(select(func.count()).select_from(Report)) or 0
    return _module(
        True,
        status,
        deadline=DEADLINES["reports"],
        actual_at=daily.get("processed_at") if daily else None,
        summary=(
            "日报已发送" if daily and daily["status"] == "sent" else "日报尚未完成" if due else "今日日报尚未到点"
        ),
        metrics={
            "business_date": day.isoformat(),
            "daily": daily,
            "etf": etf,
            "archive_reports": int(report_count),
            "latest_archive_date": _iso(latest_report),
        },
        gaps=gaps,
        evidence={"api": "/api/reports/deliveries"},
    )


def _ops_module(session: Session, day: dt.date, now: dt.datetime) -> dict[str, Any]:
    alerts = list(session.scalars(select(Alert).where(Alert.state == "firing").order_by(Alert.id.desc()).limit(50)))
    day_start = dt.datetime.combine(day, dt.time.min, tzinfo=CST)
    day_end = day_start + dt.timedelta(days=1)
    runs = list(
        session.scalars(
            select(JobRun)
            .where(
                JobRun.started_at >= day_start,
                JobRun.started_at < day_end,
                JobRun.job_name != REVIEW_JOB,
            )
            .order_by(JobRun.started_at.desc())
        )
    )
    # An acknowledged failure stays in the run history but is not an open
    # operational failure; the same append-only review contract used by the
    # same-day card applies here.
    acknowledged = _acknowledged_run_ids(session, [run.id for run in runs])
    failed = [run for run in runs if (run.status == "failed" or shadow_failure(run)) and run.id not in acknowledged]
    blocked = [run for run in runs if run.status == "blocked" and run.id not in acknowledged]
    if failed:
        status = "failed"
    elif blocked or alerts:
        status = "warning"
    else:
        status = "ok"
    return _module(
        True,
        status,
        summary=f"firing 告警 {len(alerts)}；今日失败 {len(failed)}；阻断 {len(blocked)}",
        metrics={
            "firing_alerts": [
                {
                    "id": alert.id,
                    "key": alert.key,
                    "severity": alert.severity,
                    "summary": alert.summary,
                    "created_at": _iso(alert.created_at),
                    "last_seen_at": _iso(alert.last_seen_at),
                }
                for alert in alerts
            ],
            "failed_jobs": [
                {
                    "id": run.id,
                    "job_name": run.job_name,
                    "started_at": _iso(run.started_at),
                    "error": (run.error or "")[:200] or None,
                }
                for run in failed[:10]
            ],
            "blocked_jobs": [
                {"id": run.id, "job_name": run.job_name, "started_at": _iso(run.started_at)} for run in blocked[:10]
            ],
            "recent_jobs": len(runs),
        },
        gaps=[f"alert:{alert.key}" for alert in alerts] + [f"failed:{run.job_name}" for run in failed[:5]],
        evidence={"api": "/api/ops/job-runs"},
    )


def _timer_job(session: Session, name: str, day: dt.date) -> JobRun | None:
    # Gate blocks have no result.date. Select the latest actual timer execution
    # by Shanghai start time. Only the official 17:50 slot can certify acceptance.
    start = dt.datetime.combine(day, dt.time.min, tzinfo=CST)
    return session.scalar(
        select(JobRun)
        .where(
            JobRun.job_name == name,
            JobRun.trigger == "timer",
            JobRun.started_at >= start,
            JobRun.started_at < start + dt.timedelta(days=1),
            JobRun.status.in_(("succeeded", "failed", "blocked", "running")),
        )
        .order_by(JobRun.started_at.desc(), JobRun.id.desc())
        .limit(1)
    )


def _quality_sample(session: Session, day: dt.date, eod: EodRun | None) -> tuple[JobRun | None, dict]:
    run = _timer_job(session, "signals.acceptance", day)
    if run is None:
        run = _latest_job(session, "signals.acceptance", day)
    return (run, _acceptance_result(run, day, eod)) if run is not None else (None, {})


def _window_sample(session: Session, day: dt.date) -> tuple[JobRun | None, str | None]:
    run = _timer_job(session, "signals.chain_window", day)
    return _window_result(run, day)


def _window_result(run: JobRun | None, day: dt.date) -> tuple[JobRun | None, str | None]:
    if run is None:
        return None, None
    result = run.result if isinstance(run.result, dict) else {}
    if run.status in ("failed", "blocked") or result.get("ok") is False or result.get("verdict") == "FAIL":
        return run, "FAIL"
    if run.status != "succeeded" or not run.finished_at or run.finished_at.astimezone(CST).date() != day:
        return run, None
    if result.get("as_of", day.isoformat()) != day.isoformat():
        return run, None
    for row in result.get("rows") or []:
        if isinstance(row, dict) and row.get("date") == day.isoformat():
            return run, row.get("status")
    return run, result.get("verdict")


def _recent_quality(session: Session, day: dt.date, now: dt.datetime, limit: int = 10) -> list[dict[str, Any]]:
    days = _open_days(session, day, limit=limit)
    if not days:
        return []
    runs = {
        row.decision_date: row
        for row in session.scalars(
            select(EodRun)
            .where(EodRun.decision_date.in_(days), scheduled_run_filter())
            .distinct(EodRun.decision_date)
            .order_by(EodRun.decision_date, EodRun.attempt_no.desc(), EodRun.run_id.desc())
        )
    }
    start = dt.datetime.combine(days[0], dt.time.min, tzinfo=CST)
    end = dt.datetime.combine(days[-1] + dt.timedelta(days=1), dt.time.min, tzinfo=CST)
    # Match _timer_job and the result-date fallback in _quality_sample.
    timers: dict[tuple[str, dt.date], JobRun] = {}
    fallback: dict[str, JobRun] = {}
    for job in session.scalars(
        select(JobRun)
        .where(
            JobRun.job_name.in_(("signals.acceptance", "signals.chain_window")),
            or_(
                (JobRun.started_at >= start) & (JobRun.started_at < end),
                JobRun.result["date"].astext.in_([d.isoformat() for d in days]),
            ),
        )
        .order_by(JobRun.started_at.desc(), JobRun.id.desc())
    ):
        run_day = _job_day(job)
        if run_day and job.trigger == "timer" and job.status in ("succeeded", "failed", "blocked", "running"):
            timers.setdefault((job.job_name, run_day), job)
        if job.job_name == "signals.acceptance" and isinstance(job.result, dict):
            fallback.setdefault(str(job.result.get("date")), job)
    keys = {key: d for d in days for key in (f"watchdog:{d}:daily", f"daily-combined:{d}")}
    daily_rows: dict[dt.date, Outbox] = {}
    for row in session.scalars(
        select(Outbox)
        .where(Outbox.dedup_key.in_(keys))
        .order_by(((Outbox.mode == "live") & (Outbox.status == "sent")).desc(), Outbox.id.desc())
    ):
        daily_rows.setdefault(keys[row.dedup_key], row)
    deliveries = delivery_summaries(session, list(daily_rows.values()))
    out: list[dict[str, Any]] = []
    for current in days:
        run = runs.get(current)
        acceptance = timers.get(("signals.acceptance", current)) or fallback.get(current.isoformat())
        acceptance_result = _acceptance_result(acceptance, current, run) if acceptance else {}
        _, window_status = _window_result(timers.get(("signals.chain_window", current)), current)
        daily = deliveries[daily_rows[current].id] if current in daily_rows else None
        if current == day and not _due(day, DEADLINES["signals"], now):
            quality = "pending"
        elif acceptance_result.get("run_quality"):
            quality = acceptance_result["run_quality"]
        elif acceptance_result.get("verdict") == "FAIL":
            quality = "failed"
        elif acceptance_result.get("verdict") == "WARN":
            quality = "warn"
        elif daily and daily["recovery"] in ("retry", "manual"):
            quality = f"{daily['recovery']}_recovered"
        else:
            quality = "incomplete"
        natural = acceptance_result.get("natural_pass")
        out.append(
            {
                "business_date": current.isoformat(),
                "eod": f"{run.status}/{run.decision_outcome}" if run is not None else None,
                "acceptance": acceptance_result.get("verdict"),
                "run_quality": quality,
                "natural_pass": bool(natural),
                "chain_window": window_status,
                "notification": daily["recovery"] if daily else "missing",
            }
        )
    return out


def _issues(
    modules: dict[str, Any], ops: dict[str, Any] | None, signals: dict[str, Any] | None
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for name, module in modules.items():
        if name == "ops" or not module.get("available") or module.get("status") not in ("warning", "failed"):
            continue
        for gap in module.get("gaps", [])[:8]:
            if name == "signals" and gap == "notification_manual_recovery":
                continue
            issues.append(
                {
                    "id": f"{name}:{gap}",
                    "scope": name,
                    "severity": "critical" if module["status"] == "failed" else "warning",
                    "summary": f"{name}：{gap}",
                    "impact": "对应业务尚未完整完成",
                    "reason": gap,
                    "started_at": module.get("actual_at"),
                    "evidence": module.get("evidence"),
                }
            )
    if ops is not None:
        for alert in ops.get("metrics", {}).get("firing_alerts", []):
            issues.append(
                {
                    "id": f"ops:alert:{alert['key']}",
                    "scope": "ops",
                    "severity": "critical" if alert.get("severity") == "critical" else "warning",
                    "summary": alert.get("summary") or alert.get("key"),
                    "impact": "运维告警未恢复",
                    "reason": alert.get("key"),
                    "started_at": alert.get("created_at"),
                    "evidence": "/api/ops/alerts",
                }
            )
    if signals is not None and signals.get("metrics", {}).get("run_quality") == "manual_recovered":
        issues.append(
            {
                "id": "signals:manual_recovery",
                "scope": "signals",
                "severity": "warning",
                "summary": "最近完整交易日日报为手工补发",
                "impact": "业务已完成，但自然通过率不计入",
                "reason": "manual_recovered",
                "started_at": signals.get("actual_at"),
                "evidence": signals.get("evidence"),
            }
        )
    seen: set[str] = set()
    unique = []
    for issue in issues:
        if issue["id"] in seen:
            continue
        seen.add(issue["id"])
        unique.append(issue)
    return unique[:20]


@router.get("/evidence/{module}/{job_id}")
def overview_evidence(
    module: str,
    job_id: int = Path(ge=1, le=2**63 - 1),
    p: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Follow the card's exact run, exposing only the domain's public checks."""
    names = {"market": "market.health", "research": "research.compare"}
    if module not in names:
        raise HTTPException(status_code=404, detail="没有对应的证据入口")
    if not _allowed(p, module):
        raise HTTPException(status_code=403, detail="无权查看此领域的运行证据")
    run = db.scalar(select(JobRun).where(JobRun.id == job_id, JobRun.job_name == names[module]))
    if run is None:
        raise HTTPException(status_code=404, detail="找不到对应的运行证据")
    result = run.result if isinstance(run.result, dict) else {}
    if module == "market":
        checks = result.get("checks", {})
    else:
        checks = {k: result[k] for k in ("overall", "business_overall", "notification_overall") if k in result}
    return {
        "id": run.id,
        "job_name": run.job_name,
        "started_at": run.started_at,
        "status": run.status,
        "checks": {k: v for k, v in checks.items() if isinstance(v, str)} if isinstance(checks, dict) else {},
    }


@router.get("")
def overview(p: Principal = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    now = _now()
    day, session_name, session_label = _business_context(db, now)
    info = release_info()
    modules: dict[str, Any] = {}
    if _allowed(p, "market"):
        modules["market"] = _market_module(db, day, now, _due(day, DEADLINES["market"], now))
    else:
        modules["market"] = _module(False, "unknown", required_scope=MODULE_SCOPES["market"])
    if _allowed(p, "signals"):
        modules["signals"] = _signals_module(db, day, _due(day, DEADLINES["signals"], now))
    else:
        modules["signals"] = _module(False, "unknown", required_scope=MODULE_SCOPES["signals"])
    if _allowed(p, "research"):
        modules["research"] = _research_module(db, now)
    else:
        modules["research"] = _module(False, "unknown", required_scope=MODULE_SCOPES["research"])
    if _allowed(p, "reports"):
        modules["reports"] = _reports_module(db, day, _due(day, DEADLINES["reports"], now))
    else:
        modules["reports"] = _module(False, "unknown", required_scope=MODULE_SCOPES["reports"])
    ops = _ops_module(db, day, now) if _allowed(p, "ops") else None
    if ops is not None:
        modules["ops"] = ops
    else:
        modules["ops"] = _module(False, "unknown", required_scope=MODULE_SCOPES["ops"])
    signals = modules.get("signals") if modules.get("signals", {}).get("available") else None
    return {
        "generated_at": now.isoformat(),
        "version": info["version"],
        "release_sha": info["sha"],
        "release_base": info["base"],
        "today": now.date().isoformat(),
        "business_date": day.isoformat(),
        "session": session_name,
        "session_label": session_label,
        "timezone": "Asia/Shanghai",
        "access": {"kind": p.kind, "name": p.name, "scopes": list(p.scopes or [])},
        "modules": modules,
        "pending": _issues(modules, ops, signals),
        "same_day_failures": _same_day_failures(db, day, now=now, principal=p),
        "recent_quality": _recent_quality(db, day, now) if _allowed(p, "signals") or _allowed(p, "ops") else [],
    }
