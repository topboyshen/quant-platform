"""Daily verification counts should use only the scheduled, canonical attempt."""

import datetime as dt

from test_signal_data_quality import DAY, ENTRY, EXIT, ONE, _at, _batch, _revise
from test_signal_data_quality import db as db

from qp.signals import chain, chain_compare
from qp.signals.chain_base import scheduled_run


def _body(db, day=DAY):
    return chain.build_snapshot(db, business_date=day, now=_at(day, 18))["body"]


def test_collection_excludes_manual_batches_and_future_dates(db):
    _batch(db)
    _batch(db, source="manual", attempt=2)
    _batch(db, day=ENTRY)
    body = _body(db)
    collection = body["collection"]
    assert "threshold" not in collection and "stall_code" not in collection
    assert collection["eligible_total"] == collection["waiting"] == 1
    assert collection["last_new_eligible_date"] == DAY.isoformat()


def test_v3_rollback_client_reads_only_raw_collection_fields_from_stored_snapshot(db):
    from qp.api.chain import chain_snapshot

    _revise(db, _batch(db), collected=_at(EXIT, 15))
    _batch(db, day=EXIT)
    _body(db, EXIT)
    snapshot = chain_snapshot(date=EXIT, db=db)
    body = snapshot["body"]
    assert snapshot["generator_version"] == "qp-chain.snapshot.v3"
    assert snapshot["digest"] == chain.sha256_hex(chain.canonical_json(body))
    collection = body["collection"]
    legacy_fields = {
        "matured",
        "waiting",
        "expired_uncollected",
        "legacy_eligible",
        "last_new_eligible_date",
        "next_expected_maturity",
        "primary_horizon_sessions",
    }
    assert body["progress"] == {key: collection[key] for key in legacy_fields}
    assert body["progress"]["matured"] == body["progress"]["waiting"] == 1
    assert not {"threshold", "threshold_met", "stall_code", "verdict"}.intersection(collection)


def test_snapshot_does_not_inherit_previous_attempt_return(db):
    _revise(db, _batch(db))
    _batch(db, attempt=2)
    body = _body(db)
    assert body["sample"]["waiting_maturity"] == 1
    assert body["collection"]["waiting"] == 1
    assert body["collection"]["matured"] == 0


def test_snapshot_does_not_credit_unbound_native_return(db):
    _revise(db, _batch(db), unbound=True, collected=_at(EXIT, 15))
    _batch(db, day=EXIT, state="no_trigger")
    assert _body(db, EXIT)["collection"]["matured"] == 0


def test_invalid_result_remains_invalid_after_due_date(db):
    _revise(db, _batch(db), invalid=True)
    later = EXIT + 3 * ONE
    _batch(db, day=later, state="no_trigger")
    collection = _body(db, later)["collection"]
    assert collection["invalid"] == 1
    assert collection["expired_uncollected"] == 0


def test_late_registration_cannot_replace_canonical_signal_and_eligibility(db):
    _batch(db, finish=_at(DAY, 17))
    _batch(db, attempt=2, state="no_trigger")
    body = _body(db)
    assert body["funnel"]["triggered"] == body["funnel"]["admitted"] == 1
    assert body["collection"]["eligible_total"] == 1


def test_snapshot_replay_excludes_outcomes_not_yet_collected(db):
    _revise(db, _batch(db))
    body = _body(db)
    assert body["sample"]["waiting_maturity"] == 1
    assert body["collection"]["matured"] == 0


def test_snapshot_comparison_counts_only_scheduled_attempt_after_manual_rerun(db):
    _batch(db)
    _body(db)
    _batch(db, source="manual", attempt=2, state="no_trigger")
    assert scheduled_run(db, DAY, started_through=_at(DAY, 19)).attempt_no == 1
    comparison = chain_compare.compare(db, DAY)
    assert comparison["ok"]
    assert comparison["legacy"]["checked"] == comparison["legacy"]["risk_allowed"] == 1


def test_collection_replays_revisions_at_the_intraday_snapshot_cutoff(db):
    run = _batch(db)
    _revise(db, run, collected=_at(EXIT, 15))
    _revise(db, run, collected=_at(EXIT, 15) + dt.timedelta(minutes=51), revision=3, invalid=True)
    _batch(db, day=EXIT, state="no_trigger")
    collection = _body(db, EXIT)["collection"]
    assert collection["matured"] == 1
    assert collection["invalid"] == 0


def test_collection_does_not_credit_a_wrong_horizon_fill(db):
    _revise(db, _batch(db), collected=_at(EXIT, 15), exit_date=EXIT - ONE)
    _batch(db, day=EXIT, state="no_trigger")
    assert _body(db, EXIT)["collection"]["matured"] == 0
