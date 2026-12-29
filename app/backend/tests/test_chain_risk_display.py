"""Decision views must distinguish a raw audit flag from an actual risk decision."""

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from test_m10_chain import _decisions, _row
from test_signal_data_quality import DAY, ENTRY, EXIT, _at, _batch, _revise
from test_signal_data_quality import db as db

import qp.api.main  # noqa: F401
from qp.api.chain import chain_attribution, chain_decision, chain_decisions
from qp.api.signals import etf_pool
from qp.models.chain import ChainDecision, ChainState
from qp.models.signals import DecisionOutcome, EodRun, TargetDecision
from qp.signals import chain, chain_import, chain_writer, data_quality


def _mixed(db, *, publish):
    decisions = [*_decisions(), _row("510050", "data_failed", data="failed", risk="not_applicable")]
    decisions[1].update(risk_action="not_applicable", reason_code="signal_not_triggered")
    _register(db, decisions, publish=publish)


def _register(db, decisions, *, publish):
    failures = sum(item["data_status"] != "ok" for item in decisions)
    run = EodRun(
        decision_date=DAY,
        started_at=_at(DAY, 16),
        finished_at=_at(DAY, 16),
        attempt_no=1,
        status="partial" if failures else "success",
        target_count=len(decisions),
        evaluated_count=len(decisions) - failures,
        failed_count=failures,
        allowed_signal_count=sum(item["decision_state"] == "allowed" for item in decisions),
        blocked_signal_count=sum(item["decision_state"] == "blocked" for item in decisions),
        signal_count=sum(item["raw_trigger_count"] for item in decisions),
    )
    db.add(run)
    db.flush()
    db.add_all(TargetDecision(run_id=run.run_id, decision_date=DAY, **item) for item in decisions)
    db.flush()
    chain.register_run(db, run=run, run_status=run.status, decisions=decisions, now=run.finished_at)
    if publish:
        assert chain.build_snapshot(db, business_date=DAY, now=_at(DAY, 17))["ok"]


def _listing(db, *, limit=100, offset=0, **filters):
    return chain_decisions(date=DAY, limit=limit, offset=offset, db=db, **filters)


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


@pytest.mark.parametrize("publish", [False, True])
def test_forty_decision_batch_has_no_actual_allow_before_or_after_snapshot(db, publish):
    decisions = [_row(str(510000 + i), "no_trigger", risk="not_applicable") for i in range(39)]
    decisions.append(_row("510039", "blocked", risk="blocked", trigger=1))
    _register(db, decisions, publish=publish)
    quality = data_quality.review(db, as_of=DAY)
    raw = list(db.scalars(select(ChainState.state).where(ChainState.aspect == "risk")))
    assert raw.count("allowed") == 39 and raw.count("blocked") == 1
    assert _listing(db, state="allowed")["total"] == 0
    last = _listing(db, state="not_applicable", limit=1, offset=38)
    assert last["total"] == 39 and [row["code"] for row in last["rows"]] == ["510038"]
    assert not _listing(db, state="not_applicable", limit=1, offset=39)["rows"]
    assert [row["code"] for row in _listing(db, state="blocked", limit=1)["rows"]] == ["510039"]
    assert data_quality.review(db, as_of=DAY) == quality


def test_imported_no_trigger_return_cannot_change_allowed_risk_bucket(db):
    run = _batch(db, count=2, source="legacy")
    decisions = db.scalars(
        select(TargetDecision).where(TargetDecision.run_id == run.run_id).order_by(TargetDecision.code)
    )
    allowed, baseline = decisions
    baseline.decision_state = "no_trigger"
    baseline.risk_action = "not_applicable"
    baseline.raw_trigger_count = 0
    baseline.raw_signals = []
    baseline.reason_code = "signal_not_triggered"
    for decision, net in [(allowed, -0.02), (baseline, 0.10)]:
        db.add(
            DecisionOutcome(
                decision_id=decision.id,
                horizon_sessions=20,
                entry_date=ENTRY,
                exit_date=EXIT,
                entry_price=1,
                exit_price=1 + net,
                net_return=net,
                fill_status="filled",
                fill_reason="next_session_open",
            )
        )
    db.flush()
    chain_import.import_history(db, apply=True, since=DAY, now=_at(EXIT, 17))
    db.flush()
    assert [row["risk_state"] for row in _listing(db)["rows"]] == ["allowed", "not_applicable"]
    report = chain_attribution(horizon=20, start=DAY, end=DAY, group_by="risk_state", db=db)
    assert (report["executable"]["n"], report["executable"]["avg_net_return"]) == (1, -0.02)
    buckets = {r["bucket"]: (r["n"], r["avg_net_return"]) for r in report["groups"]["risk_state"]}
    assert buckets == {"allowed": (1, -0.02), "not_applicable": (1, 0.10)}
    # Grouping must not rewrite the original binary audit records.
    assert list(db.scalars(select(ChainState.state).where(ChainState.aspect == "risk"))) == ["allowed"] * 2


def test_detail_reads_latest_verified_settlement_for_the_listed_attempt(db):
    run = _batch(db)
    assert chain.build_snapshot(db, business_date=DAY, now=_at(DAY, 17))["ok"]
    (row,) = _listing(db)["rows"]
    assert row["result_state"] == "pending_maturity"
    _revise(db, run)
    detail = chain_decision(row["decision_uid"], db=db)
    assert detail["outcomes"][-1]["result_state"] == "matured"
    assert detail["selected"]["result_state"] == "matured"
    assert detail["selected"]["attempt_id"] == row["attempt_id"] == detail["outcomes"][-1]["source_attempt_id"]


def test_republished_uid_does_not_switch_the_selected_attempt_or_legacy_evidence(db):
    first = _batch(db)
    first_snapshot = chain.build_snapshot(db, business_date=DAY, now=_at(DAY, 17))
    (row,) = _listing(db)["rows"]
    second = _batch(db, attempt=2, state="no_trigger")
    second_snapshot = chain.build_snapshot(db, business_date=DAY, now=_at(DAY, 18))
    (current,) = _listing(db)["rows"]
    uid = row["decision_uid"]
    assert current["decision_uid"] == uid and current["risk_state"] == "not_applicable"
    assert first_snapshot["snapshot_id"] != second_snapshot["snapshot_id"]
    assert chain_decision(uid, db=db)["legacy_evidence"]["run_id"] == second.run_id
    assert row["snapshot_id"] == first_snapshot["snapshot_id"]
    assert _listing(db, snapshot_id=row["snapshot_id"])["rows"] == [row]
    detail = chain_decision(uid, snapshot_id=row["snapshot_id"], db=db)
    assert detail["selected"] == row
    assert detail["legacy_evidence"]["run_id"] == first.run_id
    assert {a["run_id"] for a in detail["attempts"]} == {first.run_id, second.run_id}
    with pytest.raises(HTTPException) as exc:
        chain_decision(uid, snapshot_id="snp_" + "0" * 32, db=db)
    assert exc.value.status_code == 404


def test_explicit_snapshot_cannot_select_a_mirror_or_a_different_business_day(db):
    _batch(db)
    snapshot_id = chain.build_snapshot(db, business_date=DAY, now=_at(DAY, 17))["snapshot_id"]
    chain_import.import_history(db, apply=True, since=DAY, now=_at(DAY, 18))
    db.flush()
    mirror = db.scalars(select(ChainDecision).where(ChainDecision.origin == "migrated_v1")).one()
    with pytest.raises(HTTPException) as exc:
        chain_decision(mirror.decision_uid, snapshot_id=snapshot_id, db=db)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        chain_decisions(date=ENTRY, snapshot_id=snapshot_id, limit=1, offset=0, db=db)
    assert exc.value.status_code == 404


@pytest.mark.parametrize("publish", [False, True])
def test_detail_preserves_unverified_audit_revision_without_accepting_it(db, publish):
    run = _batch(db)
    if publish:
        assert chain.build_snapshot(db, business_date=DAY, now=_at(DAY, 17))["ok"]
    _revise(db, run, unbound=True)
    (row,) = _listing(db)["rows"]
    detail = chain_decision(row["decision_uid"], snapshot_id=row["snapshot_id"], db=db)
    assert detail["outcomes"][-1]["result_state"] == "matured"
    assert detail["selected"] == row
    assert row["execution_state"] == "unverified" and row["result_state"] is None
