"""M5 research shadow jobs: read-only imports from the legacy research stores.

No job in this module writes a legacy database, triggers a legacy task, sends a
notification or calls an LLM.  Sources are configured by path/DSN only; when a
source is not configured the job is a no-op so the timer can stay enabled.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import os
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from qp.config import get_settings
from qp.jobs.registry import JobContext, job
from qp.market.trading_calendar import day_status, previous_open_day, weekday_gaps
from qp.models.ops import JobRun
from qp.models.signals import RotationShadowDay, RotationShadowRun
from qp.research import etf_score
from qp.research.compare import compare_research, write_report
from qp.research.importer import (
    import_ai,
    import_backtests,
    import_ledger,
    import_phase2,
    import_projects,
)
from qp.research.sources import LedgerReader, Phase2Reader, QDReader
from qp.signals.eod import now_cst
from qp.signals.universe import TARGETS
from qp.signals.watchdog import build_daily_report, run_watchdog

DEFAULT_PHASE2_DB = "/var/lib/research-system-phase2/phase2.db"
DEFAULT_REPORT_DIR = "/var/lib/qp/research-reports"


@job(
    "research.import_ledger",
    "Mirror research_ledger into research.* (read-only source)",
    schedule_hint="every 10 min (qp-research-ledger.timer)",
)
def import_ledger_job(ctx: JobContext) -> dict:
    dsn = os.getenv("QP_LEDGER_DSN", "").strip()
    if not dsn:
        return {"ok": True, "skipped": "QP_LEDGER_DSN is not configured"}
    reader = LedgerReader(dsn)
    try:
        counts = import_ledger(ctx.engine, reader)
    finally:
        reader.close()
    return {"ok": True, "counts": counts}


@job(
    "research.import_phase2",
    "Mirror phase2 lineage into research.* (SQLite read-only)",
    schedule_hint="every 10 min (qp-research-phase2.timer)",
)
def import_phase2_job(ctx: JobContext) -> dict:
    path = os.getenv("QP_PHASE2_DB", DEFAULT_PHASE2_DB).strip()
    if not Path(path).is_file():
        return {"ok": True, "skipped": f"phase2 database not found: {path}"}
    counts = import_phase2(ctx.engine, Phase2Reader(path))
    return {"ok": True, "counts": counts}


DEFAULT_ETF_SCORE_INBOX = "/var/lib/qp/etf-score/latest.json"


@job(
    "research.etf_score_import",
    "Import an offline ETF research score snapshot (read-only; never an order/notification)",
    schedule_hint="Mon-Fri 16:55 CST (after 16:45 offline score)",
)
def import_etf_score_job(ctx: JobContext) -> dict:
    """Import the 20d snapshot and, when present, the independent 5d shadow.

    Each horizon has its own savepoint.  A malformed 5d file must not roll back
    a valid 20d snapshot (and vice versa); the failing feed is recorded, the
    job is marked failed so the timer retries, and a retry re-imports the good
    feed as an idempotent duplicate.
    """
    path = Path(os.getenv("QP_ETF_SCORE_INBOX", DEFAULT_ETF_SCORE_INBOX)).expanduser()
    feeds = [("20d", path), ("5d", path.with_name("latest-5d.json"))]
    existing = [(label, p) for label, p in feeds if p.is_file()]
    if not existing:
        return {"ok": True, "skipped": "no_score_file", "path": str(path), "paths": [str(p) for _, p in feeds]}
    imports: list[dict] = []
    with Session(ctx.engine) as session:
        for label, feed in existing:
            try:
                payload = json.loads(feed.read_text())
                with session.begin_nested():
                    result = etf_score.import_payload(session, payload)
                imports.append({"feed": label, "path": str(feed), "ok": True, **result})
            except Exception as exc:  # isolate one feed; report it, keep the other
                imports.append(
                    {"feed": label, "path": str(feed), "ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
                )
        session.commit()
    failed = [row["feed"] for row in imports if not row["ok"]]
    return {"ok": not failed, "imports": imports, "failed": failed}


TARGET_NAMES = {target.code: target.name for target in TARGETS}


def _score_block(session: Session, horizon: int) -> dict | None:
    out = etf_score.latest(session, horizon=horizon)
    run = out.get("run")
    if not run:
        return None
    scores = out.get("scores") or []
    try:
        etf_score.validate_scores(scores)
        complete = True
    except etf_score.ScorePayloadError:
        complete = False
    rows = [row for row in scores if row.get("eligible")]
    rows.sort(key=lambda row: row.get("rank") or 999)
    return {
        "run_id": run["id"],
        "model_version": run["model_version"],
        "data_cutoff": run["data_cutoff"],
        "stale": bool(run["stale"]),
        "expected_cutoff": run["expected_cutoff"],
        "complete": complete,
        "total": len(scores),
        "eligible": len(rows),
        "top8": [
            {"code": row["code"], "name": row["name"], "rank": row["rank"], "score": row["score"]}
            for row in (rows[:8] if complete else [])
        ],
        "metrics": run.get("metrics") or {},
    }


def _return(current: float | None, baseline: float | None) -> float | None:
    if current is None or baseline is None or baseline <= 0 or not math.isfinite(baseline):
        return None
    return current / baseline - 1 if math.isfinite(current) else None


def _rotation_block(session: Session, today: dt.date) -> dict | None:
    rule_version, phase = "qp-rotation.v1", "forward"
    days = select(RotationShadowDay).where(
        RotationShadowDay.rule_version == rule_version,
        RotationShadowDay.phase == phase,
        RotationShadowDay.trade_date <= today,
    )
    day = session.scalar(days.order_by(RotationShadowDay.trade_date.desc()).limit(1))
    if day is None:
        return None
    first = session.scalar(days.order_by(RotationShadowDay.trade_date.asc()).limit(1))
    # A missing weekday or mark must never turn a multi-session change into a daily one.
    previous = None
    if day.trade_date == today and day_status(session, today).is_open:
        prior = previous_open_day(session, today)
        if prior and not weekday_gaps(session, start=prior, as_of=today):
            previous = session.scalar(days.where(RotationShadowDay.trade_date == prior))
    run = session.scalar(
        select(RotationShadowRun)
        .where(
            RotationShadowRun.rule_version == rule_version,
            RotationShadowRun.phase == phase,
            RotationShadowRun.status == "executed",
            RotationShadowRun.execute_date <= day.trade_date,
        )
        .order_by(RotationShadowRun.execute_date.desc(), RotationShadowRun.id.desc())
        .limit(1)
    )
    positions = []
    for code in day.positions or {}:
        positions.append({"code": code, "name": TARGET_NAMES.get(code, code)})
    nav = float(day.nav)
    first_nav = float(first.nav) if first and first.nav else None
    benchmark = float(day.benchmark_nav) if day.benchmark_nav is not None else None
    first_bench = float(first.benchmark_nav) if first and first.benchmark_nav is not None else None
    ew = float(day.ew_nav) if day.ew_nav is not None else None
    first_ew = float(first.ew_nav) if first and first.ew_nav is not None else None
    return {
        "rule_version": day.rule_version,
        "trade_date": day.trade_date.isoformat(),
        "signal_date": run.signal_date.isoformat() if run and run.signal_date else None,
        "execute_date": run.execute_date.isoformat() if run and run.execute_date else None,
        "nav": nav,
        # Preserve the meaning of the three v1 return fields for existing readers.
        "baseline_date": first.trade_date.isoformat() if first else None,
        "previous_trade_date": previous.trade_date.isoformat() if previous else None,
        "nav_return": _return(nav, first_nav),
        "daily_nav_return": _return(nav, float(previous.nav)) if previous else None,
        "benchmark_nav": benchmark,
        "benchmark_return": _return(benchmark, first_bench),
        "daily_benchmark_return": _return(benchmark, float(previous.benchmark_nav))
        if previous and previous.benchmark_nav is not None
        else None,
        "ew_nav": ew,
        "ew_return": _return(ew, first_ew),
        "daily_ew_return": _return(ew, float(previous.ew_nav)) if previous and previous.ew_nav is not None else None,
        "positions": positions,
    }


def build_etf_shadow_report(session: Session, *, today) -> dict:
    """Read-only 17:40 research shadow; no order/formal-chain write."""
    score20 = _score_block(session, 20)
    score5 = _score_block(session, 5)
    missing = [f"{h}d 快照缺失" for h, block in ((20, score20), (5, score5)) if block is None]
    missing.extend(
        f"{h}日评分明细未通过完整性检查" for h, block in ((20, score20), (5, score5)) if block and not block["complete"]
    )
    stale = [
        f"{h}d stale（cutoff {block['data_cutoff']}）"
        for h, block in ((20, score20), (5, score5))
        if block and block["stale"]
    ]
    coverage = [
        f"{h}日 {block['eligible']}/{block['total']} 可评分（截至 {block['data_cutoff']}）"
        for h, block in ((5, score5), (20, score20))
        if block
    ]
    rotation = _rotation_block(session, today)
    rolling = ((score5 or {}).get("metrics") or {}).get("rolling_14f") or {}
    conclusion = "研究影子，不构成推荐；5d 仍不晋级"
    if rolling.get("median_alpha") is not None and rolling.get("alpha_nw_t") is not None:
        conclusion += (
            f"（14 折滚动 alpha 中位 {rolling['median_alpha'] * 100:+.2f}%，NW t {rolling['alpha_nw_t']:+.2f}）。"
        )
    else:
        conclusion += "。"
    return {
        "schema_version": 1,
        "report_type": "etf_shadow_report",
        "trade_date": today.isoformat(),
        "generated_at": now_cst().isoformat(timespec="seconds"),
        "read_only": True,
        "is_trade_signal": False,
        "scores": {"20": score20, "5": score5},
        "rotation": rotation,
        "data_quality": {
            "missing": missing,
            "stale": stale,
            "note": "；".join(coverage + missing + stale),
        },
        "conclusion": conclusion,
    }


def build_combined_report(session: Session, *, today) -> dict:
    """17:40 single message: EOD market/risk/signal + ETF research shadow."""
    now = now_cst()
    audit = run_watchdog(session, now=now, send_alert=False)
    daily = build_daily_report(session, result=audit, now=now)
    shadow = build_etf_shadow_report(session, today=today)
    daily["report_type"] = "daily_combined_report"
    daily["etf_shadow"] = shadow
    daily["read_only"] = True
    daily["is_trade_signal"] = False
    daily["combined_from"] = ["eod_daily_report", "etf_shadow_report"]
    return daily


@job(
    "research.etf_shadow_report",
    "17:40 combined daily: EOD market/risk/signal + 5d/20d + C13 (read-only)",
    schedule_hint="Mon-Fri 17:40 CST (after 17:25 score import)",
)
def etf_shadow_report_job(ctx: JobContext) -> dict:
    today = now_cst().date()
    combined = get_settings().signals_combined_report
    with Session(ctx.engine) as session:
        if combined:
            payload = build_combined_report(session, today=today)
            dedup_key = f"daily-combined:{today.isoformat()}"
            subject = f"每日报告 {today.isoformat()}"
            missing = payload["etf_shadow"]["data_quality"]["missing"]
        else:
            payload = build_etf_shadow_report(session, today=today)
            dedup_key = f"etf-shadow:{today.isoformat()}"
            subject = f"ETF 研究观察 {today.isoformat()}"
            missing = payload["data_quality"]["missing"]
        from qp.jobs.builtin import enqueue

        mode = "live" if get_settings().signals_notify_mode.strip().lower() == "live" else "shadow"
        inserted = enqueue(
            session,
            channel="telegram",
            recipient="signals" if mode == "live" else "shadow:signals-etf",
            dedup_key=dedup_key,
            subject=subject,
            body=json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str),
            source_job_run_id=ctx.run_id,
            mode=mode,
        )
        session.commit()
    return {
        "ok": True,
        "enqueued": inserted,
        "mode": mode,
        "trade_date": today.isoformat(),
        "missing": missing,
        "combined": combined,
    }


@job(
    "research.import_backtests",
    "Mirror QuantDinger backtest history into research.* (read-only; never re-runs a backtest)",
    schedule_hint="daily 17:30 CST (qp-research-backtests.timer)",
)
def import_backtests_job(ctx: JobContext) -> dict:
    dsn = os.getenv("QP_QD_DSN", "").strip()
    if not dsn:
        return {"ok": True, "skipped": "QP_QD_DSN is not configured"}
    reader = QDReader(dsn)
    try:
        counts = import_backtests(ctx.engine, reader)
    finally:
        reader.close()
    return {"ok": True, "counts": counts}


@job(
    "research.import_ai",
    "Mirror QuantDinger AI analysis/chat records into research.* (read-only; no LLM calls)",
    schedule_hint="daily 17:40 CST (qp-research-ai.timer)",
)
def import_ai_job(ctx: JobContext) -> dict:
    dsn = os.getenv("QP_QD_DSN", "").strip()
    if not dsn:
        return {"ok": True, "skipped": "QP_QD_DSN is not configured"}
    reader = QDReader(dsn)
    try:
        counts = import_ai(ctx.engine, reader)
    finally:
        reader.close()
    return {"ok": True, "counts": counts}


@job(
    "research.import_projects",
    "Mirror QuantDinger research projects/branches into research.* (read-only; writes stay with QD during shadow)",
    schedule_hint="daily 17:50 CST (qp-research-projects.timer)",
)
def import_projects_job(ctx: JobContext) -> dict:
    dsn = os.getenv("QP_QD_DSN", "").strip()
    if not dsn:
        return {"ok": True, "skipped": "QP_QD_DSN is not configured"}
    reader = QDReader(dsn)
    try:
        counts = import_projects(ctx.engine, reader)
    finally:
        reader.close()
    return {"ok": True, "counts": counts}


@job(
    "research.compare",
    "Research shadow comparison (read-only; report only)",
    schedule_hint="daily 18:10 CST (qp-research-compare.timer)",
)
def compare_job(ctx: JobContext) -> dict:
    ledger = LedgerReader(os.environ["QP_LEDGER_DSN"]) if os.getenv("QP_LEDGER_DSN") else None
    qd = QDReader(os.environ["QP_QD_DSN"]) if os.getenv("QP_QD_DSN") else None
    path = os.getenv("QP_PHASE2_DB", DEFAULT_PHASE2_DB).strip()
    phase2 = Phase2Reader(path) if path and Path(path).is_file() else None
    try:
        with Session(ctx.engine) as session:
            result = compare_research(
                session, ledger=ledger, phase2=phase2, qd=qd, run_id=ctx.run_id, trigger=ctx.trigger
            )
    finally:
        for reader in (ledger, qd):
            if reader is not None:
                reader.close()
    files = write_report(result, os.getenv("QP_RESEARCH_REPORT_DIR", DEFAULT_REPORT_DIR))
    return {
        "overall": result["overall"],
        "business_overall": result["business_overall"],
        "notification_overall": result["notification_overall"],
        "counts": result["counts"],
        "files": files,
    }


@job(
    "research.freeze_daily",
    "Build the immutable natural research freeze snapshot for today (fail closed)",
    schedule_hint="Mon-Fri 18:15 CST (qp-research-freeze-daily.timer)",
)
def freeze_daily_job(ctx: JobContext) -> dict:
    import datetime as dt

    from qp.market.trading_calendar import calendar_status_dict, day_status
    from qp.research.dualengine.provenance import verify_natural_dataset_provenance, verify_systemd_schedule
    from qp.research.freeze import open_frozen_dataset
    from qp.research.natural import (
        DEFAULT_CALENDAR_START,
        DEFAULT_WINDOW_START,
        NaturalFreezeError,
        build_daily_natural_dataset,
    )

    now = now_cst()
    today = now.date()
    with Session(ctx.engine) as session:
        status = day_status(session, today, origin="qp")
    calendar_info = calendar_status_dict(status)
    if status.state == "closed":
        return {"ok": True, "skipped": "market_closed", "date": today.isoformat(), "calendar": calendar_info}
    if status.state != "open":
        return {
            "ok": False,
            "error": "calendar_unknown",
            "date": today.isoformat(),
            "calendar": calendar_info,
        }
    schedule_evidence = verify_systemd_schedule("freeze", now=now)
    if schedule_evidence.get("verified") is not True:
        return {
            "ok": False,
            "error": "schedule_provenance_failed",
            "schedule_provenance": schedule_evidence,
            "date": today.isoformat(),
            "calendar": calendar_info,
        }
    window_start_raw = os.getenv("QP_NATURAL_WINDOW_START", "").strip()
    if window_start_raw:
        try:
            window_start = dt.date.fromisoformat(window_start_raw)
        except ValueError:
            return {
                "ok": False,
                "error": "invalid QP_NATURAL_WINDOW_START",
                "date": today.isoformat(),
                "calendar": calendar_info,
            }
    else:
        window_start = DEFAULT_WINDOW_START
    calendar_start_raw = os.getenv("QP_NATURAL_CALENDAR_START", "").strip()
    if calendar_start_raw:
        try:
            calendar_start = dt.date.fromisoformat(calendar_start_raw)
        except ValueError:
            return {
                "ok": False,
                "error": "invalid QP_NATURAL_CALENDAR_START",
                "date": today.isoformat(),
                "calendar": calendar_info,
            }
    else:
        calendar_start = DEFAULT_CALENDAR_START
    root = os.getenv("QP_NATURAL_FREEZE_ROOT", "/var/lib/qp/natural-freeze").strip() or "/var/lib/qp/natural-freeze"
    try:
        with Session(ctx.engine) as session:
            result = build_daily_natural_dataset(
                session=session,
                as_of=today,
                root=root,
                window_start=window_start,
                calendar_start=calendar_start,
                schedule_provenance=schedule_evidence,
            )
    except NaturalFreezeError as exc:
        return {
            "ok": False,
            "error": str(exc),
            "error_type": type(exc).__name__,
            "date": today.isoformat(),
            "calendar": calendar_info,
        }
    try:
        handle = open_frozen_dataset(Path(result["path"]))
    except Exception as exc:
        return {
            "ok": False,
            "error": f"built frozen dataset is unreadable: {exc}",
            "date": today.isoformat(),
            "calendar": calendar_info,
        }
    dataset_provenance = verify_natural_dataset_provenance(
        handle,
        business_day=today,
        now=now,
        freeze_evidence=schedule_evidence,
    )
    if dataset_provenance.get("ok") is not True:
        return {
            "ok": False,
            "error": "dataset_provenance_failed",
            "errors": dataset_provenance.get("errors", []),
            "date": today.isoformat(),
            "calendar": calendar_info,
        }
    return {
        "ok": True,
        "date": today.isoformat(),
        "calendar": calendar_info,
        "schedule_provenance": schedule_evidence,
        "dataset_provenance": dataset_provenance,
        **result,
    }


def _freeze_receipt_for(engine, freeze_evidence: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return the ops.job_run receipt of the freeze invocation that produced the dataset."""

    expected_invocation = (freeze_evidence or {}).get("service_invocation_id")
    with Session(engine) as session:
        rows = list(
            session.scalars(
                select(JobRun).where(JobRun.job_name == "research.freeze_daily").order_by(JobRun.id.desc()).limit(200)
            )
        )
    selected = None
    if expected_invocation:
        for row in rows:
            result = row.result if isinstance(row.result, dict) else {}
            provenance = result.get("schedule_provenance") if isinstance(result, dict) else None
            if isinstance(provenance, dict) and provenance.get("service_invocation_id") == expected_invocation:
                selected = row
                break
    if selected is None and rows:
        selected = rows[0]
    if selected is None:
        return None
    return {
        "id": selected.id,
        "job_name": selected.job_name,
        "status": selected.status,
        "trigger": selected.trigger,
        "result": selected.result,
    }


@job(
    "research.dual_engine",
    "Daily Python-vs-DuckDB C3/C13 reconciliation on a verified natural frozen snapshot",
    schedule_hint="daily 18:30 CST (qp-research-dual-engine.timer)",
)
def dual_engine_job(ctx: JobContext) -> dict:
    import datetime as dt

    from qp.market.trading_calendar import calendar_status_dict, day_status
    from qp.research.dualengine import (
        DualEngineError,
        SessionCalendar,
        evaluate_window,
        run_observation,
    )
    from qp.research.dualengine.provenance import verify_natural_dataset_provenance, verify_systemd_schedule
    from qp.research.freeze import open_frozen_dataset

    now = now_cst()
    today = now.date()
    with Session(ctx.engine) as session:
        status = day_status(session, today, origin="qp")
    calendar_info = calendar_status_dict(status)
    if status.state == "closed":
        return {"ok": True, "skipped": "market_closed", "date": today.isoformat(), "calendar": calendar_info}
    if status.state != "open":
        return {
            "ok": False,
            "error": "calendar_unknown",
            "date": today.isoformat(),
            "calendar": calendar_info,
        }
    window_start_raw = os.getenv("QP_DUAL_ENGINE_WINDOW_START", "").strip()
    window_start: dt.date | None = None
    if window_start_raw:
        try:
            window_start = dt.date.fromisoformat(window_start_raw)
        except ValueError:
            return {
                "ok": False,
                "error": "invalid QP_DUAL_ENGINE_WINDOW_START",
                "date": today.isoformat(),
                "calendar": calendar_info,
            }
    trigger = "natural" if ctx.trigger == "timer" else "manual"
    root = os.getenv("QP_DUAL_ENGINE_ROOT", "/var/lib/qp/dual-engine").strip() or "/var/lib/qp/dual-engine"
    dataset_path = os.getenv("QP_DUAL_ENGINE_DATASET", "").strip()
    if not dataset_path:
        natural_root = (
            os.getenv("QP_NATURAL_FREEZE_ROOT", "/var/lib/qp/natural-freeze").strip() or "/var/lib/qp/natural-freeze"
        )
        candidate = Path(natural_root) / "datasets" / today.isoformat()
        if candidate.is_dir():
            dataset_path = str(candidate)
    if not dataset_path:
        return {
            "ok": False,
            "error": "dataset_not_configured",
            "date": today.isoformat(),
            "calendar": calendar_info,
        }
    schedule_evidence = None
    if trigger == "natural":
        schedule_evidence = verify_systemd_schedule("dual", now=now)
        if schedule_evidence.get("verified") is not True:
            return {
                "ok": False,
                "error": "schedule_provenance_failed",
                "schedule_provenance": schedule_evidence,
                "date": today.isoformat(),
                "calendar": calendar_info,
            }
    dataset_input: Any = Path(dataset_path)
    dataset_provenance: dict[str, Any] | None = None
    if trigger == "natural":
        try:
            handle = open_frozen_dataset(Path(dataset_path))
        except Exception as exc:
            return {
                "ok": False,
                "error": f"invalid natural frozen dataset: {exc}",
                "date": today.isoformat(),
                "calendar": calendar_info,
            }
        freeze_evidence = verify_systemd_schedule(
            "freeze",
            now=now,
            require_recent=False,
            require_process_invocation=False,
            require_service_active=False,
        )
        dataset_provenance = verify_natural_dataset_provenance(
            handle,
            business_day=today,
            now=now,
            freeze_evidence=freeze_evidence,
            freeze_receipt=_freeze_receipt_for(ctx.engine, freeze_evidence),
            require_freeze_receipt=True,
        )
        if dataset_provenance.get("ok") is not True or freeze_evidence.get("verified") is not True:
            return {
                "ok": False,
                "error": "dataset_provenance_failed",
                "errors": dataset_provenance.get("errors", []),
                "freeze_timer": freeze_evidence,
                "date": today.isoformat(),
                "calendar": calendar_info,
            }
        dataset_input = handle
    try:
        with Session(ctx.engine) as session:
            recorded = run_observation(
                dataset_input,
                root=root,
                trigger=trigger,
                observed_on=today,
                calendar=SessionCalendar(session, origin="qp"),
                now=now,
                schedule_provenance=schedule_evidence,
            )
    except DualEngineError as exc:
        return {
            "ok": False,
            "error": str(exc),
            "error_type": type(exc).__name__,
            "date": today.isoformat(),
            "calendar": calendar_info,
        }
    params = recorded["parameters"]
    accepted = params.get("status") == "accepted"
    with Session(ctx.engine) as session:
        window = evaluate_window(
            root,
            calendar=SessionCalendar(session, origin="qp"),
            start=window_start,
            as_of=today,
        )
    observation = {
        "experiment_id": recorded["experiment_id"],
        "status": params.get("status"),
        "path": recorded.get("path"),
        "dataset_id": recorded.get("dataset_id"),
        "reports": {
            key: {
                "accepted": info.get("accepted"),
                "n_unexplained": info.get("summary", {}).get("n_unexplained"),
            }
            if isinstance(info, dict)
            else None
            for key, info in (params.get("reports") or {}).items()
        },
    }
    window_ok = window.get("status") != "failed"
    result = {
        "ok": accepted and window_ok,
        "date": today.isoformat(),
        "observed_on": params.get("observed_on"),
        "trigger": trigger,
        "observation": observation,
        "window": {
            "status": window.get("status"),
            "complete": window.get("complete"),
            "observed_days": window.get("observed_days"),
            "required_days": window.get("required_days"),
            "trading_days_elapsed": window.get("trading_days_elapsed"),
            "window_start": window.get("window_start"),
            "window_end": window.get("window_end"),
            "missing_days": window.get("missing_days"),
            "failed_days": window.get("failed_days"),
            "errors": window.get("errors"),
        },
    }
    if not accepted:
        result["error"] = recorded.get("error") or "dual-engine reconciliation rejected"
    elif not window_ok:
        result["error"] = "continuous observation window failed"
    return result
