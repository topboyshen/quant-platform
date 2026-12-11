"""Regressions for snapshot publication, provenance, historical replay and API views."""

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from test_eod_retry_gate_p1 import CODE, _job, _recovery
from test_eod_retry_gate_p1 import DAY as RETRY_DAY
from test_eod_retry_gate_p1 import ctx as ctx
from test_go_live_gate import DAY, EXIT, ONE, _at, _batch, _revise
from test_go_live_gate import db as db
from test_m4_eod import FakeFetcher, macro_ok, result, risk

import qp.api.main  # noqa: F401
from qp.api.chain import chain_decisions
from qp.api.signals import _pool_from_chain
from qp.jobs import signals
from qp.models.chain import ChainEligibility, ChainSnapshot
from qp.models.market import TradingDay
from qp.signals import chain, chain_compare, chain_window, eod
from qp.signals.universe import Target


def test_newer_failed_timer_between_gate_and_publication_blocks_snapshot(ctx, monkeypatch):
    retry = _recovery(ctx, monkeypatch)
    _job(ctx, "signals.eod_retry", retry, 48)
    original = signals._gate

    def interleave(*args, **kwargs):
        gate = original(*args, **kwargs)
        assert gate["ok"]
        monkeypatch.setattr(signals, "_gate", original)
        with Session(ctx.engine) as session:
            newer = eod.run_eod(
                session,
                decision_date=RETRY_DAY,
                fetcher=FakeFetcher({CODE: result([])}),
                macro_slice=macro_ok(RETRY_DAY),
                risk_state=risk(),
                targets=[Target(CODE, "test", "test")],
                batch_source="timer",
            )
            assert newer["status"] == "failed"
            newer["ok"] = False
            session.commit()
        _job(ctx, "signals.eod", newer, 50)
        return gate

    monkeypatch.setattr(signals, "_gate", interleave)
    out = signals.chain_snapshot_job(ctx)
    with Session(ctx.engine) as session:
        assert session.scalar(select(ChainSnapshot).where(ChainSnapshot.business_date == RETRY_DAY)) is None
    assert not out["ok"]


@pytest.mark.parametrize("reader", ["compare", "window"])
def test_equal_counts_do_not_validate_a_snapshot_from_an_earlier_run(db, reader):
    first = _batch(db)
    snap = chain.build_snapshot(db, business_date=DAY, now=first.finished_at)
    assert snap["body"]["eod_run_ids"] == [first.run_id]
    _batch(db, attempt=2)
    if reader == "compare":
        assert not chain_compare.compare(db, DAY)["ok"]
    else:
        report = chain_window.report(db, start=DAY, end=DAY, sessions=1, now=_at(DAY, 17))
        assert report["rows"][0]["run_attempt"] == 2
        assert report["verdict"] == "FAIL"


def test_later_eligibility_cannot_rewrite_decision_day(db):
    _batch(db)
    snap = chain.build_snapshot(db, business_date=DAY, now=_at(DAY, 17))
    assert snap["body"]["funnel"]["admitted"] == 1
    elig = dict(db.execute(select(ChainEligibility.__table__)).mappings().one())
    elig.update(
        eligibility_id="revoke_1",
        evaluation_seq=2,
        evaluated_at=_at(DAY + ONE, 10),
        created_at=_at(DAY + ONE, 10),
        verdict="excluded",
        reason_code="data_incomplete",
    )
    db.add(ChainEligibility(**elig))
    db.flush()
    replay = chain.build_snapshot(db, business_date=DAY, now=_at(DAY + ONE, 17))
    assert snap["snapshot_id"] == replay["snapshot_id"]


def test_later_outcome_cannot_supply_missing_decision_day_calendar(db):
    db.execute(delete(TradingDay).where(TradingDay.date > DAY))
    run = _batch(db)
    snap = chain.build_snapshot(db, business_date=DAY, now=_at(DAY, 17))
    assert snap["body"]["progress"]["next_expected_maturity"] is None
    db.add_all(
        TradingDay(origin="qp", date=d, is_open=True, source="test")
        for d in (DAY + k * ONE for k in range(1, 29))
        if d.weekday() < 5
    )
    db.flush()
    _revise(db, run)
    replay = chain.build_snapshot(db, business_date=DAY, now=_at(EXIT, 17))
    assert snap["snapshot_id"] == replay["snapshot_id"]


@pytest.mark.parametrize("reader", ["pool", "decisions"])
def test_api_uses_the_same_attempt_as_snapshot_for_late_registration(db, reader):
    first = _batch(db, finish=_at(DAY, 17))
    _batch(db, attempt=2, state="no_trigger")
    snap = chain.build_snapshot(db, business_date=DAY, now=_at(DAY, 18))
    assert snap["body"]["eod_run_ids"] == [first.run_id]
    assert snap["body"]["funnel"]["risk_allowed"] == 1
    if reader == "pool":
        pool = _pool_from_chain(db, DAY)
        assert pool["snapshot"]["snapshot_id"] == snap["snapshot_id"]
        assert pool["counts"].get("allowed", 0) == 1
    else:
        decisions = chain_decisions(date=DAY, limit=10, offset=0, db=db)
        assert decisions["rows"][0]["signal_state"] == "triggered"
        assert decisions["rows"][0]["verdict"] == "eligible"
