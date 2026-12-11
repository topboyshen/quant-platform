"""Daily verification counts should use only the scheduled, canonical attempt."""

import datetime as dt

from test_go_live_gate import DAY, ENTRY, EXIT, ONE, _at, _batch, _revise
from test_go_live_gate import db as db

from qp.signals import chain, chain_window


def _body(db, day=DAY):
    return chain.build_snapshot(db, business_date=day, now=_at(day, 18))["body"]


def test_progress_excludes_manual_batches_and_future_dates(db):
    _batch(db)
    _batch(db, source="manual", attempt=2)
    _batch(db, day=ENTRY)
    progress = _body(db)["progress"]
    assert progress["eligible_total"] == progress["waiting"] == 1
    assert progress["last_new_eligible_date"] == DAY.isoformat()


def test_snapshot_does_not_inherit_previous_attempt_return(db):
    _revise(db, _batch(db))
    _batch(db, attempt=2)
    body = _body(db)
    assert body["sample"]["waiting_maturity"] == 1
    assert body["progress"]["waiting"] == 1
    assert body["progress"]["matured"] == 0


def test_snapshot_does_not_credit_unbound_native_return(db):
    _revise(db, _batch(db), unbound=True, collected=_at(EXIT, 15))
    _batch(db, day=EXIT, state="no_trigger")
    assert _body(db, EXIT)["progress"]["matured"] == 0


def test_invalid_result_remains_invalid_after_due_date(db):
    _revise(db, _batch(db), invalid=True)
    later = EXIT + 3 * ONE
    _batch(db, day=later, state="no_trigger")
    progress = _body(db, later)["progress"]
    assert progress["invalid"] == 1
    assert progress["expired_uncollected"] == 0


def test_late_registration_cannot_replace_canonical_signal_and_eligibility(db):
    _batch(db, finish=_at(DAY, 17))
    _batch(db, attempt=2, state="no_trigger")
    body = _body(db)
    assert body["funnel"]["triggered"] == body["funnel"]["admitted"] == 1
    assert body["progress"]["eligible_total"] == 1


def test_snapshot_replay_excludes_outcomes_not_yet_collected(db):
    _revise(db, _batch(db))
    body = _body(db)
    assert body["sample"]["waiting_maturity"] == 1
    assert body["progress"]["matured"] == 0


def test_window_counts_only_scheduled_attempt_after_manual_rerun(db):
    _batch(db)
    _body(db)
    _batch(db, source="manual", attempt=2, state="no_trigger")
    row = chain_window.report(db, start=DAY, end=DAY, sessions=1, now=_at(DAY, 19))["rows"][0]
    assert row["run_attempt"] == 1
    assert row["decisions"] == row["allowed"] == 1
    assert row["status"] == "PASS"


def test_progress_replays_revisions_at_the_intraday_snapshot_cutoff(db):
    run = _batch(db)
    _revise(db, run, collected=_at(EXIT, 15))
    _revise(db, run, collected=_at(EXIT, 15) + dt.timedelta(minutes=51), revision=3, invalid=True)
    _batch(db, day=EXIT, state="no_trigger")
    progress = _body(db, EXIT)["progress"]
    assert progress["matured"] == 1
    assert progress["invalid"] == 0


def test_progress_does_not_credit_a_wrong_horizon_fill(db):
    _revise(db, _batch(db), collected=_at(EXIT, 15), exit_date=EXIT - ONE)
    _batch(db, day=EXIT, state="no_trigger")
    assert _body(db, EXIT)["progress"]["matured"] == 0
