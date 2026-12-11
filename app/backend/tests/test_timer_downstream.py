"""Manual EOD attempts must not select an official shadow sample or a macro repair."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_eod_retry_gate_p1 import CODE, DAY, NOW
from test_eod_retry_gate_p1 import ctx as ctx
from test_m4_eod import FakeFetcher, breakout_bars, macro_ok, result, risk
from test_m4_repair import usable

from qp.models.signals import EodRun, MacroSlice, ShadowSignal
from qp.signals import eod, repair, shadow
from qp.signals.universe import Target


def _attempt(session, source, *, blocked=False, partial=False):
    macro = macro_ok(DAY)
    if partial:
        macro["total_amount"] = None
        macro["collect_status"]["total_amount"].update(available=False, stale=True)
    out = eod.run_eod(
        session,
        decision_date=DAY,
        batch_source=source,
        fetcher=FakeFetcher({CODE: result(breakout_bars(DAY))}),
        macro_slice=macro,
        risk_state=risk("critical" if blocked else "ok"),
        targets=[Target(CODE, "name", "sector")],
        daily_breakout_enabled=True,
    )
    assert out["status"] == ("partial" if partial else "success")
    assert out["blocked_signal_count"] == int(blocked)
    return out["run_id"]


@pytest.mark.parametrize("blocked", [True, False])
@pytest.mark.parametrize("marked", [True, False])
def test_shadow_record_uses_timer_even_if_manual_decision_conflicts(ctx, blocked, marked):
    with Session(ctx.engine) as session:
        timer = _attempt(session, "timer", blocked=blocked)
        manual = _attempt(session, "manual", blocked=not blocked)
        if not marked:
            # Pre-marker runs retain the record chain's source evidence.
            for key in (timer, manual):
                session.get(EodRun, key).details = {}
        shadow.record(session, decision_date=DAY)
        rows = list(session.scalars(select(ShadowSignal.source_run_id).where(ShadowSignal.decision_date == DAY)))
        assert rows == ([timer] if blocked else [])
        assert shadow.record(session, since=DAY)["inserted"] == 0


def test_shadow_record_does_not_restore_superseded_timer_on_skip(ctx):
    with Session(ctx.engine) as session:
        _attempt(session, "timer", blocked=True)
        eod.record_skipped_run(session, DAY, source="new_calendar")
        assert shadow.record(session, decision_date=DAY)["inserted"] == 0


@pytest.mark.parametrize("marked", [True, False])
def test_manual_success_cannot_disable_scheduled_amount_repair(ctx, marked):
    with Session(ctx.engine) as session:
        timer = _attempt(session, "timer", partial=True)
        manual = _attempt(session, "manual")
        if not marked:
            for key in (timer, manual):
                session.get(EodRun, key).details = {}
        assert session.get(MacroSlice, DAY).total_amount is None
        repaired = repair.run_repair(session, now=NOW, fetch_total=usable)
        assert repaired["action"] == "repaired" and repaired["run_id"] == timer
        imports = session.get(MacroSlice, DAY).collect_status["factor_imports"]
        assert [item["qualifying_run_id"] for item in imports] == [timer]


def test_superseded_timer_cannot_authorize_repair_after_fetch(ctx):
    with Session(ctx.engine) as session:
        _attempt(session, "timer", partial=True)

        def fetch(day):
            eod.record_skipped_run(session, DAY, source="new_calendar")
            return usable(day)

        out = repair.run_repair(session, now=NOW, fetch_total=fetch)
        assert out["action"] == "no_op"
        assert session.get(MacroSlice, DAY).total_amount is None
