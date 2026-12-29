"""Upgrade, import and replay invariants for data persisted before PR #166."""

import pytest
from sqlalchemy import select
from test_signal_data_quality import DAY, ENTRY, EXIT, ONE, _at, _batch, _review, _revise
from test_signal_data_quality import db as db

import qp.api.main  # noqa: F401
from qp.api.chain import chain_decisions
from qp.api.signals import etf_pool
from qp.models.chain import ChainAttempt, ChainDecision, ChainOutcome
from qp.models.signals import DecisionOutcome, TargetDecision
from qp.signals import attribution, chain, chain_compare, chain_import, chain_snapshot, chain_window, watchdog

# Use the first reporting day after the synthetic import and withdrawal.
AFTER_IMPORT = EXIT + ONE


def _publish_v1(db, monkeypatch, day):
    """The v1 writer hashed the envelope without IDs and persisted every checked UID."""
    assemble = chain_snapshot._snapshot_body

    def old_body(*args, **kwargs):
        body, items = assemble(*args, **kwargs)
        del body["eod_run_ids"]
        return body, items

    with monkeypatch.context() as patch:
        patch.setattr(chain_snapshot, "_snapshot_body", old_body)
        patch.setattr(chain_snapshot, "SNAPSHOT_GENERATOR", "qp-chain.v1", raising=False)
        published = chain.build_snapshot(db, business_date=day, now=_at(day, 17))
    assert published["ok"] and "eod_run_ids" not in published["body"]
    return published


def test_upgrade_preserves_provable_first_five_sessions_and_readers(db, monkeypatch):
    monkeypatch.setenv("QP_CHAIN_READS", "1")
    monkeypatch.setenv("QP_CHAIN_READS_FALLBACK", "1")
    days = [DAY + k * ONE for k in range(10) if (DAY + k * ONE).weekday() < 5][:6]
    for day in days[:5]:
        _batch(db, day=day, count=3)
        _publish_v1(db, monkeypatch, day)
    _batch(db, day=days[-1], count=3)
    assert chain.build_snapshot(db, business_date=days[-1], now=_at(days[-1], 17))["ok"]
    assert chain_compare.compare(db, days[-1])["ok"]
    window = chain_window.report(db, now=_at(days[-1], 18))
    assert (window["verdict"], window["days_pass"]) == ("PASS", 5)
    pool = etf_pool(date=DAY.isoformat(), db=db)
    assert pool["counts"] == {"allowed": 3}
    assert not pool["stale_or_fallback"]
    assert chain_decisions(date=DAY, limit=200, offset=0, db=db)["total"] == 3
    # Provenance recovery must never rewrite the old evidence or digest.
    assert "eod_run_ids" not in chain_snapshot.latest_snapshot(db, DAY).body


@pytest.mark.parametrize("source,expected", [("timer", 15), ("manual", 0)])
def test_import_mirror_does_not_create_new_samples(db, source, expected):
    run = _batch(db, count=15, source=source)
    run.details = {"batch_source": source}
    _revise(db, run)
    cutoff = _at(AFTER_IMPORT, 15)
    before = chain_snapshot.collection_counts(db, cutoff)
    original = attribution.report(db, as_of=AFTER_IMPORT)
    assert before["matured"] == expected
    assert chain_import.import_history(db, since=DAY, apply=True, now=_at(EXIT, 18))["new_decisions"] == 15
    db.flush()
    after = chain_snapshot.collection_counts(db, cutoff)
    revised = attribution.report(db, as_of=AFTER_IMPORT)
    assert after["matured"] == expected
    assert after == before
    assert revised["eligible"]["n"] == original["eligible"]["n"]
    assert revised["sample"]["legacy_matured"] == 0


def test_later_import_does_not_erase_unchained_timer_report(db):
    run = _batch(db, source="unchained", count=30)
    run.details = {"batch_source": "timer"}
    _revise(db, run)
    for outcome in db.scalars(select(DecisionOutcome).join(TargetDecision).where(TargetDecision.run_id == run.run_id)):
        outcome.details = {
            **outcome.details,
            "collected_at": _at(EXIT, 16).isoformat(),
            "calendar_ref": f"market.trading_day:qp:20:{ENTRY}:{EXIT}",
        }
    db.flush()
    before = watchdog.outcome_summary(db, as_of=EXIT)
    assert before["sample_size"] == 30
    assert chain_import.import_history(db, since=DAY, apply=True, now=_at(EXIT + ONE, 17))["new_decisions"] == 30
    db.flush()
    assert watchdog.outcome_summary(db, as_of=EXIT) == before
    assert watchdog.outcome_summary(db, as_of=EXIT + ONE)["sample_size"] == 30
    # A real correction appended *after* import must still shadow the old fill,
    # without suppressing the other 29 independent targets of this same run.
    attempt = db.scalars(select(ChainAttempt).where(ChainAttempt.run_id == run.run_id)).first()
    assert chain.append_outcome_revision(
        db,
        decision_uid=attempt.decision_uid,
        source_attempt_id=attempt.attempt_id,
        horizon=20,
        expected=EXIT,
        as_of=EXIT + 2 * ONE,
        now=_at(EXIT + 2 * ONE, 17),
        row={"fill_status": "unfilled", "fill_reason": "price_basis_conflict"},
    )
    assert watchdog.outcome_summary(db, as_of=EXIT + ONE)["sample_size"] == 30
    assert watchdog.outcome_summary(db, as_of=EXIT + 2 * ONE)["sample_size"] == 29


def test_import_mirror_cannot_resurrect_withdrawn_fills(db):
    run = _batch(db, count=30)
    run.details = {"batch_source": "timer"}
    _revise(db, run)
    assert chain_import.import_history(db, since=DAY, apply=True, now=_at(EXIT, 17))["new_outcomes"] == 30
    fills = list(
        db.scalars(
            select(ChainOutcome)
            .join(ChainDecision)
            .where(ChainDecision.origin == "native", ChainOutcome.result_state == "matured")
        )
    )
    assert len(fills) == 30
    for fill in fills:
        assert chain.append_outcome_revision(
            db,
            decision_uid=fill.decision_uid,
            source_attempt_id=fill.source_attempt_id,
            horizon=20,
            expected=EXIT,
            as_of=EXIT,
            now=_at(EXIT, 18),
            row={"fill_status": "unfilled", "fill_reason": "price_basis_conflict"},
        )
    collection = chain_snapshot.collection_counts(db, _at(AFTER_IMPORT, 16))
    report = attribution.report(db, as_of=AFTER_IMPORT)
    assert _review(db, AFTER_IMPORT)["events"]["matured_t20_events"] == 0
    assert watchdog.outcome_summary(db, as_of=AFTER_IMPORT)["sample_size"] == 0
    assert collection["matured"] == 0 and collection["invalid"] == 30
    assert report["eligible"]["n"] == report["executable"]["n"] == 0


def test_import_preserves_historical_states_and_filtering(db):
    _batch(db, source="legacy")
    assert chain_import.import_history(db, apply=True, since=DAY)["new_decisions"] == 1
    args = dict(date=DAY, limit=10, offset=0, db=db)
    (row,) = chain_decisions(**args)["rows"]
    assert row["origin"] == "migrated_v1"
    assert (row["data_state"], row["signal_state"], row["risk_state"]) == ("complete", "triggered", "allowed")
    assert chain_decisions(**args, state="triggered")["total"] == 1
    assert chain_decisions(**args, state="blocked")["total"] == 0


def test_legacy_snapshot_does_not_guess_between_identical_attempts(db, monkeypatch):
    _batch(db)
    _batch(db, attempt=2)
    _publish_v1(db, monkeypatch, DAY)
    assert "snapshot_identity" in chain_compare.compare(db, DAY)["diffs"]
    assert chain_decisions(date=DAY, limit=20, offset=0, db=db)["total"] == 0


def test_legacy_snapshot_stays_on_published_attempt_after_later_retry(db, monkeypatch):
    first = _batch(db)
    _publish_v1(db, monkeypatch, DAY)
    _batch(db, attempt=2, finish=_at(DAY, 18), state="no_trigger")
    snapshot = chain_snapshot.latest_snapshot(db, DAY)
    assert chain_snapshot.snapshot_run_ids(db, snapshot) == [first.run_id]
    assert not chain_compare.compare(db, DAY)["ok"]
    rows = chain_decisions(date=DAY, limit=20, offset=0, db=db)["rows"]
    assert [row["signal_state"] for row in rows] == ["triggered"]


@pytest.mark.parametrize("source,expected", [("legacy", 1), ("manual", 0)])
def test_collection_keeps_real_history_but_excludes_unchained_manual_imports(db, source, expected):
    # A manual run with recording disabled has no native mirror to deduplicate.
    run = _batch(db, source="legacy" if source == "legacy" else "unchained")
    if source == "manual":
        run.details = {"batch_source": "manual"}
    _revise(db, run)
    chain_import.import_history(db, since=DAY, apply=True, now=_at(EXIT, 17))
    assert chain_snapshot.collection_counts(db, _at(AFTER_IMPORT))["matured"] == expected
    assert attribution.report(db, as_of=AFTER_IMPORT)["sample"]["legacy_matured"] == 1


def test_manual_job_cannot_displace_earlier_timer_in_natural_replay(db):
    from qp.models.ops import JobRun
    from qp.signals import chain_read, data_quality

    timer = _batch(db)
    old_manual = _batch(db, attempt=2)
    db.add(
        JobRun(
            job_name="signals.eod",
            trigger="api",
            status="succeeded",
            started_at=old_manual.started_at,
            finished_at=_at(DAY, 17),
            result={"run_id": old_manual.run_id},
        )
    )
    db.flush()
    rows = chain_read.decision_rows(db, horizon=20, as_of=DAY, natural_only=True)
    assert [row["run_id"] for row in rows] == [timer.run_id]
    assert data_quality.latest_run(db, DAY, chain_read.day_end(DAY)).run_id == timer.run_id
    # The terminal job artifact was not yet visible before 17:00.
    rows = chain_read.decision_rows(db, horizon=20, cutoff_at=_at(DAY, 17), natural_only=True)
    assert [row["run_id"] for row in rows] == [old_manual.run_id]


def test_unbound_state_on_native_uid_is_never_a_migration_fallback(db):
    from qp.models.chain import ChainState

    _batch(db)
    uid = db.scalar(select(ChainDecision.decision_uid))
    db.add(
        ChainState(
            state_id="stray",
            decision_uid=uid,
            aspect="signal",
            state="not_triggered",
            state_seq=2,
            observed_at=_at(DAY, 17),
            protocol_version=chain.PROTOCOL_VERSION,
        )
    )
    db.flush()
    (row,) = chain_decisions(date=DAY, limit=10, offset=0, db=db)["rows"]
    assert row["signal_state"] == "triggered"


@pytest.mark.parametrize("source", ["timer", "manual"])
def test_import_retry_does_not_relabel_an_earlier_sources_fill(db, source):
    # v1 used a single imported UID per (day, code), with unbound state and
    # outcome. A later attempt with no outcome must not inherit its predecessor's fill.
    original = _batch(db, source="timer" if source == "timer" else "unchained")
    original.details = {"batch_source": source}
    _revise(db, original)
    chain_import.import_history(db, since=DAY, apply=True, now=_at(EXIT, 17))
    retry = _batch(db, source="unchained", attempt=2, state="no_trigger")
    retry.details = {"batch_source": "timer"}
    chain_import.import_history(db, since=DAY, apply=True, now=_at(EXIT, 18))
    db.flush()
    expected = int(source == "timer")
    assert chain_snapshot.collection_counts(db, _at(AFTER_IMPORT))["matured"] == expected
    assert attribution.report(db, as_of=AFTER_IMPORT)["sample"]["legacy_matured"] == 0


@pytest.mark.parametrize("first_filled", [False, True])
def test_imported_retry_keeps_its_own_states_and_return(db, first_filled):
    first = _batch(db, source="unchained", state="allowed" if first_filled else "no_trigger")
    if first_filled:
        _revise(db, first)
    chain_import.import_history(db, since=DAY, apply=True, now=_at(EXIT, 17))
    second = _batch(db, source="unchained", attempt=2)
    _revise(db, second, negative=True)
    now = _at(EXIT, 18)
    for apply in (False, True):
        result = chain_import.import_history(db, since=DAY, apply=apply, now=now)
        assert result["new_outcomes"] == 1
    assert all(item["ok"] for item in result["reconcile"])
    assert chain_import.import_history(db, since=DAY, apply=True, now=now)["new_outcomes"] == 0
    (row,) = chain_decisions(date=DAY, limit=10, offset=0, db=db)["rows"]
    assert (row["data_state"], row["signal_state"], row["risk_state"]) == ("complete", "triggered", "allowed")
    assert row["verdict"] == "eligible"
    assert chain_snapshot.collection_counts(db, _at(AFTER_IMPORT))["matured"] == 1
    returns = attribution.report(db, as_of=AFTER_IMPORT)["eligible"]
    assert returns["n"] == 1 and returns["avg_net_return"] < 0
    before = chain_snapshot.collection_counts(db, _at(EXIT, 18))
    assert before["matured"] == int(first_filled)
