"""Follow a real timer EOD through a conflicting manual replay and downstream jobs."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_eod_retry_gate_p1 import CODE, DAY, NOW, _job
from test_eod_retry_gate_p1 import ctx as ctx
from test_m4_eod import FakeFetcher, breakout_bars, flat_bars, macro_ok, result, risk

from qp.jobs import signals
from qp.models.market import TradingDay
from qp.models.signals import RiskState, RuleShadowSignal, TargetDecision, TrendSignal
from qp.signals import eod, rule_shadow, watchdog
from qp.signals.chain_base import scheduled_run
from qp.signals.universe import Target


def _conflicting_runs(ctx, monkeypatch, *, manual_first=False):
    # Gated scans need enough known sessions for both MA60 windows.
    with Session(ctx.engine) as session:
        session.add_all(
            TradingDay(origin="qp", date=bar.date, is_open=True, source="test") for bar in flat_bars(DAY)[:-1]
        )
        session.commit()

    def offline(session, **kwargs):
        manual = kwargs["batch_source"] == "manual"
        return eod.run_eod(
            session,
            fetcher=FakeFetcher({CODE: result(flat_bars(DAY) if manual else breakout_bars(DAY))}),
            macro_slice=macro_ok(DAY, total_amount=999 if manual else 12000),
            risk_state=risk("critical" if manual else "ok"),
            targets=[Target(CODE, "test", "test")],
            daily_breakout_enabled=True,
            **kwargs,
        )

    monkeypatch.setattr(signals, "run_eod", offline)
    for minute, trigger in zip((30, 48), ("manual", "timer") if manual_first else ("timer", "manual"), strict=True):
        ctx.trigger = trigger
        out = signals.eod_job(ctx)
        _job(ctx, "signals.eod", out, minute)
        if trigger == "timer":
            first = out
            with Session(ctx.engine) as s:
                assert (
                    s.scalar(select(func.count()).select_from(TrendSignal).where(TrendSignal.decision_date == DAY)) > 0
                )
        else:
            second = out
    ctx.trigger = "timer"
    assert first["ok"] and second["ok"]
    with Session(ctx.engine) as s:
        assert dict(
            s.execute(
                select(TargetDecision.run_id, TargetDecision.risk_level).where(
                    TargetDecision.decision_date == DAY, TargetDecision.code == CODE
                )
            ).all()
        ) == {first["run_id"]: "ok", second["run_id"]: "critical"}
    return first


def test_manual_replay_preserves_scheduled_signals_and_macro(ctx, monkeypatch):
    first = _conflicting_runs(ctx, monkeypatch)
    with Session(ctx.engine) as s:
        audit = watchdog.inspect_terminal_audit(s, decision_date=DAY, now=NOW)
        report = watchdog.build_daily_report(s, result=audit, now=NOW)
        assert report["attempts"]["latest"]["run_id"] == first["run_id"]
        assert report["counts"]["signals"] == report["today_trend_signals"] > 0
        assert report["macro"]["total_amount"] == 12000


@pytest.mark.parametrize("manual_first", [False, True])
def test_rule_shadow_risk_belongs_to_admitted_timer(ctx, monkeypatch, manual_first):
    first = _conflicting_runs(ctx, monkeypatch, manual_first=manual_first)
    original = rule_shadow.generate

    def offline(session, **kwargs):
        return original(
            session,
            frames={CODE: breakout_bars(DAY, last_volume=300)},
            targets=[Target(CODE, "test", "test")],
            **kwargs,
        )

    monkeypatch.setattr(rule_shadow, "generate", offline)
    status = signals.rule_shadow_job(ctx)
    assert status["ok"], status
    with Session(ctx.engine) as s:
        row = s.scalars(
            select(RuleShadowSignal).where(RuleShadowSignal.decision_date == DAY, RuleShadowSignal.code == CODE)
        ).one()
        assert row.risk_level == first["risk_level"]


def test_manual_calendar_skip_does_not_supersede_timer(ctx, monkeypatch):
    first = _conflicting_runs(ctx, monkeypatch)
    monkeypatch.setattr(signals, "trading_day_status", lambda *a: (False, "test"))
    ctx.trigger = "manual"
    skipped = signals.eod_job(ctx)
    assert skipped["run_id"] != first["run_id"]
    with Session(ctx.engine) as s:
        assert scheduled_run(s, DAY).run_id == first["run_id"]


def test_report_uses_risk_snapshot_of_scheduled_run_even_after_cache_refresh(ctx, monkeypatch):
    first = _conflicting_runs(ctx, monkeypatch)
    with Session(ctx.engine) as s:
        s.add(RiskState(observed_at=NOW, level="critical", values={"vix": 88.0}, message="newer refresh"))
        s.flush()
        audit = watchdog.inspect_terminal_audit(s, decision_date=DAY, now=NOW)
        report = watchdog.build_daily_report(s, result=audit, now=NOW)
        assert report["risk"]["level"] == first["risk_level"]
        assert report["risk"]["vix"] == 15
        assert report["risk"]["source"] == "run_snapshot"
        assert report["risk"]["message"] == "SYSTEM_OK"


def test_legacy_risk_context_stops_at_eod_completion(ctx):
    with Session(ctx.engine) as session:
        session.add_all(
            RiskState(observed_at=NOW.replace(minute=minute), level=level, values={"vix": value})
            for minute, level, value in [(30, "ok", 15), (45, "critical", 88)]
        )
        session.flush()
        run = {"run_id": -1, "completed_at": NOW.replace(minute=32).isoformat()}
        report = watchdog.build_daily_report(session, result={"run": run}, now=NOW)
        assert report["risk"]["source"] == "same_day_cache"
        assert report["risk"]["vix"] == 15
        assert "缺运行快照" in report["risk_text"]
