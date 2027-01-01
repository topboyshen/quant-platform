"""Read-only signal pipeline health rules for operations alerting.

The rules are evaluated by ``ops.healthcheck`` through ``qp.jobs.alert_rules``.
This module never writes business tables; it only returns alert descriptors for
the existing ``notify.outbox`` path.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from sqlalchemy import String, cast, func, select
from sqlalchemy.orm import Session

from qp.models.market import TradingDay
from qp.models.ops import JobRun
from qp.models.signals import DecisionOutcome, EodRun, RiskSnapshot, TargetDecision

CST = dt.timezone(dt.timedelta(hours=8))
MACRO_FIELDS = frozenset({"vix", "us_10y", "crude_oil"})
NO_ALLOWED_DAYS = 30
NO_TRIGGER_DAYS = 30
OUTCOME_STALE_DAYS = 14


@dataclass(frozen=True)
class PipelineAlert:
    key: str
    subject: str
    body: str
    bucket: str = "day"  # hour|day|week|once


def _today(now: dt.datetime) -> dt.date:
    return now.astimezone(CST).date()


def _days_since(day: dt.date, today: dt.date) -> int:
    return (today - day).days


def evaluate(session: Session, *, now: dt.datetime) -> list[PipelineAlert]:
    """Return the current pipeline alerts without writing anything."""
    today = _today(now)
    alerts: list[PipelineAlert] = []

    snapshot = session.scalars(
        select(RiskSnapshot).order_by(RiskSnapshot.decision_at.desc(), RiskSnapshot.id.desc()).limit(1)
    ).first()
    if snapshot is not None and MACRO_FIELDS <= set(snapshot.missing_fields or []):
        alerts.append(
            PipelineAlert(
                key="signal_macro_unavailable",
                subject="宏观风控数据全缺（非市场风险）",
                body=(
                    f"最新风控快照 {snapshot.decision_at.isoformat()} level={snapshot.level} "
                    f"missing={','.join(sorted(MACRO_FIELDS))}；这是输入缺失，不是市场 warning；"
                    "fail-closed 会拦截全部入场信号。"
                ),
            )
        )

    # Holiday skips and legacy formal evaluations of confirmed closed sessions
    # provide no acceptance evidence. Keep older real failures visible through a holiday.
    closed_day_evaluation = (
        select(TradingDay.date)
        .where(
            TradingDay.origin == "qp",
            TradingDay.is_open.is_(False),
            cast(TradingDay.date, String) == JobRun.result["date"].astext,
            JobRun.result.contains({"formal_evaluation": True}),
        )
        .correlate(JobRun)
        .exists()
    )
    acceptance = session.scalar(
        select(JobRun)
        .where(
            JobRun.job_name == "signals.acceptance",
            JobRun.result["skipped"].astext.is_distinct_from("non_trading_day"),
            ~closed_day_evaluation,
        )
        .order_by(JobRun.id.desc())
        .limit(1)
    )
    if acceptance is not None and acceptance.status == "failed":
        result = acceptance.result if isinstance(acceptance.result, dict) else {}
        failed = [c for c in result.get("checks") or [] if isinstance(c, dict) and c.get("status") != "PASS"]
        detail = "; ".join(f"{c.get('id')}={c.get('status')}: {c.get('detail')}" for c in failed[:3]) or (
            acceptance.error or ""
        )
        alerts.append(
            PipelineAlert(
                key="signal_acceptance_failed",
                subject="信号验收失败",
                body=f"signals.acceptance run {acceptance.id} failed: {detail}"[:500],
            )
        )

    live_allowed_filter = (
        EodRun.legacy_run_id.is_(None),
        EodRun.status == "success",
        TargetDecision.decision_state == "allowed",
        TargetDecision.raw_trigger_count > 0,
    )
    first_allowed = session.execute(
        select(TargetDecision.decision_date, TargetDecision.code)
        .join(EodRun, EodRun.run_id == TargetDecision.run_id)
        .where(*live_allowed_filter)
        .order_by(TargetDecision.decision_date, TargetDecision.id)
        .limit(1)
    ).first()
    if first_allowed is not None:
        live_allowed_count = (
            session.scalar(
                select(func.count())
                .select_from(TargetDecision)
                .join(EodRun, EodRun.run_id == TargetDecision.run_id)
                .where(*live_allowed_filter)
            )
            or 0
        )
        alerts.append(
            PipelineAlert(
                key="signal_first_allowed",
                subject="信号管道出现首个 live allowed",
                body=(
                    f"首个 live allowed 决策 {first_allowed.decision_date.isoformat()} "
                    f"{first_allowed.code}；当前累计 {live_allowed_count} 条。"
                    "可以开始观察 E3 负贡献信号样本。"
                ),
                bucket="once",
            )
        )

    last_decision = session.scalar(select(func.max(TargetDecision.decision_date)))
    last_allowed = session.scalar(
        select(func.max(TargetDecision.decision_date)).where(TargetDecision.decision_state == "allowed")
    )
    if last_decision is not None and (last_allowed is None or _days_since(last_allowed, today) >= NO_ALLOWED_DAYS):
        last_text = last_allowed.isoformat() if last_allowed else "无"
        days_text = f"{_days_since(last_allowed, today)} 天" if last_allowed else "从未"
        alerts.append(
            PipelineAlert(
                key="signal_no_allowed",
                subject="信号管道长期无 allowed",
                body=(
                    f"最近 allowed 决策 {last_text}（{days_text}）；最近决策日 {last_decision.isoformat()}。"
                    "请检查宏观风控、信号规则和 allowed 链路。"
                ),
                bucket="week",
            )
        )

    last_trigger = session.scalar(
        select(func.max(TargetDecision.decision_date)).where(TargetDecision.raw_trigger_count > 0)
    )
    if last_decision is not None and (last_trigger is None or _days_since(last_trigger, today) >= NO_TRIGGER_DAYS):
        last_text = last_trigger.isoformat() if last_trigger else "无"
        days_text = f"{_days_since(last_trigger, today)} 天" if last_trigger else "从未"
        alerts.append(
            PipelineAlert(
                key="signal_no_trigger",
                subject="信号管道长期无触发",
                body=(
                    f"最近触发决策 {last_text}（{days_text}）；最近决策日 {last_decision.isoformat()}。"
                    "请检查周线 MACD 规则、行情数据和交易日历。"
                ),
                bucket="week",
            )
        )

    last_entry = session.scalar(select(func.max(DecisionOutcome.entry_date)))
    if last_entry is not None and _days_since(last_entry, today) >= OUTCOME_STALE_DAYS:
        alerts.append(
            PipelineAlert(
                key="signal_outcomes_stale",
                subject="信号结果长期未更新",
                body=(
                    f"最近 outcome 入场日 {last_entry.isoformat()}（{_days_since(last_entry, today)} 天前）；"
                    "记录链只采集 allowed 决策，请确认结果采集和 allowed 链路。"
                ),
                bucket="week",
            )
        )
    return alerts
