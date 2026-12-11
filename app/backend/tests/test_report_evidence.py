"""Reports, overview and gate must agree on the evidence available at the cutoff."""

import datetime as dt

import pytest
import test_acceptance_integration_p1 as ac
import test_go_live_gate as gl
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_acceptance_integration_p1 import conn as conn
from test_go_live_gate import db as db

import qp.api.main  # noqa: F401
from qp.api.overview import _signals_module
from qp.models.chain import ChainOutcome
from qp.models.market import TradingDay
from qp.signals import acceptance, go_live_gate
from qp.signals.chain_writer import append_outcome_revision
from qp.signals.watchdog import validity_card


def test_card_requires_visible_collection_after_exit(db):
    run = gl._batch(db, count=30)
    gl._revise(db, run, collected=gl._at(gl.EXIT + gl.ONE))
    for day in (gl.DAY, gl.EXIT):
        card = validity_card(db, as_of=day)
        assert card["sample_size"] == 0 and card["metrics"] is None
    assert validity_card(db, as_of=gl.EXIT + gl.ONE)["sample_size"] == 30


def test_card_honors_corrections_without_rewriting_history(db):
    run = gl._batch(db, count=30)
    gl._revise(db, run)
    gl._revise(db, run, revision=3, negative=True, collected=gl._at(gl.EXIT + gl.ONE))
    assert validity_card(db, as_of=gl.EXIT)["metrics"]["mean_net"] > 0
    assert validity_card(db, as_of=gl.EXIT + gl.ONE)["metrics"]["mean_net"] < 0


def test_card_does_not_resurrect_withdrawn_results(db):
    run = gl._batch(db, count=30)
    gl._revise(db, run)
    gl._revise(db, run, revision=3, invalid=True, collected=gl._at(gl.EXIT + gl.ONE))
    assert validity_card(db, as_of=gl.EXIT)["sample_size"] == 30
    card = validity_card(db, as_of=gl.EXIT + gl.ONE)
    assert card["sample_size"] == 0 and card["metrics"] is None


def _pass_window(s):
    window = ac._job(s, "signals.chain_window", "timer", ac.SLOT - dt.timedelta(hours=1))
    window.result = {"verdict": "PASS", "rows": []}


def test_overview_timer_blocked_without_date_cannot_be_replaced_by_manual_pass(conn):
    key = ac._attempt(conn, 1)
    ac._deliver(conn, key)
    with Session(conn) as s:
        timer = ac._job(s, "signals.acceptance", "timer", ac.SLOT)
        timer.status = "failed"
        timer.result = {"ok": False, "blocked": "upstream_gate", "gate": {"ok": False}}
        manual = ac._job(s, "signals.acceptance", "manual", ac.SLOT + dt.timedelta(hours=1))
        result = acceptance.evaluate(s, ac.DAY, today=ac.DAY, evaluation_run_id=manual.id)
        assert result["verdict"] == "PASS"
        manual.result = {**result, "ok": True}
        _pass_window(s)
        s.flush()
        assert "G2_acceptance" in go_live_gate.evaluate(s, as_of=ac.DAY)["blocking"]
        mod = _signals_module(s, ac.DAY, True)
        assert mod["status"] == "failed"
        assert mod["evidence"]["acceptance_job_run_id"] == timer.id
        assert not mod["metrics"]["natural_pass"]


def test_overview_pass_must_belong_to_selected_timer_attempt(conn):
    first = ac._attempt(conn, 1)
    ac._deliver(conn, first)
    with Session(conn) as s:
        timer = ac._job(s, "signals.acceptance", "timer", ac.SLOT)
        result = acceptance.evaluate(s, ac.DAY, today=ac.DAY, evaluation_run_id=timer.id)
        timer.result = {**result, "ok": True, "generated_at": ac.SLOT.isoformat()}
        _pass_window(s)
        s.commit()
        assert _signals_module(s, ac.DAY, True)["metrics"]["natural_pass"]
    second = ac._attempt(conn, 2)
    with Session(conn) as s:
        assert "G2_acceptance" in go_live_gate.evaluate(s, as_of=ac.DAY)["blocking"]
        mod = _signals_module(s, ac.DAY, True)
        assert mod["metrics"]["run_id"] == second
        assert not mod["metrics"]["natural_pass"]
        assert mod["status"] != "ok" and mod["metrics"]["acceptance_verdict"] != "PASS"


@pytest.mark.parametrize("claimed", [False, True])
def test_twenty_calendar_days_do_not_prove_twenty_trading_sessions(db, claimed):
    run = gl._batch(db, count=30)
    gl._acceptance(db, run=run)
    early = gl.ENTRY + 21 * gl.ONE
    assert (
        db.scalar(
            select(func.count())
            .select_from(TradingDay)
            .where(TradingDay.origin == "qp", TradingDay.is_open, TradingDay.date.between(gl.ENTRY, early))
        )
        == 16
    )
    for pending in list(db.scalars(select(ChainOutcome).where(ChainOutcome.horizon_sessions == 20))):
        assert append_outcome_revision(
            db,
            decision_uid=pending.decision_uid,
            source_attempt_id=pending.source_attempt_id,
            horizon=20,
            expected=early if claimed else None,
            as_of=early,
            now=gl._at(early),
            row={
                "fill_status": "filled",
                "entry_date": gl.ENTRY,
                "exit_date": early,
                "net_return": 0.02,
                "excess_return": 0.01,
            },
        )
    gate = gl._gate(db, early)
    assert gate["verdict"] == "FAIL"
    assert gate["sample"]["matured_t20_events"] == 0


@pytest.mark.parametrize("change", ["unbound", "off_slot", "different_job", "unfinished"])
def test_overview_does_not_promote_unproven_timer_results(conn, change):
    key = ac._attempt(conn, 1)
    ac._deliver(conn, key)
    with Session(conn) as s:
        timer = ac._job(s, "signals.acceptance", "timer", ac.SLOT)
        result = acceptance.evaluate(s, ac.DAY, today=ac.DAY, evaluation_run_id=timer.id)
        assert result["natural_pass"]
        if change == "unbound":
            result["checks"] = []
        if change == "off_slot":
            timer.started_at = timer.finished_at = ac.SLOT + dt.timedelta(hours=1)
        if change == "different_job":
            result["evaluation_run_id"] = timer.id + 1
        if change == "unfinished":
            timer.status = "running"
            timer.finished_at = None
        timer.result = {**result, "ok": True, "generated_at": timer.started_at.isoformat()}
        _pass_window(s)
        s.flush()
        mod = _signals_module(s, ac.DAY, True)
        assert mod["status"] != "ok" and not mod["metrics"]["natural_pass"]


def test_card_intraday_cutoff_excludes_later_collection_and_withdrawal(db):
    run = gl._batch(db)
    gl._revise(db, run, collected=gl._at(gl.EXIT, 16))
    gl._revise(db, run, revision=3, invalid=True, collected=gl._at(gl.EXIT, 18))
    assert [
        validity_card(db, as_of=gl.EXIT, cutoff_at=gl._at(gl.EXIT, hour))["sample_size"] for hour in (15, 17, 19)
    ] == [0, 1, 0]


def test_unchained_card_separates_blocked_samples_and_requires_collection_evidence(db):
    from qp.models.signals import DecisionOutcome, TargetDecision

    run = gl._batch(db, source="unchained", count=3)
    gl._revise(db, run)
    records = db.execute(
        select(TargetDecision, DecisionOutcome)
        .join(DecisionOutcome, TargetDecision.id == DecisionOutcome.decision_id)
        .where(TargetDecision.run_id == run.run_id)
        .order_by(TargetDecision.id)
    ).all()
    assert len(records) == 3
    for _, outcome in records[:2]:
        outcome.details = {
            **outcome.details,
            "collected_at": gl._at(gl.EXIT, 16).isoformat(),
            "calendar_ref": f"market.trading_day:qp:20:{gl.ENTRY}:{gl.EXIT}",
        }
    blocked, counterfactual = records[1]
    blocked.decision_state = blocked.risk_action = "blocked"
    counterfactual.net_return = -0.05
    db.flush()
    before = validity_card(db, as_of=gl.EXIT, cutoff_at=gl._at(gl.EXIT, 15))
    assert before["sample_size"] == before["risk_counterfactual"]["sample_size"] == 0
    after = validity_card(db, as_of=gl.EXIT)
    assert after["sample_size"] == after["risk_counterfactual"]["sample_size"] == 1
    assert after["risk_counterfactual"]["prevented_loss"] == 0.05


def test_card_and_gate_reject_late_entry_even_if_claimed_exit_is_exact(db):
    from qp.signals import attribution

    run = gl._batch(db)
    gl._revise(db, run)
    fill = db.scalars(select(ChainOutcome).where(ChainOutcome.result_state == "matured")).one()
    # Repeat the actual append path with a misstated entry instead of mutating the prior revision.
    assert append_outcome_revision(
        db,
        decision_uid=fill.decision_uid,
        source_attempt_id=fill.source_attempt_id,
        horizon=20,
        expected=gl.EXIT,
        as_of=gl.EXIT,
        now=gl._at(gl.EXIT, 18),
        row={
            "fill_status": "filled",
            "entry_date": gl.ENTRY + gl.ONE,
            "exit_date": gl.EXIT,
            "net_return": 0.05,
            "excess_return": 0.02,
        },
    )
    db.flush()
    assert gl._gate(db)["sample"]["unverified_events"] == 1
    assert validity_card(db, as_of=gl.EXIT)["sample_size"] == 0
    assert attribution.report(db, as_of=gl.EXIT)["overall"]["n"] == 0


@pytest.mark.parametrize("change", ["manual_window", "blocked_window", "failed_window", "later_failure", "late_finish"])
def test_overview_requires_a_completed_scheduled_window_and_acceptance(conn, change):
    key = ac._attempt(conn, 1)
    ac._deliver(conn, key)
    with Session(conn) as s:
        job = ac._job(s, "signals.acceptance", "timer", ac.SLOT)
        evidence = acceptance.evaluate(s, ac.DAY, today=ac.DAY, evaluation_run_id=job.id)
        assert evidence["natural_pass"]
        job.result = {**evidence, "ok": True, "generated_at": ac.SLOT.isoformat()}
        window = ac._job(s, "signals.chain_window", "timer", ac.SLOT - dt.timedelta(hours=1))
        window.result = {"verdict": "PASS", "rows": []}
        if change == "manual_window":
            window.status = "failed"
            window.result = {"verdict": "FAIL", "rows": []}
            manual = ac._job(s, "signals.chain_window", "manual", ac.SLOT)
            manual.result = {"verdict": "PASS", "rows": []}
        elif change in ("blocked_window", "failed_window"):
            window.status = change.split("_")[0]
            window.result = {"ok": False, "blocked": "upstream_gate"}
        elif change == "later_failure":
            other = ac._job(s, "signals.acceptance", "timer", ac.SLOT + dt.timedelta(minutes=2))
            other.status, other.result = "failed", {"ok": False}
        elif change == "late_finish":
            job.finished_at = ac.SLOT + dt.timedelta(hours=7)
            job.result = {**job.result, "generated_at": job.finished_at.isoformat()}
        s.flush()
        mod = _signals_module(s, ac.DAY, True)
        assert mod["status"] != "ok"
        if change.endswith("_window"):
            assert mod["evidence"]["chain_window_job_run_id"] == window.id
            assert "chain_window_fail" in mod["gaps"]
        else:
            assert "G2_acceptance" in go_live_gate.evaluate(s, as_of=ac.DAY)["blocking"]
            assert not mod["metrics"]["natural_pass"]


@pytest.mark.parametrize("available_at_decision", [True, False])
def test_later_calendar_edit_cannot_rewrite_verified_return(db, available_at_decision):
    from sqlalchemy import delete

    from qp.signals import chain

    if not available_at_decision:
        db.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.date > gl.DAY))
    run = gl._batch(db)
    if available_at_decision:
        gl._revise(db, run, collected=gl._at(gl.EXIT, 15))
    else:
        db.add_all(
            TradingDay(origin="qp", date=day, is_open=True, source="late_calendar")
            for day in (gl.DAY + k * gl.ONE for k in range(1, 29))
            if day.weekday() < 5
        )
        pending = db.scalars(select(ChainOutcome).where(ChainOutcome.horizon_sessions == 20)).one()
        assert pending.expected_maturity_date is None
        assert append_outcome_revision(
            db,
            decision_uid=pending.decision_uid,
            source_attempt_id=pending.source_attempt_id,
            horizon=20,
            expected=gl.EXIT,
            as_of=gl.EXIT,
            now=gl._at(gl.EXIT, 15),
            row={
                "fill_status": "filled",
                "entry_date": gl.ENTRY,
                "exit_date": gl.EXIT,
                "net_return": 0.02,
                "excess_return": 0.01,
            },
        )
    gl._batch(db, day=gl.EXIT, state="no_trigger")
    original = chain.build_snapshot(db, business_date=gl.EXIT, now=gl._at(gl.EXIT, 17))
    assert original["body"]["progress"]["matured"] == 1
    db.add(
        TradingDay(
            origin="qp",
            date=gl.DAY + gl.ONE,
            is_open=True,
            source="later_correction",
            updated_at=gl._at(gl.EXIT + gl.ONE, 9),
        )
    )
    db.flush()
    replay = chain.build_snapshot(db, business_date=gl.EXIT, now=gl._at(gl.EXIT + gl.ONE, 17))
    assert replay["snapshot_id"] == original["snapshot_id"]
    assert gl._gate(db)["sample"]["matured_t20_events"] == 1
    assert validity_card(db, as_of=gl.EXIT)["sample_size"] == 1
