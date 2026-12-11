"""Upgrade, import and replay invariants for data persisted before PR #166."""

import datetime as dt

import pytest
from sqlalchemy import select
from test_go_live_gate import DAY, ENTRY, EXIT, ONE, _at, _batch, _gate, _revise
from test_go_live_gate import db as db

import qp.api.main  # noqa: F401
from qp.api.chain import chain_decisions
from qp.api.signals import etf_pool
from qp.models.chain import ChainDecision, ChainOutcome
from qp.models.signals import DecisionOutcome, TargetDecision
from qp.signals import attribution, chain, chain_compare, chain_import, chain_snapshot, chain_window, watchdog

# A replay after both the synthetic trades and the server's import timestamp.
AFTER_IMPORT = dt.date(2099, 1, 1)


def _publish_v1(db, monkeypatch, day):
    """The v1 writer hashed the envelope without IDs and persisted every checked UID."""
    assemble = chain_snapshot._snapshot_body

    def old_body(*args, **kwargs):
        body, items = assemble(*args, **kwargs)
        del body["eod_run_ids"]
        return body, items

    with monkeypatch.context() as patch:
        patch.setattr(chain_snapshot, "_snapshot_body", old_body)
        patch.setattr(chain_snapshot, "ENGINE_VERSION", "qp-chain.v1")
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
    before = chain_snapshot._cumulative_progress(db, cutoff)
    original = attribution.report(db, as_of=AFTER_IMPORT)
    assert before["matured"] == expected
    assert chain_import.import_history(db, since=DAY, apply=True, now=_at(EXIT, 18))["new_decisions"] == 15
    db.flush()
    after = chain_snapshot._cumulative_progress(db, cutoff)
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
    before = watchdog.validity_card(db, as_of=EXIT)
    assert before["sample_size"] == 30
    assert chain_import.import_history(db, since=DAY, apply=True, now=_at(EXIT + ONE, 17))["new_decisions"] == 30
    db.flush()
    assert watchdog.validity_card(db, as_of=EXIT) == before
    assert watchdog.validity_card(db, as_of=EXIT + ONE)["sample_size"] == 30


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
    progress = chain_snapshot._cumulative_progress(db, _at(AFTER_IMPORT, 16))
    report = attribution.report(db, as_of=AFTER_IMPORT)
    assert _gate(db, AFTER_IMPORT)["sample"]["matured_t20_events"] == 0
    assert watchdog.validity_card(db, as_of=AFTER_IMPORT)["sample_size"] == 0
    assert progress["matured"] == 0 and progress["invalid"] == 30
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
