"""Formal, read-only go-live gate for the swing signal strategy.

The gate only uses live qp decisions (``eod_run.legacy_run_id IS NULL``), only
``decision_state=allowed`` decisions, and only matured T+20 filled outcomes.
Daily repetitions of one weekly signal are collapsed to one event keyed by
``(code, signal_type, signal detail.data_date)``; the earliest allowed decision
for the event supplies its T+20 outcome. Passing the gate does not enable live
trading by itself; it is evidence for a separate, manual execution decision.
"""

from __future__ import annotations

import datetime as dt
import statistics
from collections.abc import Mapping
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from qp.models.ops import JobRun
from qp.models.signals import DecisionOutcome, EodRun, RiskSnapshot, TargetDecision

CST = dt.timezone(dt.timedelta(hours=8))
MACRO_FIELDS = frozenset({"vix", "us_10y", "crude_oil"})
HORIZON = 20
MIN_MATURED_T20_EVENTS = 30
MIN_T20_AVG_EXCESS = 0.0
MIN_T20_MEDIAN_EXCESS = 0.0
MIN_T20_WIN_RATE = 0.5
MAX_OUTCOME_STALE_DAYS = 14


def _check(check_id: str, status: str, detail: str, **metrics: Any) -> dict[str, Any]:
    return {"id": check_id, "status": status, "detail": detail, "metrics": metrics}


def _event_keys(row: Any) -> set[tuple[str, str, str]]:
    """Collapse daily decisions to unique signal events."""
    keys: set[tuple[str, str, str]] = set()
    raw = row.raw_signals or []
    if isinstance(raw, list):
        for signal in raw:
            if not isinstance(signal, dict):
                continue
            signal_type = str(signal.get("signal_type") or "unknown")
            detail = signal.get("detail") if isinstance(signal.get("detail"), dict) else {}
            data_date = detail.get("data_date") or signal.get("data_date")
            keys.add((str(row.code), signal_type, str(data_date or row.decision_date.isoformat())))
    if not keys:
        keys.add((str(row.code), "unknown", row.decision_date.isoformat()))
    return keys


def _stats(event_rows: Mapping[tuple[str, str, str], dict[str, Any]]) -> dict[str, Any]:
    values = list(event_rows.values())
    net = [float(item["net_return"]) for item in values]
    excess = [float(item["excess_return"]) for item in values]
    entries = [item["entry_date"] for item in values if item["entry_date"] is not None]
    return {
        "matured_t20_events": len(values),
        "avg_net_return": statistics.mean(net) if net else None,
        "median_net_return": statistics.median(net) if net else None,
        "avg_excess_return": statistics.mean(excess) if excess else None,
        "median_excess_return": statistics.median(excess) if excess else None,
        "win_rate": (sum(1 for value in net if value > 0) / len(net)) if net else None,
        "latest_entry_date": max(entries).isoformat() if entries else None,
    }


def evaluate(session: Session, *, as_of: dt.date | None = None) -> dict[str, Any]:
    """Evaluate the gate; read-only and deterministic for a given as_of date."""
    today = as_of or dt.date.today()
    checks: list[dict[str, Any]] = []

    live_run = session.scalars(
        select(EodRun)
        .where(EodRun.legacy_run_id.is_(None))
        .order_by(EodRun.decision_date.desc(), EodRun.attempt_no.desc(), EodRun.run_id.desc())
        .limit(1)
    ).first()
    if live_run is None:
        checks.append(_check("G1_eod_healthy", "FAIL", "没有 live EOD 运行"))
    else:
        ok = live_run.status == "success" and int(live_run.failed_count or 0) == 0 and live_run.finished_at is not None
        checks.append(
            _check(
                "G1_eod_healthy",
                "PASS" if ok else "FAIL",
                f"最新 live EOD {live_run.decision_date} attempt {live_run.attempt_no}: "
                f"status={live_run.status}, failed={live_run.failed_count}, finished={live_run.finished_at is not None}",
                decision_date=live_run.decision_date.isoformat(),
                run_status=live_run.status,
                failed_count=int(live_run.failed_count or 0),
            )
        )

    acceptance = session.scalars(
        select(JobRun).where(JobRun.job_name == "signals.acceptance").order_by(JobRun.id.desc()).limit(1)
    ).first()
    acceptance_ok = (
        acceptance is not None
        and acceptance.status == "succeeded"
        and not (isinstance(acceptance.result, dict) and acceptance.result.get("ok") is False)
    )
    checks.append(
        _check(
            "G2_acceptance",
            "PASS" if acceptance_ok else "FAIL",
            "最新 signals.acceptance 成功"
            if acceptance_ok
            else f"最新 signals.acceptance: {getattr(acceptance, 'status', 'missing')}",
            run_id=getattr(acceptance, "id", None),
            acceptance_status=getattr(acceptance, "status", None),
        )
    )

    snapshot = session.scalars(
        select(RiskSnapshot).order_by(RiskSnapshot.decision_at.desc(), RiskSnapshot.id.desc()).limit(1)
    ).first()
    macro_missing = list(snapshot.missing_fields or []) if snapshot is not None else sorted(MACRO_FIELDS)
    macro_ok = snapshot is not None and not (MACRO_FIELDS <= set(macro_missing))
    checks.append(
        _check(
            "G3_macro_data",
            "PASS" if macro_ok else "FAIL",
            "最新风控快照宏观字段完整" if macro_ok else f"最新风控快照缺失: {','.join(macro_missing)}",
            level=getattr(snapshot, "level", None),
            missing_fields=macro_missing,
        )
    )

    live_rows = list(
        session.execute(
            select(TargetDecision)
            .join(EodRun, EodRun.run_id == TargetDecision.run_id)
            .where(
                EodRun.legacy_run_id.is_(None),
                EodRun.status == "success",
                TargetDecision.decision_state == "allowed",
                TargetDecision.raw_trigger_count > 0,
            )
            .order_by(TargetDecision.decision_date, TargetDecision.id)
        ).scalars()
    )
    live_event_keys: set[tuple[str, str, str]] = set()
    for row in live_rows:
        live_event_keys.update(_event_keys(row))
    latest_allowed = max((row.decision_date for row in live_rows), default=None)

    matured_rows = session.execute(
        select(TargetDecision, DecisionOutcome)
        .join(EodRun, EodRun.run_id == TargetDecision.run_id)
        .join(DecisionOutcome, DecisionOutcome.decision_id == TargetDecision.id)
        .where(
            EodRun.legacy_run_id.is_(None),
            EodRun.status == "success",
            TargetDecision.decision_state == "allowed",
            TargetDecision.raw_trigger_count > 0,
            DecisionOutcome.horizon_sessions == HORIZON,
            DecisionOutcome.fill_status == "filled",
            DecisionOutcome.net_return.is_not(None),
            DecisionOutcome.excess_return.is_not(None),
        )
        .order_by(TargetDecision.decision_date, TargetDecision.id)
    ).all()
    event_rows: dict[tuple[str, str, str], dict[str, Any]] = {}
    for decision, outcome in matured_rows:
        for key in _event_keys(decision):
            event_rows.setdefault(
                key,
                {
                    "decision_date": decision.decision_date,
                    "net_return": outcome.net_return,
                    "excess_return": outcome.excess_return,
                    "entry_date": outcome.entry_date,
                },
            )
    stats = _stats(event_rows)

    if latest_allowed is None:
        freshness_ok = False
        freshness_detail = "没有 live allowed 决策"
    elif stats["latest_entry_date"] is None:
        freshness_ok = False
        freshness_detail = "live allowed 决策尚无成熟的 T+20 结果"
    else:
        stale_days = (today - dt.date.fromisoformat(stats["latest_entry_date"])).days
        freshness_ok = stale_days <= MAX_OUTCOME_STALE_DAYS
        freshness_detail = (
            f"最近 T+20 入场 {stats['latest_entry_date']}（{stale_days} 天前）；阈值 {MAX_OUTCOME_STALE_DAYS} 天"
        )
    checks.append(
        _check(
            "G4_outcome_freshness",
            "PASS" if freshness_ok else "FAIL",
            freshness_detail,
            latest_entry_date=stats["latest_entry_date"],
        )
    )

    checks.append(
        _check(
            "G5_matured_t20_events",
            "PASS" if stats["matured_t20_events"] >= MIN_MATURED_T20_EVENTS else "FAIL",
            f"成熟 T+20 唯一事件 {stats['matured_t20_events']} / 阈值 {MIN_MATURED_T20_EVENTS}",
            actual=stats["matured_t20_events"],
            required=MIN_MATURED_T20_EVENTS,
        )
    )

    for check_id, label, actual, required in (
        ("G6_t20_avg_excess", "T+20 平均超额", stats["avg_excess_return"], MIN_T20_AVG_EXCESS),
        ("G7_t20_median_excess", "T+20 中位超额", stats["median_excess_return"], MIN_T20_MEDIAN_EXCESS),
        ("G8_t20_win_rate", "T+20 胜率", stats["win_rate"], MIN_T20_WIN_RATE),
    ):
        ok = (
            actual is not None and actual > required
            if check_id != "G8_t20_win_rate"
            else (actual is not None and actual >= required)
        )
        checks.append(
            _check(
                check_id,
                "PASS" if ok else "FAIL",
                f"{label} {actual if actual is not None else '—'} / 阈值 {required}",
                actual=actual,
                required=required,
            )
        )

    blocking = [check["id"] for check in checks if check["status"] != "PASS"]
    return {
        "verdict": "PASS" if not blocking else "FAIL",
        "as_of": today.isoformat(),
        "horizon": HORIZON,
        "thresholds": {
            "min_matured_t20_events": MIN_MATURED_T20_EVENTS,
            "min_t20_avg_excess": MIN_T20_AVG_EXCESS,
            "min_t20_median_excess": MIN_T20_MEDIAN_EXCESS,
            "min_t20_win_rate": MIN_T20_WIN_RATE,
            "max_outcome_stale_days": MAX_OUTCOME_STALE_DAYS,
        },
        "definitions": {
            "scope": "仅 live EOD（legacy_run_id IS NULL）且 decision_state=allowed、raw_trigger_count>0 的决策",
            "event": "同一 (code, signal_type, detail.data_date) 的多次日度决策合并为一个事件；取该事件最早一笔已成交的 T+20 结果",
            "outcome": "T+20、fill_status=filled、净收益/超额非空；不含未成交或未到期",
            "pass": "所有检查 PASS 才为 PASS；PASS 不等于自动开启实盘",
        },
        "sample": {
            "live_allowed_decisions": len(live_rows),
            "live_allowed_events": len(live_event_keys),
            "pending_events": max(0, len(live_event_keys) - stats["matured_t20_events"]),
            "latest_allowed_date": latest_allowed.isoformat() if latest_allowed else None,
            **stats,
        },
        "checks": checks,
        "blocking": blocking,
    }


def _pct(value: Any) -> str:
    return "—" if value is None else f"{float(value) * 100:.2f}%"


def markdown(data: Mapping[str, Any]) -> str:
    """Operator-facing rendering of the gate result."""
    sample = data["sample"]
    lines = [
        f"# 信号策略上线门禁（{data['horizon']} 日）",
        "",
        f"- 截至：{data['as_of']}",
        f"- 结论：**{data['verdict']}**",
        f"- 样本：live allowed 决策 {sample['live_allowed_decisions']}，"
        f"唯一事件 {sample['live_allowed_events']}，成熟 T+20 {sample['matured_t20_events']}，"
        f"待成熟 {sample['pending_events']}",
        f"- 绩效：平均净收益 {_pct(sample['avg_net_return'])}，"
        f"中位净收益 {_pct(sample['median_net_return'])}，"
        f"平均超额 {_pct(sample['avg_excess_return'])}，"
        f"中位超额 {_pct(sample['median_excess_return'])}，"
        f"胜率 {_pct(sample['win_rate'])}",
        f"- 最近 allowed：{sample['latest_allowed_date'] or '—'}；最近 T+20 入场：{sample['latest_entry_date'] or '—'}",
        "",
        "| 检查 | 状态 | 说明 |",
        "|---|---|---|",
    ]
    for check in data["checks"]:
        lines.append(f"| {check['id']} | {check['status']} | {check['detail']} |")
    lines.extend(["", "只读门禁；PASS 不等于自动开启实盘。"])
    return "\n".join(lines) + "\n"
