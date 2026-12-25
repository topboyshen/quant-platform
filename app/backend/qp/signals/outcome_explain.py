"""Explain persisted settlement rows from their existing evidence (read-only).

The three settlement paths -- formal ``decision_outcome`` and the two shadow
paths ``shadow_outcome``/``rule_shadow_outcome`` -- already store entry/exit
dates, prices, fill status, a fill reason and a ``details`` JSON document.
This module does not recompute a return.  It projects those stored fields (and
the latest outcome job result, when present) into one explanation shape so a
result can answer:

* which price basis was used;
* which dates and prices were recorded for entry and exit;
* why a return was not computed, and whether a missing bar moved the window.

The report is read-only; it never updates an outcome row, a job result or the
calendar.
"""

from __future__ import annotations

import datetime as dt
import math
from collections import Counter
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from qp.models.ops import JobRun
from qp.models.signals import (
    DecisionOutcome,
    RuleShadowOutcome,
    RuleShadowSignal,
    ShadowOutcome,
    ShadowSignal,
    TargetDecision,
)
from qp.signals.entry_basis import page_entry_basis
from qp.signals.eod import now_cst
from qp.signals.return_convention import LEGACY_RETURN_CONVENTION, return_metrics
from qp.signals.return_roles import ROLE_LABELS, resolve_role

SOURCES: tuple[str, ...] = ("decision_outcome", "shadow_outcome", "rule_shadow_outcome")
SOURCE_LABELS = {
    "decision_outcome": "正式结算",
    "shadow_outcome": "影子结算（未过闸反事实）",
    "rule_shadow_outcome": "规则影子结算（qp-swing.v2）",
}
JOB_NAMES = {
    "decision_outcome": "signals.outcomes",
    "shadow_outcome": "signals.shadow_outcomes",
    "rule_shadow_outcome": "signals.rule_shadow_outcomes",
}
_ROLE_SOURCE = {"shadow_outcome": "shadow", "rule_shadow_outcome": "rule_shadow"}
DETAIL_LIMIT = 100

REASON_LABELS = {
    "computed": "已计算",
    "price_basis_conflict": "价格口径冲突",
    "missing_market_data": "缺行情",
    "missing_benchmark_data": "缺基准行情",
    "no_executable_liquidity": "无可成交流动性",
    "queue_uncertain": "排队不确定",
    "missing_reference_close": "缺参考收盘",
    "position_sizing": "不足一手",
    "incomplete_fill": "成交字段不完整",
    "unfilled": "未成交",
    "uncertain": "不确定",
    "unknown": "未知",
}
_MISSING_MARKET_REASONS = {
    "suspended_or_no_next_session_bar",
    "exit_bar_missing_or_suspended",
}
_MISSING_MARKET_PREFIXES = ("entry_bar_invalid:", "exit_bar_invalid:")
_LIQUIDITY_REASONS = {
    "limit_up_no_executable_liquidity",
    "limit_down_no_executable_liquidity",
}
_EVIDENCE_KEYS = (
    "price_basis",
    "price_basis_source",
    "price_basis_conflict",
    "decision_price_basis",
    "series_price_basis",
    "conflict_kind",
    "conflict_kinds",
    "reference_close",
    "reference_close_q",
    "compared_close",
    "compared_close_q",
    "compared_bar_date",
    "compared_bar_rule",
    "abs_diff",
    "observed_entry_open",
    "entry_open",
    "entry_fill",
    "exit_close",
    "exit_fill",
    "prior_close",
    "gap_return",
    "day_range_ratio",
    "queue_state",
    "daily_bar_cannot_confirm_fill",
    "exit_state",
    "position_retained",
    "unrealized_return",
    "shares",
    "fees_return",
    "slippage_return",
    "return_convention",
    "buy_amount",
    "buy_fee",
    "sell_amount",
    "sell_fee",
    "cash_after_buy",
    "final_equity",
    "gross_return_on_notional",
    "invested_fraction",
    "benchmark_gross_return",
    "benchmark_net_return",
    "excess_vs_gross_benchmark",
    "excess_vs_net_benchmark",
    "benchmark_entry_open",
    "benchmark_entry_fill",
    "benchmark_exit_close",
    "benchmark_exit_fill",
    "benchmark_shares",
    "mfe",
    "mae",
    "benchmark_code",
    "window_basis",
    "return_role",
    "executable",
)
_DIAGNOSTIC_KEYS = (
    "as_of",
    "window_basis",
    "skipped",
    "calendar_holes",
    "benchmark_ok",
    "benchmark_error",
    "benchmark_attempts",
    "data_gap_count",
    "data_gaps",
    "entry_conflicts",
    "entry_conflict_ids",
    "invalid_bar_count",
    "invalid_bars",
    "checked",
    "inserted",
    "not_mature",
    "waiting_data",
    "unfilled",
    "failed",
)


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _iso(value: dt.date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _price(value: Any) -> str:
    number = _num(value)
    return "—" if number is None else f"{number:.4f}"


def _basis_label(value: str) -> str:
    return {"raw": "raw", "uncertain": "不确定", "conflict": "冲突", "not_provided": "未提供"}.get(value, value)


def _window_label(value: str) -> str:
    return {"calendar": "交易日历", "benchmark_bars": "基准日线", "unknown": "未知"}.get(value, value)


def _reason_class(fill_status: str | None, fill_reason: str | None, net_return: float | None) -> str:
    reason = str(fill_reason or "")
    if fill_status == "filled" and net_return is not None and reason != "price_basis_conflict":
        return "computed"
    if reason == "price_basis_conflict":
        return "price_basis_conflict"
    if reason == "queue_uncertain":
        return "queue_uncertain"
    if reason in _LIQUIDITY_REASONS:
        return "no_executable_liquidity"
    if reason in _MISSING_MARKET_REASONS or reason.startswith(_MISSING_MARKET_PREFIXES):
        return "missing_market_data"
    if reason in {"benchmark_bar_missing", "benchmark_bar_invalid"}:
        return "missing_benchmark_data"
    if reason == "decision_reference_close_missing":
        return "missing_reference_close"
    if reason == "notional_below_one_board_lot":
        return "position_sizing"
    if fill_status == "filled":
        return "incomplete_fill"
    if fill_status == "unfilled":
        return "unfilled"
    if fill_status == "uncertain":
        return "uncertain"
    return "unknown"


def _evidence(details: dict[str, Any]) -> dict[str, Any]:
    return {key: details[key] for key in _EVIDENCE_KEYS if key in details}


def _summary(
    *,
    code: str | None,
    horizon_sessions: int | None,
    reason_class: str,
    fill_reason: str | None,
    price_basis: str,
    window_basis: str,
    entry_date: dt.date | None,
    exit_date: dt.date | None,
    entry_price: Any,
    exit_price: Any,
    details: dict[str, Any],
) -> str:
    name = code or "该结果"
    horizon = f"第 {horizon_sessions} 日" if horizon_sessions else "该期限"
    if reason_class == "computed":
        entry_open = details.get("entry_open")
        if entry_open is None:
            entry_open = entry_price
        exit_close = details.get("exit_close")
        if exit_close is None:
            exit_close = exit_price
        return (
            f"已计算：{name} {horizon}，入场 {_iso(entry_date) or '—'} 开盘 "
            f"{_price(entry_open)} / 成交 {_price(details.get('entry_fill'))}；"
            f"出场 {_iso(exit_date) or '—'} 收盘 {_price(exit_close)} / "
            f"成交 {_price(details.get('exit_fill'))}；价格口径 {_basis_label(price_basis)}，"
            f"窗口 {_window_label(window_basis)}。"
        )
    if reason_class == "price_basis_conflict":
        kinds = ",".join(details.get("conflict_kinds") or []) or "price_basis_conflict"
        return (
            f"未计算：价格口径冲突（{kinds}）；参考收盘 {_price(details.get('reference_close'))} "
            f"对决策日收盘 {_price(details.get('compared_close'))}；入场日 {_iso(entry_date) or '—'}。"
        )
    if window_basis == "calendar":
        shift_note = "窗口 交易日历，未顺延"
    elif window_basis == "benchmark_bars":
        shift_note = "窗口 基准日线（旧口径）"
    else:
        shift_note = "窗口 未知（旧行未记录，不能确认是否顺延）"
    if reason_class == "missing_market_data":
        return (
            f"未计算：缺行情（{fill_reason or 'missing_market_data'}）；{horizon}出场日期 "
            f"{_iso(exit_date) or '未记录'}；{shift_note}。"
        )
    if reason_class == "missing_benchmark_data":
        return f"未计算：缺基准行情（{fill_reason or 'missing_benchmark_data'}）；{shift_note}。"
    return (
        f"未计算：{fill_reason or reason_class}；入场日 {_iso(entry_date) or '—'}，"
        f"出场日 {_iso(exit_date) or '—'}；{shift_note}。"
    )


def explain_outcome(
    *,
    source: str,
    fill_status: str | None,
    fill_reason: str | None,
    entry_date: dt.date | None,
    exit_date: dt.date | None,
    entry_price: Any,
    exit_price: Any,
    gross_return: Any,
    net_return: Any,
    benchmark_return: Any,
    excess_return: Any,
    details: dict[str, Any] | None,
    horizon_sessions: int | None = None,
    code: str | None = None,
    decision_state: str | None = None,
    risk_action: str | None = None,
    return_convention: Any = None,
) -> dict[str, Any]:
    """Project one stored settlement row into a stable explanation object."""

    if source not in SOURCES:
        raise ValueError(f"unknown outcome source: {source}")
    data = dict(details or {})
    net = _num(net_return)
    price_basis = data.get("price_basis")
    if not isinstance(price_basis, str) or not price_basis:
        price_basis = "not_provided"
    computed = (
        fill_status == "filled"
        and net is not None
        and fill_reason != "price_basis_conflict"
        and price_basis != "conflict"
    )
    reason_class = _reason_class(fill_status, fill_reason, net)
    if reason_class == "computed" and price_basis == "conflict":
        reason_class = "price_basis_conflict"
    price_basis_source = data.get("price_basis_source")
    if not isinstance(price_basis_source, str) or not price_basis_source:
        price_basis_source = None
    window_basis = data.get("window_basis")
    if not isinstance(window_basis, str) or not window_basis:
        window_basis = "unknown"
    role = resolve_role(
        details=data,
        decision_state=decision_state,
        risk_action=risk_action,
        source=_ROLE_SOURCE.get(source),
    )
    why_not_computed = None
    if not computed:
        if reason_class == "price_basis_conflict":
            why_not_computed = "price_basis_conflict"
        elif reason_class == "incomplete_fill":
            why_not_computed = "net_return_missing"
        else:
            why_not_computed = str(fill_reason) if fill_reason else str(fill_status or "not_recorded")
    entry_open = data.get("entry_open")
    if entry_open is None:
        entry_open = data.get("observed_entry_open")
    convention = data.get("return_convention") or return_convention
    benchmark_gross = _num(data.get("benchmark_gross_return"))
    benchmark_net = _num(benchmark_return)
    if convention == LEGACY_RETURN_CONVENTION:
        # Legacy rows stored the benchmark gross return in benchmark_return under the
        # old convention; do not relabel that legacy value as a same-cost net benchmark.
        benchmark_gross = benchmark_net
        benchmark_net = None
    metrics = return_metrics(
        gross_return=_num(gross_return),
        net_return=net,
        benchmark_gross_return=benchmark_gross,
        benchmark_net_return=benchmark_net,
    )
    explanation = {
        "source": source,
        "computed": computed,
        "fill_status": fill_status,
        "fill_reason": fill_reason,
        "reason_class": reason_class,
        "reason_label": REASON_LABELS.get(reason_class, reason_class),
        "why_not_computed": why_not_computed,
        "price_basis": price_basis,
        "price_basis_source": price_basis_source,
        "window_basis": window_basis,
        "return_role": role,
        "return_role_label": ROLE_LABELS[role],
        "executable": role == "executable",
        "holding_period": {
            "horizon_sessions": horizon_sessions,
            "entry_date": _iso(entry_date),
            "exit_date": _iso(exit_date),
            "window_basis": window_basis,
            "shifted": False if window_basis == "calendar" else None,
            "exit_date_recorded": exit_date is not None,
        },
        "entry": {
            "date": _iso(entry_date),
            "price": _num(entry_price),
            "raw_open": _num(entry_open),
            "fill": _num(data.get("entry_fill")),
        },
        "exit": {
            "date": _iso(exit_date),
            "price": _num(exit_price),
            "raw_close": _num(data.get("exit_close")),
            "fill": _num(data.get("exit_fill")),
        },
        "returns": {
            "return_convention": convention,
            **metrics,
            "benchmark_return": _num(benchmark_return),
            "excess_return": _num(excess_return),
        },
        "evidence": _evidence(data),
    }
    explanation["summary"] = _summary(
        code=code,
        horizon_sessions=horizon_sessions,
        reason_class=reason_class,
        fill_reason=fill_reason,
        price_basis=price_basis,
        window_basis=window_basis,
        entry_date=entry_date,
        exit_date=exit_date,
        entry_price=entry_price,
        exit_price=exit_price,
        details=data,
    )
    return explanation


def explain_decision_outcome(
    outcome: DecisionOutcome, decision: TargetDecision, *, entry_basis: dict[str, Any] | None = None
) -> dict[str, Any]:
    result = explain_outcome(
        source="decision_outcome",
        fill_status=outcome.fill_status,
        fill_reason=outcome.fill_reason,
        entry_date=outcome.entry_date,
        exit_date=outcome.exit_date,
        entry_price=outcome.entry_price,
        exit_price=outcome.exit_price,
        gross_return=outcome.gross_return,
        net_return=outcome.net_return,
        benchmark_return=outcome.benchmark_return,
        excess_return=outcome.excess_return,
        return_convention=getattr(outcome, "return_convention", None),
        details=outcome.details,
        horizon_sessions=outcome.horizon_sessions,
        code=decision.code,
        decision_state=decision.decision_state,
        risk_action=decision.risk_action,
    )
    if entry_basis and entry_basis["status"] == "conflict":
        if result["executable"]:
            result.update(return_role="unknown", return_role_label=ROLE_LABELS["unknown"], executable=False)
        result["entry_basis"] = entry_basis
        result["summary"] = "各持有期入场记录冲突，收益仅供核对。" + result["summary"]
    return result


def explain_shadow_outcome(outcome: ShadowOutcome, signal: ShadowSignal) -> dict[str, Any]:
    return explain_outcome(
        source="shadow_outcome",
        fill_status=outcome.fill_status,
        fill_reason=outcome.fill_reason,
        entry_date=outcome.entry_date,
        exit_date=outcome.exit_date,
        entry_price=outcome.entry_price,
        exit_price=outcome.exit_price,
        gross_return=outcome.gross_return,
        net_return=outcome.net_return,
        benchmark_return=outcome.benchmark_return,
        excess_return=outcome.excess_return,
        return_convention=getattr(outcome, "return_convention", None),
        details=outcome.details,
        horizon_sessions=outcome.horizon_sessions,
        code=signal.code,
    )


def explain_rule_shadow_outcome(outcome: RuleShadowOutcome, signal: RuleShadowSignal) -> dict[str, Any]:
    return explain_outcome(
        source="rule_shadow_outcome",
        fill_status=outcome.fill_status,
        fill_reason=outcome.fill_reason,
        entry_date=outcome.entry_date,
        exit_date=outcome.exit_date,
        entry_price=outcome.entry_price,
        exit_price=outcome.exit_price,
        gross_return=outcome.gross_return,
        net_return=outcome.net_return,
        benchmark_return=outcome.benchmark_return,
        excess_return=outcome.excess_return,
        return_convention=getattr(outcome, "return_convention", None),
        details=outcome.details,
        horizon_sessions=outcome.horizon_sessions,
        code=signal.code,
    )


def _fetch_decision_rows(
    session: Session, *, decision_date: dt.date | None, code: str | None, limit: int
) -> list[dict[str, Any]]:
    stmt = (
        select(DecisionOutcome, TargetDecision)
        .join(TargetDecision, DecisionOutcome.decision_id == TargetDecision.id)
        .order_by(DecisionOutcome.id.desc())
        .limit(limit)
    )
    if decision_date is not None:
        stmt = stmt.where(TargetDecision.decision_date == decision_date)
    if code:
        stmt = stmt.where(TargetDecision.code == code)
    rows = session.execute(stmt).all()
    basis = page_entry_basis(session, (outcome for outcome, _ in rows))
    return [
        {
            "source": "decision_outcome",
            "row_id": outcome.id,
            "signal_id": decision.id,
            "code": decision.code,
            "name": decision.name,
            "decision_date": decision.decision_date.isoformat(),
            "horizon_sessions": outcome.horizon_sessions,
            "decision_state": decision.decision_state,
            "risk_action": decision.risk_action,
            "reference_close": _num(decision.reference_close),
            "explanation": explain_decision_outcome(outcome, decision, entry_basis=basis[decision.id]),
        }
        for outcome, decision in rows
    ]


def _fetch_shadow_rows(
    session: Session, *, decision_date: dt.date | None, code: str | None, limit: int
) -> list[dict[str, Any]]:
    from qp.signals.shadow import active_sample_ids

    stmt = (
        select(ShadowOutcome, ShadowSignal)
        .join(ShadowSignal, ShadowOutcome.shadow_id == ShadowSignal.id)
        .where(ShadowSignal.id.in_(active_sample_ids()))
        .order_by(ShadowOutcome.id.desc())
        .limit(limit)
    )
    if decision_date is not None:
        stmt = stmt.where(ShadowSignal.decision_date == decision_date)
    if code:
        stmt = stmt.where(ShadowSignal.code == code)
    return [
        {
            "source": "shadow_outcome",
            "row_id": outcome.id,
            "signal_id": signal.id,
            "code": signal.code,
            "name": signal.name,
            "decision_date": signal.decision_date.isoformat(),
            "horizon_sessions": outcome.horizon_sessions,
            "risk_level": signal.risk_level,
            "reason_code": signal.reason_code,
            "reference_close": _num(signal.reference_close),
            "explanation": explain_shadow_outcome(outcome, signal),
        }
        for outcome, signal in session.execute(stmt).all()
    ]


def _fetch_rule_rows(
    session: Session,
    *,
    decision_date: dt.date | None,
    code: str | None,
    limit: int,
    rule_version: str | None,
) -> list[dict[str, Any]]:
    stmt = (
        select(RuleShadowOutcome, RuleShadowSignal)
        .join(RuleShadowSignal, RuleShadowOutcome.signal_id == RuleShadowSignal.id)
        .order_by(RuleShadowOutcome.id.desc())
        .limit(limit)
    )
    if decision_date is not None:
        stmt = stmt.where(RuleShadowSignal.decision_date == decision_date)
    if code:
        stmt = stmt.where(RuleShadowSignal.code == code)
    if rule_version:
        stmt = stmt.where(RuleShadowSignal.rule_version == rule_version)
    return [
        {
            "source": "rule_shadow_outcome",
            "row_id": outcome.id,
            "signal_id": signal.id,
            "code": signal.code,
            "name": signal.name,
            "decision_date": signal.decision_date.isoformat(),
            "horizon_sessions": outcome.horizon_sessions,
            "rule_version": signal.rule_version,
            "signal_type": signal.signal_type,
            "risk_level": signal.risk_level,
            "reference_close": _num(signal.reference_close),
            "volume_ratio": _num(signal.volume_ratio),
            "explanation": explain_rule_shadow_outcome(outcome, signal),
        }
        for outcome, signal in session.execute(stmt).all()
    ]


def _latest_job_diagnostics(session: Session, source: str, decision_date: dt.date | None) -> dict[str, Any]:
    job_name = JOB_NAMES[source]
    runs = list(
        session.scalars(select(JobRun).where(JobRun.job_name == job_name).order_by(JobRun.started_at.desc()).limit(200))
    )
    selected: JobRun | None = None
    for run in runs:
        result = dict(run.result or {})
        as_of = str(result.get("as_of") or "")[:10]
        if decision_date is None or as_of == decision_date.isoformat():
            selected = run
            break
    if selected is None:
        return {
            "available": False,
            "job_name": job_name,
            "reason": "no_job_run_for_date" if decision_date else "no_job_run",
        }
    result = dict(selected.result or {})
    view = {key: result.get(key) for key in _DIAGNOSTIC_KEYS if key in result}
    view.update(
        {
            "available": True,
            "job_name": job_name,
            "job_run_id": selected.id,
            "status": selected.status,
            "started_at": selected.started_at.isoformat() if selected.started_at else None,
        }
    )
    return view


def _counts(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    reason_counts = Counter(row["explanation"]["reason_class"] for row in rows)
    computed = sum(1 for row in rows if row["explanation"]["computed"])
    return {
        "total": len(rows),
        "computed": computed,
        "not_computed": len(rows) - computed,
        "by_reason_class": dict(sorted(reason_counts.items())),
    }


def _warnings(source: str, rows: Sequence[dict[str, Any]], diagnostics: dict[str, Any]) -> list[dict[str, Any]]:
    warnings: list[dict[str, Any]] = []
    diagnostics_disabled = diagnostics.get("reason") == "disabled"
    if not rows and not diagnostics_disabled and diagnostics.get("available"):
        skipped = diagnostics.get("skipped")
        if skipped:
            warnings.append(
                {
                    "code": "no_rows_job_skipped",
                    "source": source,
                    "message": f"{SOURCE_LABELS[source]}没有结果行；最近 job 跳过原因：{skipped}",
                }
            )
    if not rows and not diagnostics_disabled and not diagnostics.get("available"):
        warnings.append(
            {
                "code": "no_rows_no_job_run",
                "source": source,
                "message": f"{SOURCE_LABELS[source]}没有结果行，也没有找到同日的 outcome job 运行记录。",
            }
        )
    unknown_window = sum(1 for row in rows if row["explanation"]["window_basis"] == "unknown")
    if unknown_window:
        warnings.append(
            {
                "code": "legacy_window_basis_unknown",
                "source": source,
                "count": unknown_window,
                "message": f"{unknown_window} 条旧结果没有 window_basis，无法仅凭结果行判断窗口口径。",
            }
        )
    no_basis = sum(
        1 for row in rows if row["explanation"]["computed"] and row["explanation"]["price_basis"] == "not_provided"
    )
    if no_basis:
        warnings.append(
            {
                "code": "computed_without_price_basis",
                "source": source,
                "count": no_basis,
                "message": f"{no_basis} 条已计算结果没有记录价格口径，保留为未提供，不能推断为 raw。",
            }
        )
    return warnings


def report(
    session: Session,
    *,
    decision_date: dt.date | None = None,
    code: str | None = None,
    sources: Sequence[str] = SOURCES,
    limit: int = 200,
    rule_version: str | None = None,
    include_job_diagnostics: bool = True,
) -> dict[str, Any]:
    """Build a read-only explanation report for formal and both shadow settlements."""

    if isinstance(sources, str):
        sources = tuple(part.strip() for part in sources.split(",") if part.strip())
    selected = [source for source in sources if source in SOURCES]
    unknown = sorted(set(sources) - set(SOURCES))
    if unknown:
        raise ValueError(f"unknown outcome source(s): {', '.join(unknown)}")
    if not selected:
        raise ValueError("at least one outcome source is required")
    if limit < 1 or limit > 1000:
        raise ValueError("limit must be between 1 and 1000")
    blocks: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for source in selected:
        if source == "decision_outcome":
            rows = _fetch_decision_rows(session, decision_date=decision_date, code=code, limit=limit)
        elif source == "shadow_outcome":
            rows = _fetch_shadow_rows(session, decision_date=decision_date, code=code, limit=limit)
        else:
            rows = _fetch_rule_rows(
                session,
                decision_date=decision_date,
                code=code,
                limit=limit,
                rule_version=rule_version,
            )
        diagnostics = (
            _latest_job_diagnostics(session, source, decision_date)
            if include_job_diagnostics
            else {"available": False, "job_name": JOB_NAMES[source], "reason": "disabled"}
        )
        blocks.append(
            {
                "source": source,
                "label": SOURCE_LABELS[source],
                "counts": _counts(rows),
                "diagnostics": diagnostics,
                "rows": rows,
            }
        )
        warnings.extend(_warnings(source, rows, diagnostics))
    totals: Counter[str] = Counter()
    reason_totals: Counter[str] = Counter()
    for block in blocks:
        totals["rows"] += block["counts"]["total"]
        totals["computed"] += block["counts"]["computed"]
        totals["not_computed"] += block["counts"]["not_computed"]
        reason_totals.update(block["counts"]["by_reason_class"])
    return {
        "schema_version": 1,
        "read_only": True,
        "generated_at": now_cst().isoformat(timespec="seconds"),
        "filters": {
            "decision_date": decision_date.isoformat() if decision_date else None,
            "code": code,
            "sources": selected,
            "limit": limit,
            "rule_version": rule_version,
            "include_job_diagnostics": include_job_diagnostics,
        },
        "totals": {
            "rows": totals["rows"],
            "computed": totals["computed"],
            "not_computed": totals["not_computed"],
            "by_reason_class": dict(sorted(reason_totals.items())),
        },
        "sources": blocks,
        "warnings": warnings,
    }


def markdown(data: dict[str, Any]) -> str:
    """Compact operator view; the JSON report remains the source of truth."""

    filters = data["filters"]
    title_date = filters["decision_date"] or "最新"
    lines = [
        f"# 收益结果解释（{title_date}）",
        "",
        f"- 只读：{data['read_only']}；结果行 {data['totals']['rows']}，"
        f"已计算 {data['totals']['computed']}，未计算 {data['totals']['not_computed']}",
    ]
    if filters.get("code"):
        lines.append(f"- 代码过滤：{filters['code']}")
    for warning in data["warnings"]:
        lines.append(f"- 注意：{warning['message']}")
    for block in data["sources"]:
        lines.extend(["", f"## {block['label']}（`{block['source']}`）"])
        diag = block["diagnostics"]
        if diag.get("available"):
            lines.append(
                f"- job：`{diag['job_name']}` #{diag.get('job_run_id')} {diag.get('status')}；"
                f"as_of={diag.get('as_of')}；window_basis={diag.get('window_basis')}；"
                f"data_gaps={diag.get('data_gap_count')}；skipped={diag.get('skipped')}"
            )
        elif diag.get("reason") == "disabled":
            lines.append("- job：已禁用诊断读取")
        else:
            lines.append(f"- job：无匹配运行（{diag.get('reason')}）")
        if not block["rows"]:
            lines.append("- 无结果行")
            continue
        lines.append("")
        lines.append("| 日期 | 代码 | 期限 | 状态 | 计算 | 价格口径 | 入场 | 出场 | 原因 |")
        lines.append("|---|---|---|---|---|---|---|---|---|")
        for row in block["rows"]:
            exp = row["explanation"]
            entry = exp["entry"]
            exit_ = exp["exit"]
            lines.append(
                "| {date} | {code} | {horizon} | {status} | {computed} | {basis} | {entry} | {exit} | {why} |".format(
                    date=row["decision_date"],
                    code=row["code"],
                    horizon=row["horizon_sessions"],
                    status=exp["fill_status"],
                    computed="是" if exp["computed"] else "否",
                    basis=exp["price_basis"],
                    entry=f"{entry['date'] or '—'} @ {_price(entry['price'])}",
                    exit=f"{exit_['date'] or '—'} @ {_price(exit_['price'])}",
                    why=("已计算" if exp["computed"] else f"{exp['reason_label']}（{exp['why_not_computed']}）"),
                )
            )
    return "\n".join(lines) + "\n"
