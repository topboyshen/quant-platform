"""M4 signals jobs (SHADOW). Writes only to db qp schema ``signals``; no notification and no
legacy state file is touched. Deployment of the timer stays gated on M3 PASS."""

from __future__ import annotations

import datetime as dt
import json

from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from qp.config import get_settings
from qp.jobs.gates import require_eod_success, require_job_success
from qp.jobs.registry import JobContext, job
from qp.models.ops import JobRun
from qp.signals.approved import build_previous_day_digest
from qp.signals.eod import (
    now_cst,
    previous_open_day,
    record_skipped_run,
    run_eod,
    trading_day_status,
)
from qp.signals.outcome_pending import collection_ok as outcomes_ok
from qp.signals.outcomes import evaluate_pending
from qp.signals.repair import run_repair
from qp.signals.watchdog import latest_retryable_run, run_watchdog


def _gate(
    ctx: JobContext,
    upstream: str,
    *,
    max_age_hours: float = 8.0,
    expected_date: dt.date | None = None,
    require_latest_success: bool = False,
    require_chain: bool = False,
) -> dict:
    if upstream == "signals.eod" and expected_date is not None:
        return require_eod_success(
            ctx.engine,
            now=now_cst(),
            expected_date=expected_date,
            max_age_hours=max_age_hours,
            require_chain=require_chain,
        )
    return require_job_success(
        ctx.engine,
        upstream,
        max_age_hours=max_age_hours,
        expected_date=expected_date,
        require_latest_success=require_latest_success,
    )


def _blocked(gate: dict) -> dict | None:
    return None if gate.get("ok") else _gate_failure(gate)


def _gate_failure(gate: dict) -> dict:
    return {"ok": False, "blocked": "upstream_gate", "gate": gate}


def _daily_calendar_result(session: Session, day: dt.date) -> dict | None:
    is_open, source = trading_day_status(session, day)
    if is_open is None:
        return {"ok": False, "reason": "calendar_unknown", "calendar_source": source}
    if not is_open:
        return {"ok": True, "skipped": "non_trading_day", "calendar_source": source}
    return None


def _publication_isolation_failure(session: Session, gate: dict) -> dict | None:
    # READ COMMITTED gives the final gate a fresh view after any lock wait.
    # A fixed transaction snapshot could still see a superseded success.
    if gate.get("eod_run_id") is not None and session.connection().get_isolation_level() != "READ COMMITTED":
        return _gate_failure({**gate, "ok": False, "reason": "upstream_gate_isolation"})
    return None


def _final_eod_gate(session: Session, gate: dict, day: dt.date, *, require_chain: bool) -> dict | None:
    """Recheck after all external work, holding the job lock until commit or rollback."""
    # Registration and terminal status writes are separate transactions,
    # outside the EOD day lock. A row lock would not prevent new registrations.
    session.execute(text("SET LOCAL lock_timeout = '2s'"))
    try:
        session.execute(text("LOCK TABLE ops.job_run IN SHARE MODE"))
    except OperationalError as exc:
        if getattr(exc.orig, "sqlstate", None) != "55P03":
            raise
        return _gate_failure({**gate, "ok": False, "reason": "upstream_job_lock_timeout"})
    current = require_eod_success(session.connection(), now=now_cst(), expected_date=day, require_chain=require_chain)
    if not current["ok"]:
        return _gate_failure(current)
    if any(current.get(key) != gate.get(key) for key in ("upstream_run_id", "eod_run_id", "batch_key")):
        return _gate_failure({**current, "ok": False, "reason": "upstream_eod_batch_mismatch"})
    return None


@job(
    "signals.eod",
    "Swing EOD: 40-ETF trend scan + macro-risk gate -> signals.*",
    schedule_hint="Mon-Fri 15:30 CST (legacy 15:30; notifications live since 2026-11-13)",
)
def eod_job(ctx: JobContext) -> dict:
    today = now_cst().date()
    with Session(ctx.engine) as session:
        is_open, calendar_source = trading_day_status(session, today)
        if is_open is None:
            return {
                "ok": False,
                "status": "blocked",
                "reason": "calendar_unknown",
                "calendar_source": calendar_source,
                "decision_date": today.isoformat(),
            }
        if not is_open:
            out = record_skipped_run(
                session, today, source=calendar_source, batch_source="timer" if ctx.trigger == "timer" else "manual"
            )
            session.commit()
            out["ok"] = True
            return out
        previous = previous_open_day(session, today)
        out = run_eod(
            session,
            decision_date=today,
            previous_session=previous,
            batch_source="timer" if ctx.trigger == "timer" else "manual",
        )
        session.commit()
    out["calendar_source"] = calendar_source
    out["previous_session"] = previous.isoformat() if previous else None
    out["ok"] = out["status"] != "failed"
    return out


@job(
    "signals.eod_retry",
    "Same-day EOD retry only after data_unavailable with zero signals (legacy 15:48 gate)",
    schedule_hint="Mon-Fri 15:48 CST (ExecCondition equivalent; never starts a first run)",
)
def eod_retry_job(ctx: JobContext) -> dict:
    today = now_cst().date()
    with Session(ctx.engine) as session:
        is_open, calendar_source = trading_day_status(session, today)
        if is_open is None:
            return {"ok": False, "retried": False, "reason": "calendar_unknown", "calendar_source": calendar_source}
        if not is_open:
            return {"ok": True, "retried": False, "reason": "non_trading_day", "calendar_source": calendar_source}
        latest, retryable = latest_retryable_run(session, today, timer_only=ctx.trigger == "timer")
        if not retryable:
            return {
                "ok": True,
                "retried": False,
                "reason": "not_retryable",
                "latest_status": getattr(latest, "status", None),
                "latest_outcome": getattr(latest, "decision_outcome", None),
            }
        previous = previous_open_day(session, today)
        out = run_eod(
            session,
            decision_date=today,
            previous_session=previous,
            batch_source="timer" if ctx.trigger == "timer" else "manual",
        )
        session.commit()
    out.update({"ok": out["status"] != "failed", "retried": True, "calendar_source": calendar_source})
    return out


def eod_for_date(ctx: JobContext, decision_date: dt.date) -> dict:
    """Manual/backfill helper: one explicit attempt (still shadow-only)."""
    with Session(ctx.engine) as session:
        previous = previous_open_day(session, decision_date)
        out = run_eod(session, decision_date=decision_date, previous_session=previous, batch_source="manual")
        session.commit()
    out["ok"] = out["status"] != "failed"
    return out


@job(
    "signals.watchdog",
    "Swing EOD terminal audit 15:40/15:50; shadow outbox only",
    schedule_hint="Mon-Fri 15:40,15:50 CST",
)
def watchdog_job(ctx: JobContext) -> dict:
    with Session(ctx.engine) as session:
        out = run_watchdog(session, source_job_run_id=ctx.run_id)
        session.commit()
    # A failed EOD is the object of this inspection, not a crash of the watchdog job.
    out["inspection_ok"] = bool(out.get("ok"))
    out["ok"] = True
    return out


@job(
    "signals.total_amount_repair",
    "Fill an empty same-day total_amount after partial/macro_data_partial (15:45-16:00)",
    schedule_hint="Mon-Fri 15:47,15:57 CST",
)
def total_amount_repair_job(ctx: JobContext) -> dict:
    with Session(ctx.engine) as session:
        out = run_repair(session)
        session.commit()
    out["ok"] = bool(out.get("ok"))
    return out


@job(
    "signals.chain_snapshot",
    "ETF record-chain snapshot for the business day (after EOD window)",
    schedule_hint="Mon-Fri 15:55 CST (record chain; no-op unless QP_RECORD_CHAIN=1)",
)
def chain_snapshot_job(ctx: JobContext) -> dict:
    from qp.signals import chain

    if not chain.enabled():
        return {"ok": True, "skipped": "record_chain_disabled"}
    today = now_cst().date()
    with Session(ctx.engine) as session:
        calendar = _daily_calendar_result(session, today)
        if calendar is not None:
            return {**calendar, "business_date": today.isoformat()}
        gate = _gate(ctx, "signals.eod", expected_date=today, require_chain=True)
        blocked = _blocked(gate)
        if blocked:
            return blocked
        blocked = _publication_isolation_failure(session, gate)
        if blocked:
            return blocked
        publication = session.begin_nested() if gate.get("eod_run_id") is not None else None
        out = chain.build_snapshot(
            session,
            business_date=today,
            now=now_cst(),
            expected_batch_key=gate.get("batch_key"),
            expected_run_id=gate.get("eod_run_id"),
        )
        if gate.get("batch_key") and out.get("reason") in ("no_batch", "upstream_eod_batch_mismatch"):
            return {
                "ok": False,
                "blocked": "upstream_gate",
                "gate": {**gate, "ok": False, "reason": "upstream_eod_batch_mismatch"},
            }
        if out.get("ok"):
            from qp.signals import chain_compare

            out["compare"] = chain_compare.compare(session, today, snapshot_id=out.get("snapshot_id"))
        if publication is not None:
            blocked = _final_eod_gate(session, gate, today, require_chain=True)
            if blocked:
                publication.rollback()
                return blocked
        session.commit()
    out["upstream_gate"] = gate
    if out.get("reason") == "no_batch":
        return {"ok": True, "skipped": "no_batch", "business_date": today.isoformat(), "upstream_gate": gate}
    out["ok"] = bool(out.get("ok"))
    return out


@job(
    "signals.chain_import_history",
    "One-off: import existing target_decision/decision_outcome rows as legacy.v0 chain history",
    schedule_hint="manual only (record chain history import)",
)
def chain_import_history_job(ctx: JobContext) -> dict:
    from qp.signals import chain, chain_import

    if not chain.enabled():
        return {"ok": True, "skipped": "record_chain_disabled"}
    with Session(ctx.engine) as session:
        out = chain_import.import_history(session, apply=True)
        session.commit()
    out.setdefault("ok", True)
    return out


@job(
    "signals.outcomes",
    "Collect matured 1/3/5/10/20-session outcomes for swing decisions",
    schedule_hint="Mon-Fri 16:10 CST",
)
def outcomes_job(ctx: JobContext) -> dict:
    with Session(ctx.engine) as session:
        out = evaluate_pending(session, as_of=now_cst().date())
        session.commit()
    out["ok"] = outcomes_ok(out)
    return out


@job(
    "signals.shadow_record",
    "Copy risk-blocked triggered entries into the shadow sample channel (validation only)",
    schedule_hint="Mon-Fri 15:36 CST (after EOD; no notification)",
)
def shadow_record_job(ctx: JobContext) -> dict:
    from qp.signals import shadow

    with Session(ctx.engine) as session:
        # every date: a late EOD is picked up by the next run instead of being skipped
        out = shadow.record(session)
        session.commit()
    out["ok"] = True
    return out


def _covered_rule_run(session: Session, now: dt.datetime, eod_run_id: int) -> int | None:
    """A manual run, partial scan or superseded EOD cannot suppress the retry."""
    from qp.signals.rule_shadow import generation_ok
    from qp.signals.universe import TARGETS

    rows = session.execute(
        select(JobRun.id, JobRun.result)
        .where(
            JobRun.job_name == "signals.rule_shadow",
            JobRun.trigger == "timer",
            JobRun.status == "succeeded",
            JobRun.started_at >= now.replace(hour=0, minute=0, second=0, microsecond=0),
            JobRun.finished_at <= now,
        )
        .order_by(JobRun.id.desc())
    )
    for run_id, result in rows:
        if (
            result.get("day") == now.date().isoformat()
            and result.get("ok") is True
            and generation_ok(result)
            and result["expected"] == len(TARGETS)
            and (result.get("upstream_gate") or {}).get("ok") is True
            and (result.get("upstream_gate") or {}).get("eod_run_id") == eod_run_id
        ):
            return run_id
    return None


@job(
    "signals.rule_shadow",
    "Experimental rule qp-swing.v2 signals (2x volume breakout); shadow tables only",
    schedule_hint="Mon-Fri 15:37, 16:00 CST (same-day coverage retry; never live, never notified)",
)
def rule_shadow_job(ctx: JobContext) -> dict:
    from qp.signals import rule_shadow

    now = now_cst()
    today = now.date()
    with Session(ctx.engine) as session:
        is_open, calendar_source = trading_day_status(session, today)
        if is_open is None:
            return {
                "ok": False,
                "error": "calendar_day_unknown",
                "day": today.isoformat(),
                "calendar_source": calendar_source,
            }
        if not is_open:
            return {"ok": True, "skipped": "non_trading_day", "day": today.isoformat()}
        gate = _gate(ctx, "signals.eod", expected_date=today)
        blocked = _blocked(gate)
        if blocked:
            return blocked
        blocked = _publication_isolation_failure(session, gate)
        if blocked:
            return blocked
        eod_id = gate.get("eod_run_id")
        if ctx.trigger == "timer" and eod_id is not None:
            prior_id = _covered_rule_run(session, now, eod_id)
            if prior_id is not None:
                return {
                    "ok": True,
                    "day": today.isoformat(),
                    "skipped": "already_covered",
                    "covered_by_job_id": prior_id,
                    "upstream_gate": gate,
                }
        publication = session.begin_nested() if eod_id is not None else None
        out = rule_shadow.generate(
            session,
            day=today,
            eod_run_id=eod_id,
            generation_job_id=ctx.run_id if ctx.trigger == "timer" else None,
            manual_replay=ctx.trigger != "timer",
        )
        if not out.get("blocked") and not rule_shadow.generation_ok(out):
            out["blocked"] = "rule_shadow_incomplete_coverage"
        if out.get("blocked"):
            if publication is not None:
                publication.rollback()
            return {**out, "ok": False, "inserted": 0, "bound": 0, "upstream_gate": gate}
        if publication is not None:
            blocked = _final_eod_gate(session, gate, today, require_chain=False)
            if blocked:
                publication.rollback()
                return {**blocked, "inserted": 0, "bound": 0}
        session.commit()
    out["upstream_gate"] = gate
    out["ok"] = True
    return out


@job(
    "signals.rule_shadow_outcomes",
    "Forward returns for the experimental rule signals (1/3/5/10/20 sessions)",
    schedule_hint="Mon-Fri 16:17 CST (after shadow outcomes)",
)
def rule_shadow_outcomes_job(ctx: JobContext) -> dict:
    from qp.signals import rule_shadow, shadow

    with Session(ctx.engine) as session:
        out = rule_shadow.collect(session, as_of=shadow.closed_through(now_cst()))
        session.commit()
    out["benchmark_warnings"] = [
        f"{attempt.get('source')}:{attempt.get('error')}"
        for attempt in out.get("benchmark_attempts") or []
        if attempt.get("error")
    ]
    out["ok"] = rule_shadow.collection_ok(out)
    return out


@job(
    "signals.rotation_shadow",
    "C13 cross-sectional ETF rotation shadow (250d Top8, 20-session rebalance); shadow tables only",
    schedule_hint="Mon-Fri 15:50, 16:40 CST (idempotent publication-lag retry; no live/notify)",
)
def rotation_shadow_job(ctx: JobContext) -> dict:
    from qp.signals import rotation_shadow

    today = now_cst().date()
    with Session(ctx.engine) as session:
        is_open, calendar_source = trading_day_status(session, today)
        if is_open is None:
            return {
                "ok": False,
                "error": "calendar_day_unknown",
                "day": today.isoformat(),
                "calendar_source": calendar_source,
            }
        if not is_open:
            return {"ok": True, "skipped": "non_trading_day", "day": today.isoformat()}
        out = rotation_shadow.step(session, as_of=today)
        session.commit()
    out["ok"] = bool(out.get("ok"))
    out["calendar_source"] = calendar_source
    return out


@job(
    "signals.shadow_outcomes",
    "Forward returns for shadow allowed samples (1/3/5/10/20 sessions)",
    schedule_hint="Mon-Fri 16:15 CST, 16:45 CST (idempotent retry)",
)
def shadow_outcomes_job(ctx: JobContext) -> dict:
    from qp.signals import shadow

    with Session(ctx.engine) as session:
        out = shadow.collect(session, as_of=shadow.closed_through(now_cst()))
        session.commit()
    out["benchmark_warnings"] = [
        f"{attempt.get('source')}:{attempt.get('error')}"
        for attempt in out.get("benchmark_attempts") or []
        if attempt.get("error")
    ]
    out["ok"] = shadow.collection_ok(out)
    return out


@job(
    "signals.acceptance",
    "M4 live acceptance invariants for the latest decision day (replaces legacy compare)",
    schedule_hint="Mon-Fri 17:50 CST (after outcomes 16:10, index_close 16:30 and daily report 17:40)",
)
def acceptance_job(ctx: JobContext) -> dict:
    from qp.signals import acceptance

    today = now_cst().date()
    with Session(ctx.engine) as session:
        calendar = _daily_calendar_result(session, today)
        if calendar is not None:
            return {**calendar, "date": today.isoformat()}
        gate = _gate(ctx, "signals.outcomes", expected_date=today)
        blocked = _blocked(gate)
        if blocked:
            return blocked
        day = acceptance.latest_decision_date(session, today)
        if day is None:
            return {"ok": False, "reason": "no_runs", "upstream_gate": gate}
        out = acceptance.evaluate(session, day, today=today, evaluation_run_id=ctx.run_id)
    out["upstream_gate"] = gate
    out["ok"] = out["verdict"] != "FAIL"
    return out


@job(
    "signals.execution_digest",
    "Previous-day approved-signal digest; write files + shadow row, never POST",
    schedule_hint="manual only (digest timer removed 2026-11-13)",
)
def execution_digest_job(ctx: JobContext) -> dict:
    with Session(ctx.engine) as session:
        out = build_previous_day_digest(session, now=now_cst())
        session.commit()
    out["ok"] = bool(out.get("ok"))
    return out


def _attribution_pct(value: float | str | None) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value) * 100:+.2f}%"
    except (TypeError, ValueError):
        return "—"


def _attribution_pp(current: float | str | None, previous: float | str | None) -> str:
    if current is None or previous is None:
        return "—"
    try:
        return f"{(float(current) - float(previous)) * 100:+.2f}pp"
    except (TypeError, ValueError):
        return "—"


def _attribution_changes(data: dict, previous: dict) -> list[dict]:
    """Groups whose average excess worsened week over week (same bucket only)."""
    changes: list[dict] = []
    for dimension in data.get("group_by") or []:
        old = {group["bucket"]: group for group in (previous.get("groups") or {}).get(dimension) or []}
        for group in (data.get("groups") or {}).get(dimension) or []:
            prior = old.get(group["bucket"])
            if prior is None:
                continue
            current_excess = group.get("avg_excess_return")
            prior_excess = prior.get("avg_excess_return")
            if current_excess is None or prior_excess is None:
                continue
            delta = float(current_excess) - float(prior_excess)
            if delta >= -0.002:
                continue
            changes.append(
                {
                    "dimension": dimension,
                    "dimension_label": data["dimension_labels"][dimension],
                    "bucket": group["bucket"],
                    "n": group["n"],
                    "excess_current": current_excess,
                    "excess_previous": prior_excess,
                    "excess_delta": round(delta, 6),
                }
            )
    changes.sort(key=lambda item: item["excess_delta"])
    return changes[:3]


def _attribution_text(data: dict, previous: dict | None = None) -> str:
    from qp.signals import attribution

    pct = _attribution_pct
    sample = data["sample"]
    overall = data["overall"]
    eligible = data["eligible"]
    baseline = data.get("baseline")
    counterfactual = data.get("counterfactual")
    executable = data.get("executable")
    unclassified = data.get("unclassified")
    confirmed = data.get("confirmed")
    significance = data.get("significance") or {}

    def _block(label: str, block: dict) -> str:
        return (
            f"{label}：n={block['n']}，胜率 {pct(block['win_rate'])}，"
            f"平均净收益 {pct(block['avg_net_return'])}，平均超额 {pct(block['avg_excess_return'])}"
        )

    def _sig_line(label: str, block: dict | None) -> str | None:
        if not block or not block.get("n"):
            return None
        net = block.get("net") or {}
        excess = block.get("excess") or {}
        if net.get("ci_low") is None and excess.get("ci_low") is None:
            return f"{label}显著性：n={block.get('n')}，G={block.get('clusters')}，置信区间不可计算（样本/聚类不足）"
        pieces = []
        for metric_label, interval in (("平均净收益", net), ("平均超额", excess)):
            if interval.get("ci_low") is None:
                pieces.append(f"{metric_label} 置信区间不可计算")
                continue
            piece = (
                f"{metric_label} {pct(interval.get('avg'))}，95% CI "
                f"[{pct(interval.get('ci_low'))}, {pct(interval.get('ci_high'))}]"
            )
            if interval.get("crosses_zero"):
                piece += "；区间跨 0，不能判定为正"
            pieces.append(piece)
        text = f"{label}显著性：n={block.get('n')}，G={block.get('clusters')} 个入场日，" + "；".join(pieces)
        if block.get("insufficient"):
            text += "；样本/聚类不足"
        return text

    lines = [f"信号链绩效归因（{data['horizon']} 日） 截至 {data['as_of']}"]
    if data.get("freshness"):
        dates = attribution.freshness_text(data["freshness"])
        lines.append(dates if "latest_allowed_evaluation_date" in data["freshness"] else f"数据新鲜度：{dates}")
    lines.extend(
        [
            f"样本：成熟且成交 {sample['matured_filled']} 条，合格 {sample['eligible_matured']} 条",
            _block("总体（全样本，含基线/反事实/可执行，不可执行）", overall),
        ]
    )
    if baseline is not None:
        lines.append(_block("研究基线（未触发/数据失败，不可执行）", baseline))
    if counterfactual is not None:
        lines.append(_block("反事实（风控拦截，不可执行）", counterfactual))
    if executable is not None:
        lines.append(
            f"可执行（撮合未确认）：n={executable['n']}，胜率 {pct(executable['win_rate'])}，"
            f"平均记录收益 {pct(executable['avg_net_return'])}，"
            f"平均超额 {pct(executable['avg_excess_return'])}"
        )
    executable_sig = _sig_line("可执行", significance.get("executable"))
    if executable_sig:
        lines.append(executable_sig)
    lines.append(_block("合格（当前资格）", eligible))
    eligible_sig = _sig_line("合格", significance.get("eligible"))
    if eligible_sig:
        lines.append(eligible_sig)
    if unclassified is not None and unclassified["n"]:
        lines.append(_block("未归类（状态不完整）", unclassified))
    if confirmed is not None:
        lines.append("确认成交：未产出（撮合校验未完成，不能用获准记录代替）")
    if previous is not None:
        old_overall = previous.get("overall") or {}
        old_eligible = previous.get("eligible") or {}
        old_executable = previous.get("executable")
        lines.append(
            f"总体环比（截至 {previous.get('as_of')}）：胜率 "
            f"{pct(old_overall.get('win_rate'))} → {pct(overall.get('win_rate'))}"
            f"（{_attribution_pp(overall.get('win_rate'), old_overall.get('win_rate'))}）；平均超额 "
            f"{pct(old_overall.get('avg_excess_return'))} → {pct(overall.get('avg_excess_return'))}"
            f"（{_attribution_pp(overall.get('avg_excess_return'), old_overall.get('avg_excess_return'))}）"
        )
        lines.append(
            f"合格环比：胜率 {pct(old_eligible.get('win_rate'))} → {pct(eligible.get('win_rate'))}"
            f"（{_attribution_pp(eligible.get('win_rate'), old_eligible.get('win_rate'))}）；平均超额 "
            f"{pct(old_eligible.get('avg_excess_return'))} → {pct(eligible.get('avg_excess_return'))}"
            f"（{_attribution_pp(eligible.get('avg_excess_return'), old_eligible.get('avg_excess_return'))}）"
        )
        if executable is not None and old_executable is not None:
            lines.append(
                f"可执行环比：胜率 {pct(old_executable.get('win_rate'))} → {pct(executable.get('win_rate'))}"
                f"（{_attribution_pp(executable.get('win_rate'), old_executable.get('win_rate'))}）；平均超额 "
                f"{pct(old_executable.get('avg_excess_return'))} → {pct(executable.get('avg_excess_return'))}"
                f"（{_attribution_pp(executable.get('avg_excess_return'), old_executable.get('avg_excess_return'))}）"
            )
        changes = _attribution_changes(data, previous)
        if changes:
            lines.append(
                "恶化维度："
                + "；".join(
                    f"{item['dimension_label']}·{item['bucket']} 超额 "
                    f"{pct(item['excess_previous'])} → {pct(item['excess_current'])}"
                    f"（{_attribution_pp(item['excess_current'], item['excess_previous'])}）"
                    for item in changes
                )
            )
        else:
            lines.append("恶化维度：无（同分组超额均未下降超过 0.2pp 或样本不可比）")
    for warning in data.get("warnings") or []:
        lines.append(f"警告：{warning.get('message') or warning.get('code')}")
    for dimension in data.get("group_by") or []:
        groups = (data.get("groups") or {}).get(dimension) or []
        if not groups:
            lines.append(f"{data['dimension_labels'][dimension]}：无样本")
            continue
        parts = [
            f"{group['bucket']} n={group['n']} 胜率{pct(group['win_rate'])} 超额{pct(group['avg_excess_return'])}"
            for group in groups[:5]
        ]
        lines.append(f"{data['dimension_labels'][dimension]}：" + "；".join(parts))
    lines.append("只读归因，不是交易建议。")
    return "\n".join(lines)


def _weekly_outcome_collection(session: Session, *, start: dt.date, end: dt.date) -> dict:
    from qp.market.trading_calendar import list_open_days, weekday_gaps
    from qp.models.ops import JobRun
    from qp.signals.chain_base import CST

    start_at = dt.datetime.combine(start, dt.time.min, tzinfo=CST)
    end_at = dt.datetime.combine(end, dt.time.min, tzinfo=CST)
    last_day = end - dt.timedelta(days=1)
    expected = {day for day in list_open_days(session, start=start, end=last_day) if day.weekday() < 5}
    unknown = weekday_gaps(session, start=start - dt.timedelta(days=1), as_of=last_day)
    runs = session.execute(
        select(JobRun.started_at, JobRun.status).where(
            JobRun.job_name == "signals.outcomes",
            JobRun.trigger == "timer",
            JobRun.started_at >= start_at,
            JobRun.started_at < end_at,
            JobRun.finished_at < end_at,
            JobRun.status.in_(("succeeded", "failed", "blocked")),
        )
    ).all()
    succeeded = {started.astimezone(CST).date() for started, status in runs if status == "succeeded"} & expected
    failed = ({started.astimezone(CST).date() for started, _ in runs} & expected) - succeeded
    latest_success = max(succeeded, default=None)
    return {
        "expected_days": len(expected),
        "succeeded_days": len(succeeded),
        "failed_days": len(failed),
        "missing_days": len(expected - succeeded - failed),
        "unknown_calendar_days": len(unknown),
        "latest_success_date": latest_success.isoformat() if latest_success else None,
    }


def _weekly_briefing(session: Session, *, start: dt.date, end: dt.date) -> dict:
    from qp.signals import data_quality, weekly_risk_review

    quality = data_quality.review(session, as_of=end - dt.timedelta(days=1))
    events = quality["events"]
    return {
        "activity": weekly_risk_review.build(session, start=start, end=end),
        "issues": quality["issues"],
        "outcomes": {
            "events": events["matured_t20_events"],
            "avg_net_return": events["avg_net_return"],
            "avg_excess_return": events["avg_excess_return"],
            "win_rate": events["win_rate"],
        },
        "collection": {
            **_weekly_outcome_collection(session, start=start, end=end),
            "due": events["due_events"],
            "overdue": events["overdue_events"],
            "pending": events["pending_events"],
            "unverified": events["unverified_events"],
            "unresolved": events["unresolved_maturity_events"],
            "latest_exit_date": events["latest_exit_date"],
        },
    }


@job(
    "signals.attribution_weekly",
    "Weekly 20-session signal attribution summary (read-only; Telegram outbox)",
    schedule_hint="Mon 08:30 CST (qp-signals-attribution.timer)",
)
def attribution_weekly_job(ctx: JobContext) -> dict:
    from qp.jobs.builtin import enqueue
    from qp.signals import attribution

    today = now_cst().date()
    period_start = today - dt.timedelta(days=7)
    with Session(ctx.engine) as session:
        data = attribution.report(
            session,
            horizon=20,
            group_by=attribution.DIMENSIONS,
            end=today,
            as_of=today,
        )
        previous = attribution.report(
            session,
            horizon=20,
            group_by=attribution.DIMENSIONS,
            end=period_start,
            as_of=period_start,
        )
        changes = _attribution_changes(data, previous)
        text = _attribution_text(data, previous=previous)
        iso = today.isocalendar()
        week = f"{iso.year}-W{iso.week:02d}"
        payload = {
            "report_type": "attribution_weekly",
            "week": week,
            "as_of": today.isoformat(),
            "horizon": 20,
            "sample": data["sample"],
            "freshness": data["freshness"],
            "significance": data["significance"],
            "overall": data["overall"],
            "baseline": data["baseline"],
            "counterfactual": data["counterfactual"],
            "executable": data["executable"],
            "triggered": data["triggered"],
            "eligible": data["eligible"],
            "unclassified": data["unclassified"],
            "confirmed": data["confirmed"],
            "previous_as_of": previous["as_of"],
            "previous": {
                "overall": previous["overall"],
                "significance": previous["significance"],
                "baseline": previous["baseline"],
                "counterfactual": previous["counterfactual"],
                "executable": previous["executable"],
                "eligible": previous["eligible"],
                "sample": previous["sample"],
                "freshness": previous["freshness"],
            },
            "changes": changes,
            "warnings": data["warnings"],
            "text": text,
            "briefing": _weekly_briefing(session, start=period_start, end=today),
        }
        mode = "live" if get_settings().signals_notify_mode.strip().lower() == "live" else "shadow"
        inserted = enqueue(
            session,
            channel="telegram",
            recipient="signals" if mode == "live" else "shadow:signals-attribution",
            dedup_key=f"attribution-weekly:{week}",
            subject=f"信号链绩效归因 {week}",
            body=json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str),
            source_job_run_id=ctx.run_id,
            mode=mode,
        )
        session.commit()
    return {
        "ok": True,
        "week": week,
        "enqueued": inserted,
        "mode": mode,
        "sample": data["sample"],
        "freshness": data["freshness"],
    }
