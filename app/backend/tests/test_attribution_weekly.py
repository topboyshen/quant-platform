"""Weekly attribution summary job and Telegram renderer."""

from __future__ import annotations

import datetime as dt
import json

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from qp.jobs.registry import JobContext
from qp.jobs.signals import _attribution_text, _weekly_outcome_collection, attribution_weekly_job
from qp.models.market import TradingDay
from qp.models.notify import Outbox
from qp.models.ops import JobRun
from qp.notify.render import render_outbox


def _clean(engine):
    with Session(engine) as session:
        session.execute(delete(Outbox).where(Outbox.dedup_key.like("attribution-weekly:%")))
        session.commit()


def test_weekly_attribution_enqueues_once_and_renders(engine, monkeypatch):
    monkeypatch.setenv("QP_SIGNALS_NOTIFY_MODE", "shadow")
    _clean(engine)
    try:
        ctx = JobContext(engine=engine, run_id=0, name="test")
        first = attribution_weekly_job(ctx)
        second = attribution_weekly_job(ctx)
        assert first["enqueued"] is True
        assert first["mode"] == "shadow"
        assert second["enqueued"] is False
        assert first["week"].startswith(str(dt.date.today().isocalendar().year))
        with Session(engine) as session:
            rows = list(session.scalars(select(Outbox).where(Outbox.dedup_key.like("attribution-weekly:%"))))
        assert len(rows) == 1
        row = rows[0]
        payload = json.loads(row.body)
        assert payload["report_type"] == "attribution_weekly"
        assert payload["text"].startswith("信号链绩效归因（20 日）")
        assert {"freshness", "significance", "overall", "baseline", "counterfactual", "executable", "eligible"} <= set(
            payload
        )
        assert "总体（全样本" in payload["text"]
        assert "研究基线（未触发/数据失败，不可执行）" in payload["text"]
        assert "可执行（撮合未确认）" in payload["text"]
        assert "确认成交：未产出" in payload["text"]
        assert row.recipient == "shadow:signals-attribution"
        assert "validation" not in payload["briefing"] and "threshold" not in payload
        assert "overdue" in payload["briefing"]["collection"]
        text = render_outbox(row)
        assert "信号策略周报" in text
        assert "实盘评估" not in text and "/30" not in text
        assert "总体（全样本" not in text
    finally:
        _clean(engine)


def test_weekly_collection_reports_gaps_on_open_days(engine):
    start = dt.date(2026, 12, 14)
    days = [start + dt.timedelta(days=i) for i in range(8)]
    cst = dt.timezone(dt.timedelta(hours=8))
    with Session(engine) as session:
        session.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.date.in_(days)))
        session.execute(delete(JobRun).where(JobRun.job_name == "signals.outcomes"))
        # Monday through Wednesday are open, Thursday is closed, Friday is unknown.
        session.add_all(
            TradingDay(origin="qp", date=day, is_open=i < 3, source="fixture") for i, day in enumerate(days[:4])
        )
        for index, trigger, status in (
            (0, "timer", "succeeded"),
            (1, "timer", "failed"),
            (1, "manual", "succeeded"),
            (2, "timer", "running"),
            (7, "timer", "succeeded"),
        ):
            started = dt.datetime.combine(days[index], dt.time(16, 10), tzinfo=cst)
            session.add(
                JobRun(
                    job_name="signals.outcomes",
                    status=status,
                    trigger=trigger,
                    started_at=started,
                    finished_at=None if status == "running" else started + dt.timedelta(seconds=1),
                )
            )
        assert _weekly_outcome_collection(session, start=start, end=days[-1]) == {
            "expected_days": 3,
            "succeeded_days": 1,
            "failed_days": 1,
            "missing_days": 1,
            "unknown_calendar_days": 1,
            "latest_success_date": "2026-12-14",
        }


def test_weekly_attribution_previous_week_uses_its_own_cutoff(engine, monkeypatch):
    """The week-over-week section is labelled with the prior week's cutoff, not today's."""
    _clean(engine)
    frozen = dt.datetime(2026, 11, 17, 8, 30, tzinfo=dt.timezone(dt.timedelta(hours=8)))
    monkeypatch.setattr("qp.jobs.signals.now_cst", lambda: frozen)
    try:
        result = attribution_weekly_job(JobContext(engine=engine, run_id=0, name="test"))
        with Session(engine) as session:
            row = session.scalar(select(Outbox).where(Outbox.dedup_key == f"attribution-weekly:{result['week']}"))
        assert row is not None
        payload = json.loads(row.body)
        assert payload["as_of"] == "2026-11-17"
        assert payload["previous_as_of"] == "2026-11-10"
        assert "总体环比（截至 2026-11-10）" in payload["text"]
        assert "总体环比（截至 2026-11-17）" not in payload["text"]
    finally:
        _clean(engine)


def test_attribution_text_lists_dimensions_and_warnings():
    data = {
        "horizon": 20,
        "as_of": "2026-11-24",
        "threshold": 30,
        "sample": {"matured_filled": 0, "eligible_matured": 0},
        "overall": {"n": 0, "win_rate": None, "avg_net_return": None, "avg_excess_return": None},
        "eligible": {"n": 0, "win_rate": None, "avg_net_return": None, "avg_excess_return": None},
        "warnings": [{"code": "no_matured_outcomes", "message": "没有成熟且成交的结果"}],
        "group_by": ["eligibility", "sector"],
        "dimension_labels": {"eligibility": "资格", "sector": "板块"},
        "groups": {"eligibility": [], "sector": []},
    }
    text = _attribution_text(data)
    assert "没有成熟且成交的结果" in text
    assert "资格：无样本" in text
    assert "板块：无样本" in text


def test_attribution_text_renders_groups():
    data = {
        "horizon": 20,
        "as_of": "2026-11-24",
        "threshold": 30,
        "sample": {"matured_filled": 3, "eligible_matured": 1},
        "overall": {"n": 3, "win_rate": 0.5, "avg_net_return": 0.01, "avg_excess_return": 0.02},
        "eligible": {"n": 1, "win_rate": 1.0, "avg_net_return": 0.03, "avg_excess_return": 0.04},
        "warnings": [],
        "group_by": ["sector"],
        "dimension_labels": {"sector": "板块"},
        "groups": {
            "sector": [
                {"bucket": "宽基", "n": 3, "win_rate": 0.5, "avg_excess_return": 0.02},
            ]
        },
    }
    text = _attribution_text(data)
    assert "板块：宽基 n=3 胜率+50.00% 超额+2.00%" in text


def test_attribution_text_separates_baseline_executable_and_flags_stale():
    data = {
        "horizon": 20,
        "as_of": "2026-12-06",
        "threshold": 30,
        "sample": {"matured_filled": 3700, "eligible_matured": 1},
        "freshness": {
            "status": "stale",
            "stale_days": 31,
            "stale_after_days": 14,
            "data_through": "2026-11-05",
            "latest_entry_date": "2026-11-05",
            "latest_matured_exit_date": "2026-11-13",
            "latest_decision_date": "2026-12-04",
            "decisions_after_last_outcome": 120,
        },
        "overall": {"n": 3700, "win_rate": 0.44, "avg_net_return": -0.015, "avg_excess_return": -0.003},
        "baseline": {"n": 3675, "win_rate": 0.44, "avg_net_return": -0.015, "avg_excess_return": -0.003},
        "counterfactual": {"n": 0, "win_rate": None, "avg_net_return": None, "avg_excess_return": None},
        "executable": {"n": 5, "win_rate": 0.2, "avg_net_return": -0.03, "avg_excess_return": -0.023},
        "eligible": {"n": 5, "win_rate": 0.0, "avg_net_return": -0.052, "avg_excess_return": -0.031},
        "unclassified": {"n": 20, "win_rate": None, "avg_net_return": None, "avg_excess_return": None},
        "confirmed": {"n": 0, "status": "unvalidated"},
        "warnings": [],
        "group_by": [],
        "dimension_labels": {},
        "groups": {},
    }
    text = _attribution_text(data)
    assert "数据新鲜度：截至 2026-11-05（31 天前，滞后，阈值 14 天）；其后新增决策 120 条" in text
    assert "总体（全样本，含基线/反事实/可执行，不可执行）：n=3700" in text
    assert "研究基线（未触发/数据失败，不可执行）：n=3675" in text
    assert "反事实（风控拦截，不可执行）：n=0" in text
    assert "可执行（撮合未确认）：n=5" in text
    assert "未归类（状态不完整）：n=20" in text
    assert "确认成交：未产出" in text


def test_attribution_text_reports_significance_ci():
    data = {
        "horizon": 20,
        "as_of": "2026-12-06",
        "threshold": 30,
        "sample": {"matured_filled": 6, "eligible_matured": 6},
        "overall": {"n": 6, "win_rate": 0.67, "avg_net_return": 0.013, "avg_excess_return": 0.013},
        "executable": {"n": 6, "win_rate": 0.67, "avg_net_return": 0.013, "avg_excess_return": 0.013},
        "eligible": {"n": 6, "win_rate": 0.67, "avg_net_return": 0.013, "avg_excess_return": 0.013},
        "confirmed": {"n": 0, "status": "unvalidated"},
        "significance": {
            "executable": {
                "n": 6,
                "clusters": 3,
                "insufficient": True,
                "net_crosses_zero": True,
                "excess_crosses_zero": True,
                "net": {"avg": 0.013, "ci_low": -0.015, "ci_high": 0.042, "crosses_zero": True},
                "excess": {"avg": 0.013, "ci_low": -0.015, "ci_high": 0.042, "crosses_zero": True},
            },
            "eligible": {
                "n": 6,
                "clusters": 3,
                "insufficient": True,
                "net_crosses_zero": True,
                "excess_crosses_zero": True,
                "net": {"avg": 0.013, "ci_low": -0.015, "ci_high": 0.042, "crosses_zero": True},
                "excess": {"avg": 0.013, "ci_low": -0.015, "ci_high": 0.042, "crosses_zero": True},
            },
        },
        "warnings": [],
        "group_by": [],
        "dimension_labels": {},
        "groups": {},
    }
    text = _attribution_text(data)
    assert "可执行显著性：n=6，G=3 个入场日" in text
    assert "95% CI [-1.50%, +4.20%]" in text
    assert "区间跨 0，不能判定为正" in text
    assert "样本/聚类不足" in text


def test_attribution_text_reports_week_over_week_changes():
    from qp.jobs.signals import _attribution_changes, _attribution_text

    base = {
        "horizon": 20,
        "as_of": "2026-11-24",
        "threshold": 30,
        "sample": {"matured_filled": 3, "eligible_matured": 1},
        "overall": {"n": 3, "win_rate": 0.5, "avg_net_return": 0.01, "avg_excess_return": 0.02},
        "eligible": {"n": 1, "win_rate": 1.0, "avg_net_return": 0.03, "avg_excess_return": 0.04},
        "warnings": [],
        "group_by": ["sector"],
        "dimension_labels": {"sector": "板块"},
        "groups": {"sector": [{"bucket": "宽基", "n": 3, "win_rate": 0.5, "avg_excess_return": -0.02}]},
    }
    previous = {
        **base,
        "overall": {"n": 2, "win_rate": 0.4, "avg_net_return": 0.02, "avg_excess_return": 0.01},
        "groups": {"sector": [{"bucket": "宽基", "n": 2, "win_rate": 0.4, "avg_excess_return": 0.01}]},
    }
    changes = _attribution_changes(base, previous)
    assert changes[0]["bucket"] == "宽基" and changes[0]["excess_delta"] < 0
    text = _attribution_text(base, previous=previous)
    assert "总体环比" in text
    assert "恶化维度：板块·宽基" in text
