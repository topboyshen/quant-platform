"""Ledger provenance in the isolated test database. No vendor requests or jobs."""

import datetime as dt

import pytest
from sqlalchemy import select
from test_signal_data_quality import DAY, ENTRY, EXIT, ONE, _at, _batch
from test_signal_data_quality import db as db

from qp.models.chain import ChainAttempt, ChainOutcome, ChainUniverseMember
from qp.models.ops import JobRun
from qp.models.signals import DecisionOutcome, EodRun, TargetDecision
from qp.signals import chain
from qp.signals.account_ledger import build_ledger
from qp.signals.chain_base import session_window_ref
from qp.signals.ledger_source import read_ledger_source
from qp.signals.return_convention import RETURN_CONVENTION_VERSION, compute_ledger


def _close(db, **kwargs):
    run = _batch(db, **kwargs)
    run.data_date = run.decision_date
    db.flush()
    return run


def _decision(db, run):
    return db.scalar(select(TargetDecision).where(TargetDecision.run_id == run.run_id))


def _record(db, run, h, *, rev=2, unbound=False, **updates):
    attempt = db.scalar(select(ChainAttempt).where(ChainAttempt.run_id == run.run_id))
    day = ENTRY if h == 1 else EXIT
    net = compute_ledger(1, 1.05, notional=100_000).net_return
    bench = compute_ledger(2, 2, notional=100_000).net_return
    values = dict(
        outcome_uid=f"oc_ledger_{attempt.attempt_id}_{h}_{rev}",
        decision_uid=attempt.decision_uid,
        source_attempt_id=None if unbound else attempt.attempt_id,
        source_kind="native",
        source_ref=session_window_ref(h, ENTRY, day),
        horizon_sessions=h,
        revision=rev,
        expected_maturity_date=day,
        evaluation_as_of=day,
        created_at=_at(day),
        entry_date=ENTRY,
        exit_date=day,
        entry_fill=1.0,
        exit_fill=1.05,
        execution_state="filled",
        result_state="matured",
        fill_reason="next_session_open",
        net_return=net,
        benchmark_return=bench,
        excess_return=net - bench,
        return_convention=RETURN_CONVENTION_VERSION,
    )
    values.update(updates)
    outcome = ChainOutcome(**values)
    db.add(outcome)
    db.flush()
    return outcome


def _row(db, now):
    (row,) = read_ledger_source(db, now=now)["rows"]
    return row


def test_only_visible_scheduled_attempts_keep_individual_weekly_reminders(db):
    legacy = _close(db, day=DAY - 2 * ONE, source="legacy")
    legacy.legacy_run_id = None
    _close(db, day=DAY - ONE, source="manual")
    run = _close(db, split="in_sample")
    _decision(db, run).reference_price_basis = "qfq"
    _close(db, attempt=2, source="manual")
    _close(db, day=ENTRY, signal_day=DAY)
    _close(db, day=EXIT)
    assert not read_ledger_source(db, now=_at(DAY))["rows"]
    result = read_ledger_source(db, now=_at(ENTRY, 17))
    assert result["coverage"] == dict(first_day=DAY, last_day=ENTRY, runs=2, incomplete_runs=0, invalid_sources=0)
    first, repeat = result["rows"]
    assert first["run_id"] == run.run_id
    assert first["reference_basis"] == "qfq"
    assert first["source"] == repeat["source"] == DAY
    assert first["decision_uid"] != repeat["decision_uid"]
    assert first["entry_date"] == ENTRY and first["reason"] == "entry_missing"
    assert repeat["state"] == "pending" and repeat["reason"] == "awaiting_open"


def test_job_identity_retry_and_invalid_source_coverage(db):
    manual = _close(db)
    db.add(
        JobRun(
            job_name="signals.eod",
            trigger="manual",
            status="succeeded",
            started_at=_at(DAY),
            finished_at=_at(DAY, 17),
            result={"run_id": manual.run_id},
        )
    )
    run = _close(db, day=ENTRY)
    stale = _decision(db, run)
    stale.raw_signals = [{"signal_type": "daily", "period": "D", "data_date": str(DAY)}]
    _close(db, day=EXIT)
    later = _close(db, day=EXIT, attempt=2)
    later.status = "failed"
    db.flush()
    result = read_ledger_source(db, now=_at(EXIT, 18))
    assert not result["rows"]
    assert result["coverage"] == dict(first_day=ENTRY, last_day=EXIT, runs=2, incomplete_runs=1, invalid_sources=1)


def test_first_open_and_t20_exit_require_visible_bound_revisions(db):
    run = _close(db)
    one = _record(db, run, 1)
    twenty = _record(db, run, 20)
    db.add(
        DecisionOutcome(
            decision_id=_decision(db, run).id,
            horizon_sessions=20,
            entry_date=ENTRY,
            exit_date=EXIT,
            fill_status="filled",
            benchmark_return=twenty.benchmark_return,
            return_convention=RETURN_CONVENTION_VERSION,
            details={
                "collected_at": _at(EXIT).isoformat(),
                "evaluation_as_of": EXIT.isoformat(),
                "benchmark_code": "510300",
                "benchmark_entry_open": 2.0,
                "benchmark_exit_close": 2.0,
            },
        )
    )
    db.flush()
    db.expire_all()  # read both sides at their persisted NUMERIC precision
    assert _row(db, _at(ENTRY, 9))["state"] == "pending"
    assert _row(db, _at(ENTRY, 10))["state"] == "unknown"
    holding = _row(db, _at(EXIT, 15))
    assert holding["state"] == "holding" and holding["entry_open"] == 1.0
    assert holding["outcome_uid"] == one.outcome_uid and holding["horizon"] == 1
    assert holding["expected_exit"] == EXIT and holding["exit_date"] is None
    assert holding["net_return"] is holding["benchmark_return"] is holding["benchmark_entry_open"] is None
    settled = _row(db, _at(EXIT).astimezone(dt.UTC))
    assert settled["state"] == "settled" and settled["outcome_uid"] == twenty.outcome_uid
    assert settled["entry_date"] == ENTRY and settled["exit_date"] == EXIT and settled["exit_close"] == 1.05
    assert (
        settled["benchmark_code"] == "510300"
        and settled["benchmark_entry_open"] == settled["benchmark_exit_close"] == 2
    )
    report = build_ledger(read_ledger_source(db, now=_at(EXIT)), now=_at(EXIT))
    assert report["counts"]["settled"] == report["account"]["matched"] == 1
    assert report["account"]["cash"] == 300000 + report["rows"][0]["net"]
    assert report["rows"][0]["benchmark"]["net"] < 0 < report["account"]["excess"]
    _record(db, run, 20, rev=3, created_at=_at(EXIT, 17), benchmark_return=-0.02)
    corrected = _row(db, _at(EXIT, 17))
    assert corrected["revision"] == 3 and corrected["benchmark_entry_open"] is None
    _record(db, run, 20, rev=4, unbound=True, created_at=_at(EXIT, 18))
    withdrawn = _row(db, _at(EXIT, 18))
    assert withdrawn["state"] == "holding" and withdrawn["reason"] == "exit_missing"
    assert withdrawn["exit_date"] is withdrawn["net_return"] is None
    assert _row(db, _at(EXIT)) == settled


@pytest.mark.parametrize(
    ("reason", "state"),
    [
        ("limit_up_no_executable_liquidity", "unfilled"),
        ("suspended_or_no_next_session_bar", "unfilled"),
        ("queue_uncertain", "unknown"),
        ("price_basis_conflict", "unknown"),
        ("limit_down_no_executable_liquidity", "holding"),
    ],
)
def test_uncertain_entries_are_not_fills_and_a_locked_exit_keeps_the_holding(db, reason, state):
    run = _close(db)
    _record(
        db,
        run,
        20,
        execution_state="unfilled",
        result_state="invalid",
        fill_reason=reason,
        entry_fill=1.0 if state == "holding" else None,
        source_ref=None,
        exit_fill=None,
        net_return=None,
    )
    result = _row(db, _at(EXIT))
    assert result["state"] == state and result["reason"] == reason
    assert (result["entry_open"] == 1.0) == (state == "holding")
    assert result["net_return"] is None and result["exit_date"] is None


def test_wrong_window_inconsistent_entry_and_later_retry_never_reuse_an_exit(db):
    run = _close(db)
    _record(db, run, 1)
    _record(db, run, 20, source_ref=session_window_ref(20, ENTRY, EXIT - ONE))
    result = _row(db, _at(EXIT))
    assert result["state"] == "holding" and result["reason"] == "exit_missing"
    _record(db, run, 20, rev=3, entry_fill=1.25)
    assert _row(db, _at(EXIT))["reason"] == "entry_conflict"
    retry = _close(db, attempt=2)
    result = _row(db, _at(EXIT))
    assert result["state"] == "unknown" and result["run_id"] == retry.run_id
    assert result["entry_open"] is None and result["exit_close"] is None


def test_past_expected_close_without_sale_remains_held_and_incomplete(db):
    run = _close(db)
    _record(db, run, 1)
    assert _row(db, _at(EXIT, 14))["reason"] == "awaiting_exit"
    assert _row(db, _at(EXIT, 15))["reason"] == "exit_missing"
    _record(
        db,
        run,
        20,
        result_state="expired_uncollected",
        execution_state="expired",
        entry_date=None,
        entry_fill=None,
        exit_date=None,
        exit_fill=None,
        net_return=None,
    )
    expired = _row(db, _at(EXIT + ONE))
    assert expired["reason"] == "exit_missing" and expired["state"] == "holding"
    assert expired["entry_open"] == 1 and expired["exit_close"] is None


def test_future_evaluation_and_premature_intraday_close_are_not_visible(db):
    run = _close(db)
    _record(db, run, 1)
    _record(db, run, 20, created_at=_at(EXIT, 10), evaluation_as_of=EXIT + ONE)
    assert _row(db, _at(EXIT, 16))["exit_date"] is None
    _record(db, run, 20, rev=3, created_at=_at(EXIT, 11))
    assert _row(db, _at(EXIT, 14))["exit_date"] is None
    assert _row(db, _at(EXIT, 16))["exit_date"] == EXIT
    with pytest.raises(ValueError, match="timezone"):
        read_ledger_source(db, now=dt.datetime.combine(EXIT, dt.time(17)))


def test_signal_not_available_before_open_cannot_buy_retroactively(db):
    late = _close(db, finish=_at(ENTRY, 10))
    _record(db, late, 1)
    row = _row(db, _at(ENTRY, 16))
    assert row["state"] == "unfilled" and row["reason"] == "late_reminder"
    assert row["entry_open"] is None


@pytest.mark.parametrize(
    "changed",
    [
        {"collected_at": _at(EXIT, 17).isoformat()},
        {"collected_at": "2026-12-11T16:00:00"},
        {"evaluation_as_of": (EXIT + ONE).isoformat()},
        {"calendar_ref": session_window_ref(20, ENTRY, EXIT - ONE)},
    ],
)
def test_benchmark_requires_visible_collection_and_matching_calendar(db, changed):
    run = _close(db)
    twenty = _record(db, run, 20)
    details = {
        "collected_at": _at(EXIT).isoformat(),
        "evaluation_as_of": EXIT.isoformat(),
        "benchmark_code": "510300",
        "benchmark_entry_open": 2,
        "benchmark_exit_close": 2,
        **changed,
    }
    db.add(
        DecisionOutcome(
            decision_id=_decision(db, run).id,
            horizon_sessions=20,
            entry_date=ENTRY,
            exit_date=EXIT,
            fill_status="filled",
            benchmark_return=twenty.benchmark_return,
            return_convention=RETURN_CONVENTION_VERSION,
            details=details,
        )
    )
    db.flush()
    db.expire_all()
    row = _row(db, _at(EXIT))
    assert row["state"] == "settled" and row["benchmark_entry_open"] is None


def test_extra_frozen_member_is_not_a_complete_pool(db):
    _close(db)
    member = db.scalar(select(ChainUniverseMember))
    db.add(ChainUniverseMember(universe_version=member.universe_version, code="extra"))
    db.flush()
    report = read_ledger_source(db, now=_at(DAY, 18))
    assert report["coverage"]["incomplete_runs"] == 1 and not report["rows"]


def test_blocked_decision_does_not_own_a_later_allowed_event(db):
    run = EodRun(
        decision_date=DAY,
        data_date=DAY,
        attempt_no=1,
        target_count=1,
        evaluated_count=1,
        status="success",
        started_at=_at(DAY),
        finished_at=_at(DAY),
        signal_count=1,
        blocked_signal_count=1,
    )
    db.add(run)
    db.flush()
    raw = dict(
        code="C000",
        decision_state="blocked",
        risk_action="blocked",
        data_status="ok",
        reason_code="risk_blocked",
        raw_trigger_count=1,
        raw_signals=[{"signal_type": "weekly_macd_golden_cross", "data_date": str(DAY)}],
    )
    db.add(TargetDecision(run_id=run.run_id, decision_date=DAY, **raw))
    db.flush()
    chain.register_run(db, run=run, run_status="success", decisions=[raw], source="timer", now=run.finished_at)
    later = _close(db, day=ENTRY, signal_day=DAY)
    report = read_ledger_source(db, now=_at(ENTRY, 17))
    assert report["coverage"]["incomplete_runs"] == 0
    (row,) = report["rows"]
    assert row["source"] == DAY and row["run_id"] == later.run_id


def test_unexplained_notification_counts_cannot_masquerade_as_complete(db):
    run = _close(db)
    run.signal_count = run.allowed_signal_count = 2
    db.flush()
    report = read_ledger_source(db, now=_at(DAY, 17))
    assert report["coverage"]["incomplete_runs"] == 1 and not report["rows"]
