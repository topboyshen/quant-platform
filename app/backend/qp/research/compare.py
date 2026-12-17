"""M5 research shadow comparator (R1-R10).

Read-only on both sides: source readers only issue SELECTs inside a read-only
transaction, qp side reads the ``research``/``notify`` schemas.  The only writes
are the optional JSON/Markdown report files.

Exit-code convention (CLI): 0 PASS/WARN, 1 FAIL, 2 BLOCKED.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import time
from collections import Counter
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from qp.models.base import Base
from qp.models.notify import DeliveryAttempt, Outbox
from qp.models.ops import JobRun
from qp.models.research import (
    AiMessage,
    BacktestEquity,
    BacktestTrade,
    Forecast,
    ForecastOutcome,
    ImportRun,
    LlmCall,
    ProfitObservation,
    ProfitPick,
    Project,
)
from qp.research.importer import (
    AI_SPECS,
    LEDGER_SPECS,
    PHASE2_SPECS,
    PROFIT_SPECS,
    PROJECT_SPECS,
    QD_SPECS,
    TableSpec,
)

UTC = dt.UTC
STATUS_ORDER = {"PASS": 0, "WARN": 1, "BLOCKED": 2, "FAIL": 3}


def _check(
    cid: str, status: str, summary: str, *, diffs: Iterable[str] = (), details: dict[str, Any] | None = None
) -> dict[str, Any]:
    return {
        "id": cid,
        "status": status,
        "summary": summary,
        "diffs": [str(item) for item in diffs],
        "details": details or {},
    }


def _blocked(
    cid: str, reason: str, *, diffs: Iterable[str] = (), details: dict[str, Any] | None = None
) -> dict[str, Any]:
    return _check(cid, "BLOCKED", reason, diffs=diffs, details=details)


def _source_error(table: str, exc: Exception) -> str:
    return f"{table}: source_error {type(exc).__name__}"


def _worst(checks: list[dict[str, Any]]) -> str:
    return max((c["status"] for c in checks), key=lambda status: STATUS_ORDER.get(status, 3), default="PASS")


def _count(session: Session, model: type[Base]) -> int:
    return session.scalar(select(func.count()).select_from(model.__table__)) or 0


def _count_specs(
    session: Session, reader: Any, specs: tuple[TableSpec, ...]
) -> tuple[dict[str, Any], list[str], list[str]]:
    details: dict[str, Any] = {}
    diffs: list[str] = []
    errors: list[str] = []
    for spec in specs:
        name = spec.model.__tablename__
        try:
            source = reader.count(spec.source_table)
        except Exception as exc:  # one broken source table blocks the check, not the run
            errors.append(_source_error(spec.source_table, exc))
            continue
        mirror = _count(session, spec.model)
        details[name] = {"source": source, "qp": mirror}
        if source != mirror:
            diffs.append(f"{name}: source={source} qp={mirror}")
    return details, diffs, errors


def _distribution(rows: Iterable[dict[str, Any]], key: str) -> dict[str, int]:
    return {str(k): v for k, v in Counter(row.get(key) for row in rows).items()}


def _close(left: float, right: float, *, tolerance: float = 1e-6) -> bool:
    return abs(float(left) - float(right)) <= max(tolerance, abs(float(left)) * 1e-9)


# --------------------------------------------------------------------------- R1/R2 ledger
def _check_ledger(session: Session, ledger: Any) -> list[dict[str, Any]]:
    if ledger is None:
        return [_blocked("R1", "ledger source not configured"), _blocked("R2", "ledger source not configured")]
    details, diffs, errors = _count_specs(session, ledger, LEDGER_SPECS)
    r1 = (
        _blocked("R1", "ledger source error", diffs=errors + diffs, details=details)
        if errors
        else _check(
            "R1",
            "FAIL" if diffs else "PASS",
            "ledger mirror row counts" + ("" if not diffs else " differ"),
            diffs=diffs,
            details=details,
        )
    )
    try:
        source_table = "forecast"
        src_f = _distribution(ledger.fetch(source_table), "status")
        source_table = "outcome_observation"
        src_o = _distribution(ledger.fetch(source_table), "outcome_status")
    except Exception as exc:
        r2 = _blocked("R2", "ledger status distribution error", diffs=[_source_error(source_table, exc)])
    else:
        qp_f = {
            str(k): v for k, v in session.execute(select(Forecast.status, func.count()).group_by(Forecast.status)).all()
        }
        qp_o = {
            str(k): v
            for k, v in session.execute(
                select(ForecastOutcome.outcome_status, func.count()).group_by(ForecastOutcome.outcome_status)
            ).all()
        }
        diffs = []
        if src_f != qp_f:
            diffs.append(f"forecast.status: source={src_f} qp={qp_f}")
        if src_o != qp_o:
            diffs.append(f"outcome.outcome_status: source={src_o} qp={qp_o}")
        r2 = _check(
            "R2",
            "FAIL" if diffs else "PASS",
            "forecast/outcome status distribution" + ("" if not diffs else " differs"),
            diffs=diffs,
            details={"forecast": src_f, "outcome": src_o},
        )
    return [r1, r2]


# --------------------------------------------------------------------------- R3-R6 QD mirrors
def _check_qd(session: Session, qd: Any) -> list[dict[str, Any]]:
    if qd is None:
        return [
            _blocked("R3", "QD source not configured"),
            _blocked("R4", "QD source not configured"),
            _blocked("R5", "QD source not configured"),
            _blocked("R6", "QD source not configured"),
        ]

    # R3 backtests: counts + two aggregate sums
    details, diffs, errors = _count_specs(session, qd, QD_SPECS)
    if not errors:
        try:
            source_table = "qd_backtest_equity_points"
            src_eq = float(qd.scalar(f"SELECT coalesce(sum(point_value), 0) FROM public.{source_table}"))
            source_table = "qd_backtest_trades"
            src_pf = float(qd.scalar(f"SELECT coalesce(sum(profit), 0) FROM public.{source_table}"))
        except Exception as exc:
            errors.append(_source_error(source_table, exc))
        else:
            qp_eq = float(session.scalar(select(func.sum(BacktestEquity.point_value))) or 0)
            qp_pf = float(session.scalar(select(func.sum(BacktestTrade.profit))) or 0)
            details["equity_sum"] = {"source": src_eq, "qp": qp_eq}
            details["trade_profit_sum"] = {"source": src_pf, "qp": qp_pf}
            if not _close(src_eq, qp_eq):
                diffs.append(f"equity_sum: source={src_eq} qp={qp_eq}")
            if not _close(src_pf, qp_pf):
                diffs.append(f"trade_profit_sum: source={src_pf} qp={qp_pf}")
    r3 = (
        _blocked("R3", "QD source error", diffs=errors + diffs, details=details)
        if errors
        else _check(
            "R3",
            "FAIL" if diffs else "PASS",
            "backtest history" + ("" if not diffs else " differs"),
            diffs=diffs,
            details=details,
        )
    )

    # R4 profit research
    details, diffs, errors = _count_specs(session, qd, PROFIT_SPECS)
    if not errors:
        try:
            source_table = "qd_profit_picks"
            src_keys = int(qd.scalar(f"SELECT count(DISTINCT pick_key) FROM public.{source_table}"))
            source_table = "qd_profit_pick_observations"
            src_net = float(qd.scalar(f"SELECT coalesce(sum(net_return), 0) FROM public.{source_table}"))
        except Exception as exc:
            errors.append(_source_error(source_table, exc))
        else:
            qp_keys = session.scalar(select(func.count(func.distinct(ProfitPick.pick_key)))) or 0
            qp_net = float(session.scalar(select(func.sum(ProfitObservation.net_return))) or 0)
            details["distinct_pick_key"] = {"source": src_keys, "qp": qp_keys}
            details["net_return_sum"] = {"source": src_net, "qp": qp_net}
            if src_keys != qp_keys:
                diffs.append(f"distinct_pick_key: source={src_keys} qp={qp_keys}")
            if not _close(src_net, qp_net):
                diffs.append(f"net_return_sum: source={src_net} qp={qp_net}")
    r4 = (
        _blocked("R4", "QD source error", diffs=errors + diffs, details=details)
        if errors
        else _check(
            "R4",
            "FAIL" if diffs else "PASS",
            "profit research" + ("" if not diffs else " differs"),
            diffs=diffs,
            details=details,
        )
    )

    # R5 AI records
    details, diffs, errors = _count_specs(session, qd, AI_SPECS)
    if not errors:
        try:
            source_table = "ai_chat_messages"
            src_sessions = int(qd.scalar(f"SELECT count(DISTINCT session_id) FROM public.{source_table}"))
        except Exception as exc:
            errors.append(_source_error(source_table, exc))
        else:
            qp_sessions = session.scalar(select(func.count(func.distinct(AiMessage.session_id)))) or 0
            details["message_sessions"] = {"source": src_sessions, "qp": qp_sessions}
            if src_sessions != qp_sessions:
                diffs.append(f"message_sessions: source={src_sessions} qp={qp_sessions}")
    r5 = (
        _blocked("R5", "QD source error", diffs=errors + diffs, details=details)
        if errors
        else _check(
            "R5",
            "FAIL" if diffs else "PASS",
            "AI tasks/sessions/messages" + ("" if not diffs else " differ"),
            diffs=diffs,
            details=details,
        )
    )

    # R6 projects/branches
    details, diffs, errors = _count_specs(session, qd, PROJECT_SPECS)
    if not errors:
        try:
            source_table = "qd_research_projects"
            src_rev = int(qd.scalar(f"SELECT coalesce(sum(revision), 0) FROM public.{source_table}"))
        except Exception as exc:
            errors.append(_source_error(source_table, exc))
        else:
            qp_rev = session.scalar(select(func.coalesce(func.sum(Project.revision), 0))) or 0
            details["project_revision_sum"] = {"source": src_rev, "qp": int(qp_rev)}
            if src_rev != int(qp_rev):
                diffs.append(f"project_revision_sum: source={src_rev} qp={qp_rev}")
    r6 = (
        _blocked("R6", "QD source error", diffs=errors + diffs, details=details)
        if errors
        else _check(
            "R6",
            "FAIL" if diffs else "PASS",
            "research projects/branches" + ("" if not diffs else " differ"),
            diffs=diffs,
            details=details,
        )
    )
    return [r3, r4, r5, r6]


# --------------------------------------------------------------------------- R7-R10 qp side
def _check_llm(session: Session) -> dict[str, Any]:
    total = _count(session, LlmCall)
    live_bad = (
        session.scalar(
            select(func.count()).select_from(LlmCall).where(LlmCall.mode == "live", LlmCall.status != "refused")
        )
        or 0
    )
    shadow_bad = (
        session.scalar(
            select(func.count()).select_from(LlmCall).where(LlmCall.mode == "replay", LlmCall.shadow.is_(False))
        )
        or 0
    )
    diffs = []
    if live_bad:
        diffs.append(f"live_calls_not_refused={live_bad}")
    if shadow_bad:
        diffs.append(f"replay_calls_not_shadow={shadow_bad}")
    return _check(
        "R7",
        "FAIL" if diffs else "PASS",
        "LLM entry point is replay-only" + ("" if not diffs else " violated"),
        diffs=diffs,
        details={"llm_calls": total, "live_not_refused": live_bad, "replay_not_shadow": shadow_bad},
    )


def _check_read_only(session: Session, readers: dict[str, Any]) -> dict[str, Any]:
    diffs: list[str] = []
    modes: dict[str, Any] = {}
    for name, reader in readers.items():
        if reader is None:
            modes[name] = "not_configured"
            continue
        try:
            modes[name] = "read_only" if reader.read_only() else "writable"
        except Exception as exc:
            modes[name] = f"error:{type(exc).__name__}"
        if modes[name] not in ("read_only", "not_configured"):
            diffs.append(f"{name}: {modes[name]}")
    latest: dict[str, Any] = {}
    for source in (
        "research_ledger",
        "phase2",
        "quantdinger",
        "quantdinger_ai",
        "quantdinger_profit",
        "quantdinger_projects",
    ):
        run = session.scalar(select(ImportRun).where(ImportRun.source == source).order_by(ImportRun.id.desc()).limit(1))
        latest[source] = run.status if run is not None else "missing"
        if run is not None and run.status == "failed":
            diffs.append(f"import_run_failed:{source}")
    return _check(
        "R8",
        "FAIL" if diffs else "PASS",
        "read-only sources and successful imports" + ("" if not diffs else " violated"),
        diffs=diffs,
        details={"source_modes": modes, "latest_imports": latest},
    )


def _check_idempotent(session: Session) -> dict[str, Any]:
    duplicates: list[str] = []
    for spec in LEDGER_SPECS + PHASE2_SPECS + QD_SPECS + AI_SPECS + PROFIT_SPECS + PROJECT_SPECS:
        table = spec.model.__table__
        pks = list(spec.pk_columns)
        sub = (
            select(*[table.c[name] for name in pks])
            .group_by(*[table.c[name] for name in pks])
            .having(func.count() > 1)
            .subquery()
        )
        n = session.scalar(select(func.count()).select_from(sub)) or 0
        if n:
            duplicates.append(f"{spec.model.__tablename__}: {n} duplicate key(s)")
    return _check(
        "R9",
        "FAIL" if duplicates else "PASS",
        "natural-key uniqueness" + ("" if not duplicates else " violated"),
        diffs=duplicates,
        details={
            "tables_checked": len(LEDGER_SPECS + PHASE2_SPECS + QD_SPECS + AI_SPECS + PROFIT_SPECS + PROJECT_SPECS)
        },
    )


ALLOWED_LIVE_PREFIXES = ("watchdog:", "daily-combined:", "etf-shadow:", "attribution-weekly:", "smoke:")
ALLOWED_LIVE_JOBS = frozenset(
    {"signals.watchdog", "signals.eod", "signals.eod_retry", "research.etf_shadow_report", "signals.attribution_weekly"}
)

# Narrow approval for operational alerts that are intentionally live.  The
# source job must match and the dedup key must belong to one of the documented
# producer branches.  Unknown families, unknown sources and research jobs still
# fail R10; only the alert families below are exempt from the job allowlist.
APPROVED_OPS_ALERT_RULES: dict[str, tuple[str, ...]] = {
    "market.health": (
        "market:health:calendar.qp",
        "market:health:index_close.qp_current",
        "market:health:qlib.current",
        "market:health:qlib.source_dolt",
        "market:health:snapshot.qp_current",
        "market:health:collector.market_reader",
        "market:health:sources.reachable",
        "market:health:compare.latest",
        "market:health:legacy.data_health",
        "market:health:snapshot.legacy_core_current",
        "market:health:macro.data",
    ),
    "market.compare": (
        "market:compare:calendar.legacy_vs_qp",
        "market:compare:calendar.qlib_vs_qp",
        "market:compare:index_close.legacy_vs_qp",
        "market:compare:snapshot.core_vs_qp",
        "market:compare:instruments.qlib_active_vs_names",
    ),
    "ops.healthcheck": (
        "backup_failure",
        "job_consecutive:",
        "market_source_failure",
        "signal_macro_unavailable",
        "signal_acceptance_failed",
        "signal_first_allowed",
        "signal_no_allowed",
        "signal_no_trigger",
        "signal_outcomes_stale",
    ),
    "ops.inventory": (
        "collector:",
        "unit:",
        "container:",
        "cert:",
        "egress:",
        "host:",
        "logs:",
    ),
}


def _alert_family(dedup_key: str) -> str | None:
    """Return the alert family (without its bucket stamp) for ops alert keys."""
    for prefix in ("ops.rule:", "alert:"):
        if dedup_key.startswith(prefix):
            family, sep, stamp = dedup_key[len(prefix) :].rpartition(":")
            if sep and family and stamp:
                return family
            return None
    return None


def _hour_stamp(value: str) -> bool:
    return len(value) == 11 and value[8] == "T" and value[:8].isdigit() and value[9:].isdigit()


def _approved_ops_alert(job_name: str, dedup_key: str) -> bool:
    if job_name == "ops.telegram_egress":
        prefix = "telegram.egress:recovered:"
        suffix = dedup_key.removeprefix(prefix)
        return dedup_key.startswith(prefix) and suffix.isascii() and suffix.isdecimal() and not suffix.startswith("0")
    if job_name == "ops.healthcheck" and dedup_key.startswith("ops.healthcheck:"):
        failed, sep, stamp = dedup_key[len("ops.healthcheck:") :].rpartition(":")
        return bool(sep and failed and _hour_stamp(stamp))
    rules = APPROVED_OPS_ALERT_RULES.get(job_name)
    family = _alert_family(dedup_key)
    if rules is None or family is None:
        return False
    return any(family.startswith(rule) if rule.endswith(":") else family == rule for rule in rules)


def _check_notify(session: Session) -> dict[str, Any]:
    """R10: live delivery is allowed only for approved signal/report producers.

    Research imports must stay shadow-only.  Operational alerts produced by
    ``ops.healthcheck``, ``ops.inventory``, ``ops.telegram_egress``,
    ``market.health`` and ``market.compare`` are approved through a narrow,
    source-bound key-family allowlist.  A live row from any other source, with
    an unknown key family or a spoofed prefix still fails the check.
    """
    rows = session.execute(
        select(Outbox, JobRun.job_name)
        .outerjoin(JobRun, JobRun.id == Outbox.source_job_run_id)
        .where(Outbox.mode != "shadow")
    ).all()
    unexpected: list[str] = []
    allowed: list[str] = []
    approved_ops: list[str] = []
    for outbox, job_name in rows:
        ok = False
        if job_name is not None:
            if job_name in ALLOWED_LIVE_JOBS:
                ok = True
            elif _approved_ops_alert(job_name, outbox.dedup_key):
                ok = True
                approved_ops.append(outbox.dedup_key)
        else:
            ok = any(outbox.dedup_key.startswith(prefix) for prefix in ALLOWED_LIVE_PREFIXES)
        target = f"{outbox.dedup_key} ({outbox.mode}/{outbox.status}, source={job_name or 'none'})"
        (allowed if ok else unexpected).append(target)
    attempts = session.scalar(select(func.count()).select_from(DeliveryAttempt)) or 0
    return _check(
        "R10",
        "FAIL" if unexpected else "PASS",
        "live notifications stay within approved producers" + ("" if not unexpected else " violated"),
        diffs=unexpected,
        details={
            "live_rows": len(rows),
            "allowed_live": allowed,
            "approved_ops_alerts": approved_ops,
            "unexpected_live": unexpected,
            "delivery_attempt": attempts,
        },
    )


# --------------------------------------------------------------------------- orchestration
def compare_research(
    session: Session,
    *,
    ledger: Any = None,
    phase2: Any = None,
    qd: Any = None,
    now: dt.datetime | None = None,
    run_id: int | None = None,
    trigger: str | None = None,
) -> dict[str, Any]:
    now = now or dt.datetime.now(UTC)
    checks: list[dict[str, Any]] = []
    checks.extend(_check_ledger(session, ledger))
    if phase2 is not None:
        details, diffs, errors = _count_specs(session, phase2, PHASE2_SPECS)
        checks.append(
            _blocked("R2P", "phase2 source error", diffs=errors + diffs, details=details)
            if errors
            else _check(
                "R2P",
                "FAIL" if diffs else "PASS",
                "phase2 lineage row counts" + ("" if not diffs else " differ"),
                diffs=diffs,
                details=details,
            )
        )
    checks.extend(_check_qd(session, qd))
    checks.append(_check_llm(session))
    checks.append(_check_read_only(session, {"ledger": ledger, "phase2": phase2, "qd": qd}))
    checks.append(_check_idempotent(session))
    checks.append(_check_notify(session))
    overall = _worst(checks)
    counts = Counter(c["status"] for c in checks)
    # Keep notification-policy failures (R10) visible without hiding the business
    # verdict of R1-R9/R2P.  The overall verdict still includes R10 for gates.
    business = [c for c in checks if c["id"] != "R10"]
    business_counts = Counter(c["status"] for c in business)
    notification = next(c for c in checks if c["id"] == "R10")
    report = {
        "schema_version": 1,
        "generated_at": now.isoformat(timespec="seconds"),
        "overall": overall,
        "gate_ok": overall in ("PASS", "WARN"),
        "business_overall": _worst(business),
        "business_counts": {k: business_counts.get(k, 0) for k in ("PASS", "WARN", "BLOCKED", "FAIL")},
        "notification_overall": notification["status"],
        "counts": {k: counts.get(k, 0) for k in ("PASS", "WARN", "BLOCKED", "FAIL")},
        "checks": checks,
    }
    if run_id is not None:
        report["run_id"] = run_id
    if trigger is not None:
        report["trigger"] = trigger
    return report


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


@contextlib.contextmanager
def _report_lock(path: Path, *, timeout: float = 5.0) -> Iterator[None]:
    """Cross-process lock for the per-date index and canonical report."""
    deadline = time.monotonic() + timeout
    fd: int | None = None
    while fd is None:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                stale = time.time() - path.stat().st_mtime > 30
            except FileNotFoundError:
                continue
            if stale:
                path.unlink(missing_ok=True)
                continue
            if time.monotonic() >= deadline:
                raise TimeoutError(f"report index is locked: {path}") from None
            time.sleep(0.01)
    try:
        os.write(fd, f"{os.getpid()}\n".encode())
        yield
    finally:
        os.close(fd)
        path.unlink(missing_ok=True)


def _run_token(result: dict[str, Any]) -> str:
    run_id = result.get("run_id")
    if run_id is not None:
        return f"run-{int(run_id)}"
    digits = "".join(ch for ch in str(result.get("generated_at") or "") if ch.isdigit())[:14]
    return f"manual-{digits or 'unknown'}-{os.getpid()}"


def _run_order(entry: dict[str, Any]) -> tuple[str, int, str]:
    return (str(entry.get("generated_at") or ""), int(entry.get("run_id") or 0), str(entry.get("token") or ""))


def _summary_text(result: dict[str, Any]) -> str:
    counts = result.get("counts") or {}
    return (
        f"{result.get('overall', 'UNKNOWN')} (PASS {counts.get('PASS', 0)} / WARN {counts.get('WARN', 0)} / "
        f"BLOCKED {counts.get('BLOCKED', 0)} / FAIL {counts.get('FAIL', 0)})"
    )


def _run_entry(result: dict[str, Any], token: str, json_path: Path, md_path: Path) -> dict[str, Any]:
    return {
        "token": token,
        "run_id": result.get("run_id"),
        "trigger": result.get("trigger"),
        "generated_at": result.get("generated_at"),
        "overall": result.get("overall"),
        "gate_ok": result.get("gate_ok"),
        "counts": result.get("counts") or {},
        "summary": _summary_text(result),
        "files": [str(json_path), str(md_path)],
    }


def _rebuild_index(out: Path, stamp: str) -> list[dict[str, Any]]:
    """Rebuild run entries from archived reports if the index is missing/corrupt."""
    entries: list[dict[str, Any]] = []
    prefix = f"{stamp}.research-compare."
    for path in sorted(out.glob(f"{prefix}*.json")):
        if path.name in (f"{stamp}.research-compare.json", f"{stamp}.research-compare.index.json"):
            continue
        result = _read_json(path)
        if result is None:
            continue
        token = path.name[len(prefix) : -len(".json")]
        if not token.startswith(("run-", "manual-")):
            continue
        entries.append(_run_entry(result, token, path, path.with_suffix(".md")))
    return entries


def _render_markdown(result: dict[str, Any], stamp: str) -> str:
    lines = [
        f"# qp M5 研究影子对比（{stamp}）",
        "",
        f"- 生成时间：{result['generated_at']}",
    ]
    if result.get("run_id") is not None or result.get("trigger") is not None:
        lines.append(f"- 触发方式：{result.get('trigger') or 'unknown'}；作业：{result.get('run_id') or '—'}")
    lines += [
        f"- **结论：{result['overall']}**（PASS {result['counts']['PASS']} / "
        f"WARN {result['counts']['WARN']} / BLOCKED {result['counts']['BLOCKED']} / "
        f"FAIL {result['counts']['FAIL']}）",
        f"- 业务检查（R1–R9/R2P）：{result.get('business_overall', '—')}；"
        f"通知策略（R10）：{result.get('notification_overall', '—')}",
        f"- 当日运行索引：`{stamp}.research-compare.index.json`",
        "",
        "| 检查 | 状态 | 摘要 |",
        "|---|---|---|",
    ]
    for c in result["checks"]:
        lines.append(f"| {c['id']} | {c['status']} | {c['summary']} |")
    diffs = [(c["id"], d) for c in result["checks"] for d in c.get("diffs", [])]
    if diffs:
        lines += ["", "## 差异", ""]
        lines += [f"- {cid}: {d}" for cid, d in diffs]
    return "\n".join(lines) + "\n"


def write_report(result: dict[str, Any], out_dir: str | Path) -> list[str]:
    """Write one immutable report pair per run plus the daily index.

    Layout for a date ``YYYY-MM-DD`` and a job run:

    - ``YYYY-MM-DD.research-compare.run-<id>.json/.md`` (or ``manual-...``):
      immutable artefacts for that run, including trigger and summary.
    - ``YYYY-MM-DD.research-compare.json/.md``: the latest run for the date.
    - ``YYYY-MM-DD.research-compare.index.json``: first scheduled run, first
      run and latest run for the date, with per-run summaries and file paths.
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stamp = str(result["generated_at"])[:10]
    token = _run_token(result)
    archive_json = out / f"{stamp}.research-compare.{token}.json"
    archive_md = out / f"{stamp}.research-compare.{token}.md"
    canonical_json = out / f"{stamp}.research-compare.json"
    canonical_md = out / f"{stamp}.research-compare.md"
    index_path = out / f"{stamp}.research-compare.index.json"
    lock_path = out / f".{stamp}.research-compare.lock"

    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    _atomic_write(archive_json, payload)
    _atomic_write(archive_md, _render_markdown(result, stamp))
    entry = _run_entry(result, token, archive_json, archive_md)

    with _report_lock(lock_path):
        index = _read_json(index_path) or {}
        runs = [r for r in index.get("runs", []) if isinstance(r, dict) and r.get("token") != token]
        if not runs and not index:
            runs = _rebuild_index(out, stamp)
            runs = [r for r in runs if r.get("token") != token]
        runs.append(entry)
        runs.sort(key=_run_order)
        scheduled = [r for r in runs if r.get("trigger") == "timer"]
        daily = {
            "schema_version": 1,
            "date": stamp,
            "first_run": runs[0] if runs else None,
            "first_scheduled": scheduled[0] if scheduled else None,
            "latest_run": runs[-1] if runs else None,
            "runs": runs,
        }
        _atomic_write(index_path, json.dumps(daily, ensure_ascii=False, indent=2) + "\n")

        previous = _read_json(canonical_json)
        if previous is None or _run_order(entry) >= _run_order(previous):
            _atomic_write(canonical_json, payload)
            _atomic_write(canonical_md, _render_markdown(result, stamp))
    return [
        str(canonical_json),
        str(canonical_md),
        str(archive_json),
        str(archive_md),
        str(index_path),
    ]
