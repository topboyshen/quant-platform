"""Human-readable Telegram text for outbox rows.

Shadow rows keep their machine-readable JSON body for C7/C10 comparison.  Live delivery
renders the stable fields a person needs; unknown payloads fall back to subject + body.
"""

from __future__ import annotations

import json

from qp.models.notify import Outbox

MAX_TEXT = 3900  # Telegram hard limit is 4096; leave room for the header.
_WEEKLY_RUN_CHECKS = {
    "G1_eod_healthy": "收盘任务",
    "G2_acceptance": "日终验收",
    "G3_macro_data": "宏观数据",
}
_WEEKLY_BLOCK_REASONS = {
    "vix": "波动指数（VIX）高于上限",
    "macro_missing": "宏观数据不足",
    "growth_risk": "成长类标的受宏观风控限制",
    "other": "其他风控原因",
}


def _clip(text: str) -> str:
    text = text.strip()
    if len(text) <= MAX_TEXT:
        return text
    return text[: MAX_TEXT - 1] + "…"


def _number(value, decimals: int = 2, signed: bool = False) -> str | None:
    """Compact thousands-separated number; ``None`` and junk are omitted."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number == 0:
        number = 0.0  # drop the sign of -0.0
    text = f"{('+' if signed and number > 0 else '')}{number:,.{decimals}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _macro_detail(payload: dict) -> str | None:
    """成交额 / 两融 / 涨跌停 detail for the daily card; partial data is fine."""
    macro = payload.get("macro")
    if not isinstance(macro, dict):
        return None
    parts: list[str] = []
    total = _number(macro.get("total_amount"))
    if total:
        parts.append(f"成交额 {total} 亿")
    balance = _number(macro.get("margin_balance"))
    if balance:
        growth = _number(macro.get("margin_growth_pct"), signed=True)
        parts.append(f"两融余额 {balance} 亿" + (f"（{growth}%）" if growth else ""))
    up, down = macro.get("limit_up"), macro.get("limit_down")
    if up is not None or down is not None:
        parts.append(
            "涨停 " + (str(up) if up is not None else "—") + " / 跌停 " + (str(down) if down is not None else "—")
        )
    return "；".join(parts) or None


def _daily(payload: dict, subject: str | None) -> str:
    day = payload.get("trade_date") or ""
    lines = [f"【qp】{subject or f'EOD 日报 {day}'}", ""]
    terminal_ok = bool(payload.get("terminal_ok"))
    reason = str(payload.get("terminal_reason") or "")
    lines.append("终态：" + ("正常" if terminal_ok else "异常") + (f"（{reason}）" if reason else ""))
    reading = payload.get("reading") or {}
    market = payload.get("market") or {}
    if market.get("text"):
        lines.append("市场：" + str(market["text"]))
    if reading.get("market_data"):
        lines.append(str(reading["market_data"]))
    macro_text = payload.get("macro_text") or reading.get("macro")
    if macro_text:
        lines.append(str(macro_text) if str(macro_text).startswith("宏观") else "宏观：" + str(macro_text))
        detail = _macro_detail(payload)
        if detail:
            lines.append(f"宏观明细：{detail}")
    risk_text = payload.get("risk_text") or reading.get("risk")
    if risk_text:
        lines.append(str(risk_text))
    funnel = payload.get("funnel") or reading.get("funnel")
    if funnel:
        lines.append(str(funnel))
    else:
        for key in ("signals",):
            value = reading.get(key)
            if value:
                lines.append(str(value))
    if reading.get("research_eligibility"):
        lines.append(str(reading["research_eligibility"]))
    signals = payload.get("today_trend_signals")
    if signals is not None:
        lines.append(f"当日趋势信号：{signals} 条")
    shadow = payload.get("etf_shadow")
    if isinstance(shadow, dict):
        lines.extend([""] + _shadow_lines(shadow))
    conclusion = payload.get("conclusion")
    if conclusion:
        lines.extend(["", f"结论：{conclusion}"])
    return "\n".join(lines)


def _failure(payload: dict, subject: str | None) -> str:
    day = payload.get("trade_date") or ""
    lines = [f"【qp】{subject or f'Swing EOD 审计异常 {day}'}", ""]
    reason = payload.get("terminal_reason") or payload.get("reason") or "unknown"
    lines.append(f"原因：{reason}")
    message = payload.get("message")
    if message:
        lines.append(str(message))
    follow_up = payload.get("follow_up")
    if follow_up:
        lines.append(f"跟进：{follow_up}")
    return "\n".join(lines)


def _pct(value: str | int | float | None, digits: int = 2) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value) * 100:+.{digits}f}%"
    except (TypeError, ValueError):
        return "—"


def _names(block: dict | None) -> list[str]:
    return [str(item.get("name") or item.get("code")) for item in (block or {}).get("top8") or []]


def _shadow_lines(payload: dict) -> list[str]:
    scores = payload.get("scores") or {}
    s5, s20 = scores.get("5"), scores.get("20")
    lines = ["ETF 研究观察（不是买卖建议）"]
    n5, n20 = _names(s5), _names(s20)
    if n5 and n20 and set(n5) == set(n20):
        lines.append(f"5日/20日模型都选中这{len(n5)}只：" + "、".join(n5))
    else:
        if n5:
            lines.append("5日模型前8：" + "、".join(n5))
        elif not s5:
            lines.append("5日模型：今天没有快照")
        if n20:
            lines.append("20日模型前8：" + "、".join(n20))
        elif not s20:
            lines.append("20日模型：今天没有快照")
    rotation = payload.get("rotation") or {}
    if rotation:
        cutoff = rotation.get("trade_date")
        baseline = rotation.get("baseline_date")
        # Historical outbox bodies carry cumulative values only. Never infer a
        # daily change from these or from a mark belonging to a different day.
        current = bool(cutoff and cutoff == payload.get("trade_date"))

        def returns(prefix: str) -> str:
            def value(key: str) -> str:
                result = rotation.get(prefix + key) if current or not prefix else None
                return _pct(result) if result is not None else "待更新"

            return f"{value('nav_return')}；沪深300 {value('benchmark_return')}；40只等权 {value('ew_return')}"

        lines.append("纸面轮动：单日 " + returns("daily_"))
        period = f"自 {baseline} " if baseline else ""
        lines.append(f"{period}累计 " + returns("") + (f"（截至 {cutoff}）" if cutoff else ""))
        positions = rotation.get("positions") or []
        if positions:
            lines.append("持有：" + "、".join(str(item.get("name") or item.get("code")) for item in positions))
    else:
        lines.append("纸面轮动：净值待更新")
    quality = payload.get("data_quality") or {}
    for horizon, block in ((5, s5), (20, s20)):
        if block:
            total = block.get("total", "—")
            lines.append(
                f"{horizon}日 {block.get('eligible', '—')}/{total} 可评分（截至 {block.get('data_cutoff') or '未知'}）"
            )
    if quality.get("missing") or quality.get("stale"):
        lines.append("数据：" + "；".join((quality.get("missing") or []) + (quality.get("stale") or [])))
    lines.append("说明：5日模型历史检验仍不稳定，只观察，不用于实盘。")
    return lines


def _etf_shadow(payload: dict, subject: str | None) -> str:
    day = payload.get("trade_date") or ""
    lines = [f"【qp】{subject or f'ETF 研究观察 {day}'}", ""]
    lines.extend(_shadow_lines(payload))
    if payload.get("conclusion"):
        lines.extend(["", "结论：" + str(payload["conclusion"])])
    return "\n".join(lines)


def _weekly_collection(collection: dict, validation: dict) -> tuple[str, str | None]:
    expected = collection["expected_days"]
    succeeded = collection["succeeded_days"]
    failed = collection["failed_days"]
    missing = collection["missing_days"]
    unknown = collection["unknown_calendar_days"]
    if expected:
        status = f"结果采集计划 {expected} 天，成功 {succeeded} 天"
    else:
        status = "本期无已确认的采集计划"
    if failed:
        status += f"，失败 {failed} 天"
    if missing:
        status += f"，缺运行记录 {missing} 天"
    if unknown:
        status += f"，交易日历待核对 {unknown} 天"
    if collection["latest_success_date"]:
        status += f"。最近一次成功在 {collection['latest_success_date']}"

    overdue = validation["overdue"]
    needs_verification = validation["unverified"] or validation["unresolved"]
    if overdue:
        status += f"。获准样本有 {overdue} 条逾期未收集"
    elif validation["due"]:
        status += "。获准样本无逾期未收集"
    else:
        status += "。暂无已确认到期的获准样本"
    awaiting = validation["pending"] - overdue
    if awaiting > 0:
        status += f"，另有 {awaiting} 条等待结果"
    if needs_verification:
        status += "。部分样本的结果或到期日期待核对"
    if overdue or needs_verification:
        return status + "。", "先核对获准样本的到期日和结果记录，再处理采集缺口。"
    if failed or missing or unknown:
        return status + "。", "先核对采集任务和交易日历。"
    return status + "。", None


def _weekly_risk_review(shadow: dict) -> str:
    due = shadow["due"]
    if due:
        status = f"风控复盘按本期到期的 {due} 条拦截信号统计。"
    else:
        status = "风控复盘暂无在本期满 20 个交易日的拦截信号。"
    if shadow["filled"]:
        net = _pct(shadow["avg_net_return"])
        excess = _pct(shadow["avg_excess_return"]).replace("%", " 个百分点")
        status += f"{shadow['filled']} 条可计算模拟收益，平均净收益 {net}，较基准 {excess}。"
        if "positive" in shadow and "negative" in shadow:
            status += f"模拟盈利 {shadow['positive']} 条，模拟亏损 {shadow['negative']} 条。"
    for key, label in (("unfilled", "模拟未成交"), ("uncertain", "结果待核对"), ("missing", "缺结果")):
        if shadow[key]:
            status += f"{shadow[key]} 条{label}。"
    if shadow.get("unknown_calendar"):
        status += f"另有 {shadow['unknown_calendar']} 条待核对到期日。"
    if shadow["filled"] == 1:
        status += "目前只有 1 条可用样本，暂时无法评价整体风控效果。"
    elif shadow["filled"] > 1:
        status += "收益仅供研究观察。"
    return status


def _weekly_briefing(payload: dict, briefing: dict) -> str:
    activity = briefing["activity"]
    collection = briefing["collection"]
    validation = briefing["validation"]
    shadow = activity["shadow"]
    collection_status, attention = _weekly_collection(collection, validation)
    matured, threshold = validation["matured"], validation["threshold"]
    blocking = validation["blocking"]
    run_checks = [label for key, label in _WEEKLY_RUN_CHECKS.items() if key in blocking]
    session_days, expected_days = activity["session_days"], collection["expected_days"]
    incomplete_activity = session_days < expected_days
    if attention:
        conclusion = "先排查结果采集，继续观察。"
        next_step = attention
    elif incomplete_activity:
        conclusion = "部分交易日缺少信号检查记录，继续观察。"
        next_step = "先核对缺少记录的交易日及收盘任务。"
    elif run_checks and session_days:
        conclusion = "运行检查有待处理，继续观察。"
        next_step = f"先核对{'、'.join(run_checks)}。"
    elif activity["data_failed"]:
        conclusion = "先核对行情数据，继续观察。"
        next_step = "检查数据不全的标的及对应的运行记录。"
    elif validation["verdict"] == "PASS":
        conclusion = "已达到实盘评估门槛，可进入单独评审。"
        next_step = "复核成交验证和最新策略表现。"
    elif matured < threshold:
        conclusion = "样本不足，继续观察，暂不上实盘。"
        next_step = "继续跟踪获准和被拦截的信号，满 20 个交易日后复核结果。"
    elif "G4_outcome_freshness" in blocking:
        conclusion = "近期缺少可用结果，继续观察。"
        next_step = "积累新的 20 个交易日结果，再复核实盘评估。"
    else:
        conclusion = "实盘评估条件尚未全部满足，继续观察。"
        next_step = "复核上线评估中未通过的项目。"

    counts = (
        f"检查 {activity['decisions']} 次，触发 {activity['triggered']} 次，"
        f"风控拦截 {activity['blocked']} 次，放行 {activity['allowed']} 次"
    )
    if activity["data_failed"]:
        counts += f"，数据不足 {activity['data_failed']} 次"
    if incomplete_activity:
        counts += f"。信号检查仅有 {session_days}/{expected_days} 个交易日的记录"
    lines = [
        f"【qp】信号策略周报 {payload.get('week') or ''}".rstrip(),
        "",
        conclusion,
        f"{activity['start']} 至 {activity['end']}，{counts}。",
    ]
    reasons = activity.get("blocked_reasons", {})
    blocked_reasons = [f"{label} {reasons[key]} 次" for key, label in _WEEKLY_BLOCK_REASONS.items() if reasons.get(key)]
    if blocked_reasons:
        lines.append("拦截原因包括" + "、".join(blocked_reasons) + "。")
    lines.extend(
        [
            collection_status,
            f"实盘评估样本 {matured}/{threshold}。每条须完成 20 个交易日的追踪。",
        ]
    )
    if (payload.get("confirmed") or {}).get("status") == "unvalidated":
        lines.append("实际成交收益待核实。")
    if validation["latest_exit_date"]:
        lines.append(f"最近一条有效样本的退出日期为 {validation['latest_exit_date']}。")
        if "G4_outcome_freshness" in blocking and not attention:
            lines.append("该结果已超出上线评估的更新时限。")
    elif older_date := (payload.get("freshness") or {}).get("data_through"):
        lines.append(f"历史归因结果截至 {older_date}。")
    lines.extend([_weekly_risk_review(shadow), next_step])
    if shadow["missing"] or shadow["uncertain"] or shadow.get("unknown_calendar"):
        lines.append("核对风控复盘中缺失或待确认的影子样本。")
    lines.append("网页明细在「信号」下的「策略对比」和「影子样本」。")
    return "\n".join(lines)


def _attribution(payload: dict, subject: str | None) -> str:
    briefing = payload.get("briefing")
    if isinstance(briefing, dict):
        return _clip(_weekly_briefing(payload, briefing))
    text = str(payload.get("text") or "").strip()
    if not text:
        return _clip(f"【qp】{subject or '信号链绩效归因'}\n\n本周暂无可展示的归因摘要。")
    return _clip(f"【qp】{subject or '信号链绩效归因'}\n\n{text}")


def render_outbox(row: Outbox) -> str:
    try:
        payload = json.loads(row.body)
    except (TypeError, ValueError):
        payload = None
    if isinstance(payload, dict):
        report_type = payload.get("report_type")
        if report_type == "eod_daily_report":
            return _clip(_daily(payload, row.subject))
        if report_type == "eod_watchdog_failure":
            return _clip(_failure(payload, row.subject))
        if report_type == "etf_shadow_report":
            return _clip(_etf_shadow(payload, row.subject))
        if report_type == "attribution_weekly":
            return _attribution(payload, row.subject)
        if report_type == "daily_combined_report":
            return _clip(_daily(payload, row.subject))
    return _clip(f"{row.subject or 'qp 通知'}\n\n{row.body}")
