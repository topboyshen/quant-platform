"""Decision views must distinguish a raw audit flag from an actual risk decision."""

import pytest
from sqlalchemy import select
from test_go_live_gate import DAY, _at, _batch
from test_go_live_gate import db as db
from test_m10_chain import _decisions, _row

import qp.api.main  # noqa: F401
from qp.api.chain import chain_decision, chain_decisions
from qp.api.signals import etf_pool
from qp.models.chain import ChainState
from qp.models.signals import EodRun, TargetDecision
from qp.signals import chain, chain_writer


def _mixed(db, *, publish):
    decisions = [*_decisions(), _row("510050", "data_failed", data="failed", risk="not_applicable")]
    decisions[1].update(risk_action="not_applicable", reason_code="signal_not_triggered")
    run = EodRun(
        decision_date=DAY,
        started_at=_at(DAY, 16),
        finished_at=_at(DAY, 16),
        attempt_no=1,
        status="partial",
        target_count=len(decisions),
        evaluated_count=3,
        failed_count=1,
    )
    db.add(run)
    db.flush()
    db.add_all(TargetDecision(run_id=run.run_id, decision_date=DAY, **item) for item in decisions)
    db.flush()
    chain.register_run(db, run=run, run_status=run.status, decisions=decisions, now=run.finished_at)
    if publish:
        assert chain.build_snapshot(db, business_date=DAY, now=_at(DAY, 17))["ok"]


def _listing(db, **filters):
    return chain_decisions(date=DAY, limit=100, offset=0, db=db, **filters)


@pytest.mark.parametrize("publish", [False, True])
def test_risk_filters_match_only_triggered_decisions_before_pagination(db, publish):
    _mixed(db, publish=publish)
    assert _listing(db, state="allowed")["total"] == 1
    assert [r["code"] for r in _listing(db, state="allowed")["rows"]] == ["510300"]
    assert [r["code"] for r in _listing(db, state="blocked")["rows"]] == ["159915"]
    assert _listing(db, state="not_triggered")["total"] == 2
    rows = {r["code"]: r for r in _listing(db)["rows"]}
    assert rows["510300"]["risk_state"] == "allowed"
    assert rows["159915"]["risk_state"] == "blocked"
    assert rows["510500"]["risk_state"] == rows["510050"]["risk_state"] == "not_applicable"


def test_chain_pool_risk_matches_decision_without_rewriting_audit_trail(db, monkeypatch):
    _mixed(db, publish=True)
    monkeypatch.setenv("QP_CHAIN_READS", "1")
    pool = etf_pool(date=DAY.isoformat(), db=db)
    assert pool["source"] == "chain"
    assert {r["code"]: (r["state"], r["risk_action"]) for r in pool["items"]} == {
        "510300": ("allowed", "allowed"),
        "510500": ("no_trigger", "not_applicable"),
        "159915": ("blocked", "blocked"),
        "510050": ("data_failed", "not_applicable"),
    }
    uid = next(r["decision_uid"] for r in _listing(db)["rows"] if r["code"] == "510500")
    history = chain_decision(uid, db=db)
    assert [r["state"] for r in history["states"] if r["aspect"] == "risk"] == ["allowed"]
    assert history["legacy_evidence"]["risk_action"] == "not_applicable"


def test_missing_chain_signal_is_not_an_allow_even_if_legacy_triggered(db, monkeypatch):
    append = chain_writer._append_state

    def omit_signal(*args, **kwargs):
        return False if kwargs["aspect"] == "signal" else append(*args, **kwargs)

    monkeypatch.setattr(chain_writer, "_append_state", omit_signal)
    _batch(db)
    assert chain.build_snapshot(db, business_date=DAY, now=_at(DAY, 17))["ok"]
    assert db.scalar(select(ChainState.state).where(ChainState.aspect == "risk")) == "allowed"
    assert _listing(db, state="allowed")["total"] == 0
    (row,) = _listing(db)["rows"]
    assert row["signal_state"] is None and row["risk_state"] is None
    monkeypatch.setenv("QP_CHAIN_READS", "1")
    (item,) = etf_pool(date=DAY.isoformat(), db=db)["items"]
    assert item["state"] == "missing" and item["risk_action"] is None
