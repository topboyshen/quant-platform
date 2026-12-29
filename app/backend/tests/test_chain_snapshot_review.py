"""Regressions for snapshot publication, provenance, historical replay and API views."""

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from test_eod_retry_gate_p1 import CODE, _job, _recovery
from test_eod_retry_gate_p1 import DAY as RETRY_DAY
from test_eod_retry_gate_p1 import ctx as ctx
from test_m4_eod import FakeFetcher, macro_ok, result, risk
from test_signal_data_quality import DAY, EXIT, ONE, _at, _batch, _revise
from test_signal_data_quality import db as db

import qp.api.main  # noqa: F401
from qp.api.chain import chain_decisions, chain_snapshot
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


@pytest.mark.parametrize("when", [_at(DAY, 18), _at(DAY + ONE, 10)])
def test_later_eligibility_cannot_rewrite_decision_day(db, when):
    _batch(db)
    snap = chain.build_snapshot(db, business_date=DAY, now=_at(DAY, 17))
    assert snap["body"]["funnel"]["admitted"] == 1
    elig = dict(db.execute(select(ChainEligibility.__table__)).mappings().one())
    elig.update(
        eligibility_id="revoke_1",
        evaluation_seq=2,
        evaluated_at=when,
        created_at=when,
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
    assert snap["body"]["collection"]["next_expected_maturity"] is None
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


@pytest.mark.parametrize("change", ["missing_run", "wrong_batch", "invalid_envelope", "unlinked_run"])
def test_unverifiable_snapshot_identity_cannot_pass_comparison(db, change):
    run = _batch(db)
    chain.build_snapshot(db, business_date=DAY, now=run.finished_at)
    values = dict(db.execute(select(ChainSnapshot.__table__)).mappings().one())
    body = dict(values["body"])
    if change == "missing_run":
        del body["eod_run_ids"]
    elif change == "wrong_batch":
        body["batch_keys"] = ["manual:other"]
    elif change == "invalid_envelope":
        values["batch_keys"] = ["manual:other"]
    else:
        # Matching counts and a claimed ID cannot establish the missing batch link.
        other = _batch(db, attempt=2, source="unregistered")
        body["eod_run_ids"] = [other.run_id]
    body["generator_note"] = change
    digest = chain.sha256_hex(chain.canonical_json(body))
    values.update(snapshot_id="snp_" + digest[:32], body=body, digest=digest, generated_at=_at(DAY, 17))
    db.add(ChainSnapshot(**values))
    db.flush()
    assert not chain_compare.compare(db, DAY)["ok"]
    assert chain_window.report(db, start=DAY, end=DAY, sessions=1, now=_at(DAY, 18))["verdict"] == "FAIL"


def test_legacy_v2_snapshot_remains_readable_without_rewriting_its_digest(db):
    run = _batch(db)
    chain.build_snapshot(db, business_date=DAY, now=run.finished_at)
    values = dict(db.execute(select(ChainSnapshot.__table__)).mappings().one())
    body = dict(values["body"])
    body["progress"] = {**body.pop("collection"), "threshold": 30, "stall_code": "waiting_maturity"}
    digest = chain.sha256_hex(chain.canonical_json(body))
    values.update(
        snapshot_id="snp_" + digest[:32],
        body=body,
        digest=digest,
        generated_at=_at(DAY, 17),
        generator_version="qp-chain.snapshot.v2",
    )
    db.add(ChainSnapshot(**values))
    db.flush()
    historic = chain_snapshot(date=DAY, db=db)
    assert historic["snapshot_id"] == values["snapshot_id"]
    assert historic["body"] == body and historic["digest"] == digest
    assert chain_compare.compare(db, DAY)["ok"]
    assert _pool_from_chain(db, DAY)["counts"] == {"allowed": 1}


def test_api_retains_published_attempt_until_replacement_snapshot(db):
    _batch(db)
    snap = chain.build_snapshot(db, business_date=DAY, now=_at(DAY, 17))
    _batch(db, attempt=2, state="no_trigger")
    pool = _pool_from_chain(db, DAY)
    assert pool["snapshot"]["snapshot_id"] == snap["snapshot_id"]
    assert pool["counts"] == {"allowed": 1}
    assert pool["stale_or_fallback"]
    decision = chain_decisions(date=DAY, limit=10, offset=0, db=db)
    assert decision["rows"][0]["signal_state"] == "triggered"
    replacement = chain.build_snapshot(db, business_date=DAY, now=_at(DAY, 18))
    assert replacement["snapshot_id"] != snap["snapshot_id"]
    assert _pool_from_chain(db, DAY)["counts"] == {"no_trigger": 1}
    assert chain_compare.compare(db, DAY)["ok"]


def test_status_change_during_snapshot_assembly_rolls_back_items(ctx, monkeypatch):
    from qp.models.chain import ChainSnapshotItem
    from qp.models.ops import JobRun

    retry = _recovery(ctx, monkeypatch)
    job_id = _job(ctx, "signals.eod_retry", retry, 48)
    original = chain.build_snapshot

    def change_job(*args, **kwargs):
        out = original(*args, **kwargs)
        assert out["ok"]
        with Session(ctx.engine) as session:
            session.get(JobRun, job_id).status = "failed"
            session.commit()
        return out

    monkeypatch.setattr(chain, "build_snapshot", change_job)
    out = signals.chain_snapshot_job(ctx)
    assert not out["ok"]
    with Session(ctx.engine) as session:
        assert session.scalar(select(ChainSnapshot).where(ChainSnapshot.business_date == RETRY_DAY)) is None
        assert (
            session.scalar(
                select(ChainSnapshotItem).where(ChainSnapshotItem.batch_key == retry["record_chain"]["batch_key"])
            )
            is None
        )


def test_decision_listing_keeps_live_outcome_only_for_published_attempt(db):
    first = _batch(db)
    chain.build_snapshot(db, business_date=DAY, now=_at(DAY, 17))
    _revise(db, first)
    listing = chain_decisions(date=DAY, limit=10, offset=0, db=db)
    assert listing["rows"][0]["result_state"] == "matured"
    _batch(db, attempt=2, state="no_trigger")
    chain.build_snapshot(db, business_date=DAY, now=_at(DAY, 18))
    listing = chain_decisions(date=DAY, limit=10, offset=0, db=db)
    assert listing["rows"][0]["signal_state"] == "not_triggered"
    assert listing["rows"][0]["result_state"] is None


def test_decision_listing_without_snapshot_keeps_explicit_day_and_canonical_attempt(db):
    _batch(db, finish=_at(DAY, 17))
    _batch(db, attempt=2, state="no_trigger")
    listing = chain_decisions(date=DAY, limit=10, offset=0, db=db, state="triggered", eligibility="eligible")
    assert listing["total"] == len(listing["rows"]) == 1


@pytest.mark.parametrize(
    ("registered", "generated"),
    [
        (_at(DAY + ONE, 9), _at(DAY, 17)),
        (_at(DAY + ONE, 9), _at(DAY + ONE, 17)),
        (_at(DAY, 18), _at(DAY, 17)),
    ],
)
def test_first_batch_not_yet_registered_on_the_business_day_is_invisible(db, monkeypatch, registered, generated):
    original = chain.register_run

    def register_late(*args, **kwargs):
        kwargs["now"] = registered
        return original(*args, **kwargs)

    monkeypatch.setattr(chain, "register_run", register_late)
    _batch(db)
    out = chain.build_snapshot(db, business_date=DAY, now=generated)
    assert out == {"ok": False, "reason": "no_batch"}
    assert db.scalar(select(ChainSnapshot)) is None


@pytest.mark.parametrize("publish_first", [True, False])
def test_snapshot_and_eod_hold_conflicting_day_locks_until_transaction_end(engine, publish_first):
    def publish(session, day):
        chain.build_snapshot(session, business_date=day)

    first, second = (publish, eod.create_run) if publish_first else (eod.create_run, publish)
    with Session(engine) as owner, Session(engine) as contender:
        first(owner, DAY)
        contender.execute(text("SET LOCAL lock_timeout = '200ms'"))
        second(contender, DAY + ONE)
        with pytest.raises(OperationalError) as error:
            second(contender, DAY)
        assert error.value.orig.sqlstate == "55P03"  # lock_not_available
        contender.rollback()
        owner.rollback()
        second(contender, DAY)


def test_decision_detail_expands_published_run_and_keeps_both_attempts(db):
    from qp.api.chain import chain_decision
    from qp.models.signals import TrendSignal

    first = _batch(db)
    chain.build_snapshot(db, business_date=DAY, now=_at(DAY, 17))
    _batch(db, attempt=2, state="no_trigger")
    db.add(TrendSignal(decision_date=DAY, code="C000", signal_type="unrelated", period="W"))
    db.flush()
    row = chain_decisions(date=DAY, limit=10, offset=0, db=db)["rows"][0]
    detail = chain_decision(row["decision_uid"], db=db)
    assert len(detail["attempts"]) == 2
    assert detail["legacy_evidence"]["run_id"] == first.run_id
    assert detail["legacy_evidence"]["decision_state"] == "allowed"
    assert detail["legacy_evidence"]["signals"] == []


def test_listing_does_not_claim_maturity_for_unbound_native_fill(db):
    run = _batch(db)
    chain.build_snapshot(db, business_date=DAY, now=_at(DAY, 17))
    _revise(db, run, unbound=True)
    row = chain_decisions(date=DAY, limit=10, offset=0, db=db)["rows"][0]
    assert row["result_state"] != "matured"
    assert row["execution_state"] == "unverified"


@pytest.mark.parametrize("chain_reads", ["0", "1"])
def test_pool_without_snapshot_preserves_timer_decisions_and_trends(ctx, monkeypatch, chain_reads):
    from test_timer_isolation import _conflicting_runs

    from qp.api.signals import etf_pool

    monkeypatch.setenv("QP_CHAIN_READS", chain_reads)
    monkeypatch.setenv("QP_CHAIN_READS_FALLBACK", "1")
    timer = _conflicting_runs(ctx, monkeypatch)
    with Session(ctx.engine) as session:
        pool = etf_pool(date=RETRY_DAY.isoformat(), db=session)
        item = next(i for i in pool["items"] if i["code"] == CODE)
        assert pool["run"]["run_id"] == timer["run_id"]
        assert item["state"] == "allowed"
        assert item["raw_trigger_count"] == item["signal_count"] == 1


@pytest.mark.parametrize("chain_reads", ["0", "1"])
def test_default_pool_date_excludes_manual_only_days(db, monkeypatch, chain_reads):
    from qp.api.signals import etf_pool

    monkeypatch.setenv("QP_CHAIN_READS", chain_reads)
    monkeypatch.setenv("QP_CHAIN_READS_FALLBACK", "1")
    first = _batch(db)
    _batch(db, day=DAY + ONE, source="manual")
    assert etf_pool(db=db)["run"]["run_id"] == first.run_id
    assert etf_pool(date=(DAY + ONE).isoformat(), db=db)["run"] is None


def test_unsnapshotted_detail_agrees_with_listing_after_failed_retry(db):
    from qp.api.chain import chain_decision

    first = _batch(db)
    failed = _batch(db, attempt=2, state="no_trigger")
    failed.status = "failed"
    db.flush()
    row = chain_decisions(date=DAY, limit=10, offset=0, db=db)["rows"][0]
    assert row["signal_state"] == "triggered"
    detail = chain_decision(row["decision_uid"], db=db)
    assert detail["legacy_evidence"]["run_id"] == first.run_id
    assert detail["legacy_evidence"]["decision_state"] == "allowed"
    assert len(detail["attempts"]) == 2


def test_window_cannot_pass_from_a_snapshot_generated_after_report_time(db):
    _batch(db)
    snap = chain.build_snapshot(db, business_date=DAY, now=_at(DAY, 18))
    before = chain_window.report(db, start=DAY, end=DAY, sessions=1, now=_at(DAY, 17))
    assert before["verdict"] == "FAIL" and before["rows"][0]["snapshot_id"] is None
    after = chain_window.report(db, start=DAY, end=DAY, sessions=1, now=_at(DAY, 18))
    assert after["verdict"] == "PASS" and after["rows"][0]["snapshot_id"] == snap["snapshot_id"]


def test_window_does_not_replace_prior_evidence_with_a_future_rerun(db):
    _batch(db)
    snap = chain.build_snapshot(db, business_date=DAY, now=_at(DAY, 17))
    retry = _batch(db, attempt=2, finish=_at(DAY, 19), state="no_trigger")
    retry.started_at = _at(DAY, 18)
    db.flush()
    replay = chain_window.report(db, start=DAY, end=DAY, sessions=1, now=_at(DAY, 17))
    assert replay["verdict"] == "PASS" and replay["rows"][0]["snapshot_id"] == snap["snapshot_id"]
    during = chain_window.report(db, start=DAY, end=DAY, sessions=1, now=_at(DAY, 18))
    assert during["rows"][0]["status"] == "RUNNING"
    assert during["rows"][0]["run_finished"] is None


def test_early_snapshot_collection_uses_only_collections_already_visible(db):
    import datetime as dt

    from test_m12_chain_window import _seed_day

    prior = _batch(db)
    _revise(db, prior, collected=_at(EXIT, 15) + dt.timedelta(minutes=45))
    _seed_day(db.connection(), EXIT, snapshot=False)  # EOD finished at 15:33
    early = chain.build_snapshot(db, business_date=EXIT, now=_at(EXIT, 15) + dt.timedelta(minutes=36))
    assert early["body"]["collection"]["matured"] == 0
    on_time = chain.build_snapshot(db, business_date=EXIT, now=_at(EXIT, 16))
    assert on_time["body"]["collection"]["matured"] == 1


def test_window_excludes_future_shadow_samples_and_returns(db):
    from qp.models.signals import ShadowOutcome, ShadowSignal, TargetDecision

    run = _batch(db, state="blocked")
    decision = db.scalar(select(TargetDecision).where(TargetDecision.run_id == run.run_id))
    decision.raw_trigger_count = 1
    sample = ShadowSignal(
        decision_date=DAY,
        code=decision.code,
        source_decision_id=decision.id,
        raw_trigger_count=1,
        source_run_id=run.run_id,
        recorded_at=_at(DAY, 18),
    )
    db.add(sample)
    db.flush()
    db.add(ShadowOutcome(shadow_id=sample.id, horizon_sessions=1, created_at=_at(DAY + ONE, 16)))
    db.flush()

    def counts(now):
        row = chain_window.report(db, start=DAY, end=now.date(), sessions=1, now=now)["rows"][0]
        return row["shadow_samples"], row["shadow_outcomes"]

    assert counts(_at(DAY, 17)) == (0, 0)
    assert counts(_at(DAY, 19)) == (1, 0)
    assert counts(_at(DAY + ONE, 17)) == (1, 1)


@pytest.mark.parametrize("has_timer", [False, True])
def test_window_rejects_an_unbound_or_misattributed_manual_shadow(db, has_timer):
    from qp.models.signals import ShadowSignal, TargetDecision

    timer = _batch(db) if has_timer else None
    manual = _batch(db, source="manual", attempt=2, state="blocked")
    decision = db.scalar(select(TargetDecision).where(TargetDecision.run_id == manual.run_id))
    db.add(
        ShadowSignal(
            decision_date=DAY,
            code=decision.code,
            source_decision_id=decision.id,
            raw_trigger_count=1,
            source_run_id=timer.run_id if timer else None,
            recorded_at=_at(DAY, 17),
        )
    )
    db.flush()
    row = chain_window.report(db, start=DAY, end=DAY, sessions=1, now=_at(DAY, 18))["rows"][0]
    assert row["shadow_samples"] == 0


def test_window_during_unfinished_attempt_reports_running_before_due_time(db):
    _batch(db, finish=_at(DAY, 17))
    now = _at(DAY, 16).replace(minute=5)
    row = chain_window.report(db, start=DAY, end=DAY, sessions=1, now=now)["rows"][0]
    assert row["run_status"] == "running"
    assert row["reason"] == "run_running"
