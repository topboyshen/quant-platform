"""The review reads timer evidence at the daily Shanghai cutoff, never the current live feed."""

import datetime as dt
import json

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from qp.models.market import TradingDay
from qp.models.ops import JobRun
from qp.models.signals import RuleShadowOutcome, RuleShadowSignal
from qp.signals import rule_shadow_review as audit

DAY = dt.date(2042, 3, 3)  # Monday
NEXT = DAY + dt.timedelta(days=1)


@pytest.fixture
def db(engine):
    # Uncommitted fixtures are discarded when the session closes.
    with Session(engine) as session:
        session.add(TradingDay(origin="qp", date=DAY, is_open=True, source="test"))
        yield session


def run(db, date=DAY, *, job=audit.GENERATE, trigger="timer", clock=None, status="succeeded", **fields):
    if job == audit.GENERATE:
        clock = clock or dt.time(15, 37)
        data = dict(
            day=date.isoformat(),
            checked=40,
            expected=40,
            failed=0,
            no_bar=0,
            insufficient_history=0,
            invalid_volume=0,
            issues=[],
            skipped_cooldown=0,
            triggered=0,
            inserted=0,
            upstream_gate={"ok": True, "eod_run_id": 91},
        )
    else:
        clock = clock or dt.time(16, 17)
        data = dict(
            as_of=date.isoformat(),
            failed=0,
            benchmark_ok=True,
            waiting_data=0,
            data_gap_count=0,
            remaining=0,
            failures=[],
            data_gaps=[],
        )
    start = dt.datetime.combine(date, clock, tzinfo=audit.CST)
    row = JobRun(
        job_name=job,
        trigger=trigger,
        status=status,
        started_at=start,
        finished_at=start + dt.timedelta(seconds=50),
        result={"ok": True, **data, **fields},
    )
    db.add(row)
    db.flush()
    return row


def signal(db, job, code="510300", **detail):
    row = RuleShadowSignal(
        rule_version=audit.V2_RULE,
        signal_type=audit.V2_SIGNAL_TYPE,
        decision_date=DAY,
        code=code,
        recorded_at=job.started_at + dt.timedelta(seconds=10),
        detail={"generation_job_id": job.id, "eod_run_id": 91, **detail},
    )
    db.add(row)
    db.flush()
    return row


def report(db, end=DAY):
    return audit.review(db, start=DAY, end=end, now=dt.datetime.combine(end, dt.time(9), tzinfo=dt.UTC))


def test_cutoff_excludes_today_before_1700_and_ignores_manual_jobs(db):
    run(db, trigger="manual")
    run(db, job=audit.COLLECT, clock=dt.time(17, 1))
    early = dt.datetime.combine(DAY, dt.time(8, 59, 59), tzinfo=dt.UTC)
    pending = audit.review(db, start=DAY, end=DAY, now=early)
    assert pending["status"] == "pending" and not pending["days"]
    result = report(db)
    assert result["status"] == "issues" and result["summary"]["missing_days"] == 1
    assert result["days"][0]["generation"] == result["days"][0]["outcomes"] == "missing"


def test_noop_retry_preserves_primary_and_cooldown_is_a_trigger(db):
    primary = run(db, triggered=1, skipped_cooldown=1)
    run(db, clock=dt.time(16), skipped="already_covered", covered_by_job_id=primary.id)
    run(db, job=audit.COLLECT)
    result = report(db)
    assert result["status"] == "healthy"
    assert result["days"][0]["generation_job_id"] == primary.id
    assert result["summary"]["new_samples"] == result["summary"]["zero_trigger_days"] == 0
    assert result["summary"]["recovered_days"] == 0
    assert result["days"][0]["attempts"][1]["skipped"] == "already_covered"


def test_noop_with_wrong_eod_cannot_certify_coverage(db):
    primary = run(db)
    run(
        db,
        clock=dt.time(16),
        skipped="already_covered",
        covered_by_job_id=primary.id,
        upstream_gate={"ok": True, "eod_run_id": 92},
    )
    run(db, job=audit.COLLECT)
    result = report(db)
    assert result["status"] == "issues"
    assert "invalid_coverage" in result["days"][0]["attempts"][1]["errors"]


def test_legacy_timer_and_missing_primary_are_visible(db):
    legacy = run(db, job=audit.COLLECT)
    legacy.result = {"as_of": DAY.isoformat(), "ok": True, "benchmark_ok": True}
    run(db, clock=dt.time(16))
    result = report(db)
    assert result["status"] == "issues"
    assert result["summary"]["missing_days"] == result["summary"]["failed_days"] == 1
    assert {"reason": "primary_missing"} in result["days"][0]["issues"]
    assert "waiting_data" in result["days"][0]["attempts"][1]["errors"]


def test_recovery_retains_failure_diagnostics_and_excludes_rebound_and_manual_samples(db):
    issue = {"code": "510300", "reason": "invalid_volume"}
    run(db, status="blocked", checked=39, invalid_volume=1, issues=[issue], ok=False)
    manual = run(db, trigger="manual", triggered=1, inserted=1)
    retry = run(db, clock=dt.time(16), triggered=2, inserted=1, bound=1)
    run(db, job=audit.COLLECT)
    signal(db, retry)
    signal(db, retry, "510500", generation_job_id=None)
    signal(db, manual, "159915")
    result = report(db)
    assert result["status"] == "healthy"
    assert result["summary"]["recovered_days"] == result["summary"]["new_samples"] == 1
    assert result["summary"]["failed_days"] == 0
    assert result["days"][0]["attempts"][0]["issues"] == [issue]
    assert result["summary"]["immature"] == 5


@pytest.mark.parametrize(
    "bad",
    [
        {"checked": 39},
        {"expected": 39},
        {"no_bar": 1},
        {"failed": 1},
        {"insufficient_history": 1},
        {"invalid_volume": 1},
        {"ok": False},
        {"upstream_gate": {}},
        {"upstream_gate": {"eod_run_id": 91}},
        {"issues": None},
        {"skipped_cooldown": 1},
        {"error": "calendar_day_unknown"},
        {"day": NEXT.isoformat()},
    ],
)
def test_incomplete_timer_is_never_a_quiet_day(db, bad):
    run(db, **bad)
    run(db, job=audit.COLLECT, remaining=1)
    day = report(db)["days"][0]
    assert day["generation"] == day["outcomes"] == "failed"
    assert day["zero_trigger"] is False


@pytest.mark.parametrize(
    "bad",
    [
        {"benchmark_ok": False},
        {"waiting_data": 1},
        {"data_gap_count": 1},
        {"failures": None},
        {"failed": 1},
        {"benchmark_error": "no_bars"},
    ],
)
def test_collection_requires_positive_evidence_even_when_job_succeeded(db, bad):
    run(db)
    run(db, job=audit.COLLECT, **bad)
    result = report(db)
    assert result["status"] == "issues"
    assert result["summary"]["failed_days"] == 1
    assert result["days"][0]["outcomes"] == "failed"


def test_wrong_eod_cannot_supply_a_sample(db):
    primary = run(db, triggered=1, inserted=1)
    signal(db, primary, eod_run_id=999)
    run(db, job=audit.COLLECT)
    result = report(db)
    assert result["status"] == "issues" and result["summary"]["new_samples"] == 0
    assert result["days"][0]["issues"][0]["reason"] == "sample_binding_mismatch"


def test_due_windows_use_open_days_and_reject_late_or_inconsistent_outcomes(db):
    primary = run(db, triggered=4, inserted=4)
    run(db, job=audit.COLLECT)
    due = NEXT + dt.timedelta(days=1)
    db.add_all(
        [
            TradingDay(origin="qp", date=NEXT, is_open=False, source="test"),
            TradingDay(origin="qp", date=due, is_open=True, source="test"),
        ]
    )
    run(db, due)
    collector = run(db, due, job=audit.COLLECT)
    for i, code in enumerate(("510300", "510500", "159915", "588000")):
        sample = signal(db, primary, code)
        if i == 3:
            continue
        db.add(
            RuleShadowOutcome(
                signal_id=sample.id,
                horizon_sessions=1,
                fill_status="filled",
                fill_reason="next_session_open",
                return_convention=audit.RETURN_CONVENTION_VERSION,
                entry_date=due,
                exit_date=NEXT if i == 1 else due,
                net_return=0.0,
                details={"window_basis": "calendar"},
                created_at=collector.started_at + dt.timedelta(minutes=60 if i == 2 else 0),
            )
        )
    result = report(db, end=due)
    totals = result["summary"]
    assert result["status"] == "issues"
    assert (totals["trading_days"], totals["zero_trigger_days"]) == (2, 1)
    assert (totals["due"], totals["settled"], totals["immature"]) == (4, 1, 16)
    assert (totals["missing_outcomes"], totals["invalid_outcomes"]) == (2, 1)
    assert {i["code"] for i in result["days"][1]["issues"]} == {"510500", "159915", "588000"}


def test_ten_session_window_cannot_mature_ten_session_outcome(db):
    sample = signal(db, run(db, triggered=1, inserted=1))
    run(db, job=audit.COLLECT)
    sessions = [DAY + dt.timedelta(days=i) for i in range(12) if i % 7 < 5]
    for horizon, day in enumerate(sessions[1:], 1):
        db.add(TradingDay(origin="qp", date=day, is_open=True, source="test"))
        run(db, day)
        collector = run(db, day, job=audit.COLLECT)
        if horizon in (1, 3, 5):
            db.add(
                RuleShadowOutcome(
                    signal_id=sample.id,
                    horizon_sessions=horizon,
                    fill_status="unfilled",
                    fill_reason="limit_up_no_executable_liquidity",
                    return_convention=audit.RETURN_CONVENTION_VERSION,
                    entry_date=NEXT,
                    details={"window_basis": "calendar"},
                    created_at=collector.started_at,
                )
            )
    result = report(db, end=sessions[-1])
    assert result["status"] == "healthy"
    totals = result["summary"]
    assert (totals["trading_days"], totals["due"], totals["settled"], totals["immature"]) == (10, 3, 3, 2)


def test_unknown_weekday_does_not_shift_maturity(db):
    signal(db, run(db, triggered=1, inserted=1))
    run(db, job=audit.COLLECT)
    third = NEXT + dt.timedelta(days=1)
    db.add(TradingDay(origin="qp", date=third, is_open=True, source="test"))
    run(db, third)
    run(db, third, job=audit.COLLECT)
    result = report(db, end=third)
    assert result["status"] == "issues" and result["calendar_unknown"] == [NEXT.isoformat()]
    assert result["summary"]["unknown_horizons"] == 5 and result["summary"]["due"] == 0


def test_cli_uses_read_only_snapshot(engine, monkeypatch, capsys):
    original = audit.review

    def check(session, **kwargs):
        assert session.scalar(text("SHOW transaction_read_only")) == "on"
        return original(session, **kwargs)

    monkeypatch.setattr(audit, "review", check)
    early = dt.datetime(2026, 12, 23, 16, 59, tzinfo=audit.CST)
    assert audit.main(["--start", "2026-12-23", "--end", "2027-01-06"], now=early) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "pending" and result["summary"]["trading_days"] == 0


@pytest.mark.parametrize(
    ("reason", "price", "conflict"),
    [
        ("limit_up_no_executable_liquidity", None, True),
        ("limit_down_no_executable_liquidity", 10, False),
        ("limit_down_no_executable_liquidity", 11, True),
        ("exit_bar_missing_or_suspended", None, False),
    ],
)
def test_review_distinguishes_entry_conflicts_from_blocked_exits(db, reason, price, conflict):
    sample = signal(db, run(db, triggered=1, inserted=1))
    run(db, job=audit.COLLECT)
    for n in (1, 2, 3):
        date = DAY + dt.timedelta(days=n)
        db.add(TradingDay(origin="qp", date=date, is_open=True, source="test"))
        run(db, date)
        collector = run(db, date, job=audit.COLLECT)
        if n != 2:
            db.add(
                RuleShadowOutcome(
                    signal_id=sample.id,
                    horizon_sessions=n,
                    entry_date=NEXT,
                    exit_date=date if n == 3 or price else None,
                    entry_price=10 if n == 3 else price,
                    fill_status="filled" if n == 3 else "unfilled",
                    fill_reason="next_session_open" if n == 3 else reason,
                    net_return=0.0 if n == 3 else None,
                    created_at=collector.started_at,
                    return_convention=audit.RETURN_CONVENTION_VERSION,
                    details={"window_basis": "calendar"},
                )
            )
    result = report(db, end=DAY + dt.timedelta(days=3))
    assert result["status"] == ("issues" if conflict else "healthy")
    assert result["summary"]["invalid_outcomes"] == int(conflict)
    assert result["summary"]["settled"] == 2 - int(conflict)
    if conflict:
        assert result["days"][-1]["issues"] == [
            {"reason": "target_entry_conflict", "code": sample.code, "signal_id": sample.id, "horizon": 3}
        ]
