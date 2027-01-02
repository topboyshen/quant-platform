"""Weekly Telegram briefing wording and compatibility with existing outbox rows."""

from __future__ import annotations

import json

import pytest

from qp.models.notify import Outbox
from qp.notify.render import render_outbox


@pytest.fixture()
def payload():
    return {
        "report_type": "attribution_weekly",
        "week": "2026-W52",
        "freshness": {"data_through": "2026-11-13"},
        "confirmed": {"status": "unvalidated"},
        "text": "旧版详细统计",
        "briefing": {
            "issues": [],
            "activity": {
                "start": "2026-12-14",
                "end": "2026-12-20",
                "decisions": 200,
                "session_days": 5,
                "triggered": 7,
                "blocked": 7,
                "allowed": 0,
                "data_failed": 0,
                "shadow": {
                    "due": 3,
                    "filled": 2,
                    "positive": 1,
                    "negative": 1,
                    "unfilled": 1,
                    "uncertain": 0,
                    "missing": 0,
                    "unknown_calendar": 0,
                    "avg_net_return": -0.012,
                    "avg_excess_return": 0.005,
                },
            },
            "collection": {
                "expected_days": 5,
                "succeeded_days": 5,
                "failed_days": 0,
                "missing_days": 0,
                "unknown_calendar_days": 0,
                "latest_success_date": "2026-12-18",
                "due": 0,
                "overdue": 0,
                "pending": 0,
                "unverified": 0,
                "unresolved": 0,
                "latest_exit_date": None,
            },
        },
    }


def _render(payload: dict) -> str:
    return render_outbox(Outbox(subject="信号链绩效归因 2026-W52", body=json.dumps(payload)))


def test_briefing_reports_healthy_collection_with_no_due_samples_and_shadow_returns(payload):
    message = _render(payload)
    assert message.startswith("【qp】信号策略周报 2026-W52")
    assert "样本不足" not in message
    assert "2026-12-14 至 2026-12-20，检查 200 次，触发 7 次，风控拦截 7 次，放行 0 次" in message
    assert "计划 5 天，成功 5 天" in message
    assert "暂无已确认到期的获准样本" in message
    assert "实盘评估" not in message and "/30" not in message
    assert "实际成交收益待核实" in message
    assert "历史归因结果截至 2026-11-13" in message
    assert "本期到期的 3 条拦截信号" in message
    assert "2 条可计算模拟收益，平均净收益 -1.20%，较基准 +0.50 个百分点" in message
    assert "模拟盈利 1 条，模拟亏损 1 条" in message
    assert "1 条模拟未成交" in message
    assert "拦截原因" not in message
    assert "旧版详细统计" not in message


def test_briefing_prioritizes_overdue_results_and_exposes_incomplete_simulations(payload):
    briefing = payload["briefing"]
    briefing["collection"].update(succeeded_days=3, failed_days=1, missing_days=1)
    briefing["collection"].update(due=2, overdue=2, pending=3)
    briefing["activity"]["shadow"].update(
        filled=0, unfilled=0, uncertain=1, missing=2, avg_net_return=None, avg_excess_return=None
    )
    message = _render(payload)
    assert "处理采集缺口" in message
    assert "失败 1 天，缺运行记录 1 天" in message
    assert "有 2 条逾期未收集，另有 1 条等待结果" in message
    assert "1 条结果待核对。2 条缺结果" in message
    assert "平均净收益" not in message


def test_attribution_renders_existing_outbox_payload_without_briefing(payload):
    del payload["briefing"]
    assert _render(payload) == "【qp】信号链绩效归因 2026-W52\n\n旧版详细统计"


def test_missing_signal_checks_surface_even_when_collection_succeeds(payload):
    payload["briefing"]["activity"].update(decisions=160, session_days=4)
    message = _render(payload)
    assert "缺少信号检查记录" in message
    assert "仅有 4/5 个交易日的记录" in message
    assert "计划 5 天，成功 5 天" in message
    assert "样本不足，继续观察" not in message


def test_failed_operational_check_has_an_actionable_label(payload):
    payload["briefing"]["issues"].append("macro")
    message = _render(payload)
    assert "运行检查有待处理" in message
    assert "请核对宏观数据" in message


def test_single_negative_event_is_reported_without_a_verdict(payload):
    payload["briefing"]["collection"].update(due=1, latest_exit_date="2026-11-30")
    payload["briefing"]["outcomes"] = {"events": 1, "avg_net_return": -0.01, "avg_excess_return": -0.02, "win_rate": 0}
    message = _render(payload)
    assert "1 条模拟结果，平均净收益 -1.00%，平均超额 -2.00%" in message
    assert "最近一条有效样本的退出日期为 2026-11-30" in message
    assert "实盘评估" not in message and "门槛" not in message
    assert "历史归因结果截至 2026-11-13" not in message


def test_old_queued_briefing_never_renders_a_retired_verdict(payload):
    briefing = payload["briefing"]
    del briefing["issues"]
    fields = ("due", "overdue", "pending", "unverified", "unresolved", "latest_exit_date")
    briefing["validation"] = {key: briefing["collection"].pop(key) for key in fields}
    briefing["validation"].update(verdict="PASS", matured=30, threshold=30, blocking=[])
    message = _render(payload)
    assert "触发 7 次" in message and "计划 5 天，成功 5 天" in message
    assert "实盘评估" not in message and "30/30" not in message


def test_briefing_names_verified_block_reasons_and_cautions_about_one_simulation(payload):
    activity = payload["briefing"]["activity"]
    activity["blocked_reasons"] = {"vix": 6, "macro_missing": 1, "growth_risk": 0, "other": 0}
    activity["shadow"].update(due=1, filled=1, positive=0, negative=1, unfilled=0)
    message = _render(payload)
    assert "波动指数（VIX）高于上限 6 次、宏观数据不足 1 次" in message
    assert "成长类标的" not in message
    assert "模拟盈利 0 条，模拟亏损 1 条" in message
    assert "目前只有 1 条可用样本，暂时无法评价整体风控效果" in message


def test_weekly_shows_three_clocks_without_mixing_historical_and_forward_returns(payload):
    payload["freshness"] = {
        "latest_allowed_evaluation_date": "2026-12-31",
        "latest_matured_exit_date": "2026-11-13",
        "data_through": "2026-12-31",
        "baseline_collection": "stopped",
        "horizon": 20,
        "status": "fresh",
    }
    message = _render(payload)
    assert "最新评估日 2026-12-31" in message
    assert "T+20 成熟样本截止日 2026-11-13" in message
    assert "基线不再采集" in message
    assert "滞后" not in message and "历史归因结果截至 2026-12-31" not in message
    payload["freshness"]["status"] = "stale"
    assert "采集滞后" in _render(payload)
