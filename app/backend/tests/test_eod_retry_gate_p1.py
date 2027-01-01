"""Snapshot gates should accept a real same-day retry, never a skipped job."""

import datetime as dt
from functools import partial

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session
from test_m4_eod import FakeFetcher, flat_bars, macro_ok, result, risk

from qp.jobs import signals
from qp.jobs.gates import CST
from qp.jobs.registry import JobContext
from qp.models.market import TradingDay
from qp.models.ops import JobRun
from qp.models.signals import EodRun
from qp.signals import eod
from qp.signals.universe import Target

NOW = dt.datetime(2031, 12, 12, 15, 55, tzinfo=CST)
DAY = NOW.date()
CODE = "512890"


@pytest.fixture
def ctx(engine, monkeypatch):
    monkeypatch.setenv("QP_JOB_GATES", "1")
    monkeypatch.setenv("QP_RECORD_CHAIN", "1")
    monkeypatch.setattr(signals, "now_cst", lambda: NOW)
    # Keep the generic gate on the same clock too. A fallback to that gate
    # must not pass a negative test just because the host date differs.
    monkeypatch.setattr(signals, "require_job_success", partial(signals.require_job_success, now=NOW))

    original = eod.create_run
    stamp = NOW

    def timed_run(*args, **kwargs):
        nonlocal stamp
        run = original(*args, **kwargs)
        stamp = NOW.replace(minute=30 if run.attempt_no == 1 else 48)
        run.started_at = stamp
        return run

    monkeypatch.setattr(eod, "create_run", timed_run)
    monkeypatch.setattr(eod, "now_utc", lambda: stamp + dt.timedelta(seconds=10))
    # Keep commits from different jobs inside a single rollback-only test transaction.
    with engine.connect() as conn:
        tx = conn.begin()
        with Session(conn) as session:
            session.execute(delete(JobRun).where(JobRun.job_name.in_(["signals.eod", "signals.eod_retry"])))
            session.merge(TradingDay(origin="qp", date=DAY, is_open=True, source="test"))
            session.commit()
        yield JobContext(conn, 1, "test", "timer")
        tx.rollback()


def _job(ctx, name, outcome, minute):
    at = NOW.replace(minute=minute)
    with Session(ctx.engine, expire_on_commit=False) as session:
        job = JobRun(
            job_name=name,
            trigger=ctx.trigger,
            started_at=at,
            finished_at=at + dt.timedelta(seconds=30),
            status="succeeded" if outcome["ok"] else "failed",
            result=outcome,
        )
        session.add(job)
        session.commit()
        return job.id


def _offline_attempts(monkeypatch):
    responses = iter([result([]), result(flat_bars(DAY))])

    def offline_eod(session, **kwargs):
        return eod.run_eod(
            session,
            fetcher=FakeFetcher({CODE: next(responses)}),
            macro_slice=macro_ok(DAY),
            risk_state=risk(),
            targets=[Target(CODE, "test", "test")],
            **kwargs,
        )

    monkeypatch.setattr(signals, "run_eod", offline_eod)


def _recovery(ctx, monkeypatch):
    _offline_attempts(monkeypatch)
    first = signals.eod_job(ctx)
    assert not first["ok"] and first["outcome"] == "data_unavailable"
    _job(ctx, "signals.eod", first, 30)
    retry = signals.eod_retry_job(ctx)
    assert retry["retried"] and retry["status"] == "success"
    return retry


@pytest.mark.parametrize("trigger", ["manual", "api"])
def test_non_timer_eod_and_retry_are_separate_manual_batches(ctx, monkeypatch, trigger):
    _offline_attempts(monkeypatch)
    ctx.trigger = trigger
    first = signals.eod_job(ctx)
    retry = signals.eod_retry_job(ctx)
    assert first["record_chain"]["batch_key"].startswith("manual:")
    assert retry["record_chain"]["batch_key"].startswith("manual:")
    assert first["record_chain"]["batch_key"] != retry["record_chain"]["batch_key"]


def test_manual_failure_cannot_trigger_a_scheduled_first_run(ctx, monkeypatch):
    _offline_attempts(monkeypatch)
    ctx.trigger = "manual"
    assert not signals.eod_job(ctx)["ok"]
    ctx.trigger = "timer"
    assert not signals.eod_retry_job(ctx)["retried"]


def test_manual_job_record_cannot_authorize_snapshot(ctx, monkeypatch):
    retry = _recovery(ctx, monkeypatch)
    ctx.trigger = "manual"
    _job(ctx, "signals.eod_retry", retry, 48)
    ctx.trigger = "timer"
    assert signals.chain_snapshot_job(ctx)["blocked"] == "upstream_gate"


def test_snapshot_accepts_recovered_eod_and_retains_retry_evidence(ctx, monkeypatch):
    retry = _recovery(ctx, monkeypatch)
    job_id = _job(ctx, "signals.eod_retry", retry, 48)
    snapshot = signals.chain_snapshot_job(ctx)
    assert snapshot["ok"], snapshot
    assert snapshot["snapshot_id"]
    assert snapshot["upstream_gate"]["upstream"] == "signals.eod_retry"
    assert snapshot["upstream_gate"]["upstream_run_id"] == job_id


@pytest.mark.parametrize("invalid", ["skipped", "stale", "future", "missing", "failed", "superseded"])
def test_snapshot_blocks_invalid_retry(ctx, monkeypatch, invalid):
    retry = _recovery(ctx, monkeypatch)
    if invalid == "skipped":
        retry["retried"] = False
    elif invalid in ("stale", "future"):
        retry["decision_date"] = (DAY + dt.timedelta(days=1 if invalid == "future" else -1)).isoformat()
    elif invalid == "missing":
        retry.pop("run_id")
    elif invalid == "failed":
        with Session(ctx.engine) as session:
            session.get(EodRun, retry["run_id"]).status = "failed"
            session.commit()
    _job(ctx, "signals.eod_retry", retry, 48)
    if invalid == "superseded":
        _job(ctx, "signals.eod", {"ok": False, "decision_date": DAY.isoformat()}, 50)
    snapshot = signals.chain_snapshot_job(ctx)
    assert not snapshot["ok"] and snapshot["blocked"] == "upstream_gate"


def test_successful_noop_is_not_an_eod_artifact(ctx):
    _job(ctx, "signals.eod", {"ok": True, "decision_date": DAY.isoformat(), "status": "skipped"}, 30)
    _job(ctx, "signals.eod_retry", {"ok": True, "retried": False}, 48)
    snapshot = signals.chain_snapshot_job(ctx)
    assert not snapshot["ok"] and snapshot["blocked"] == "upstream_gate"
    assert snapshot["gate"]["reason"] == "upstream_eod_invalid"


def test_noop_retry_preserves_genuine_first_run_success(ctx, monkeypatch):
    def offline_eod(session, **kwargs):
        return eod.run_eod(
            session,
            fetcher=FakeFetcher({CODE: result(flat_bars(DAY))}),
            macro_slice=macro_ok(DAY),
            risk_state=risk(),
            targets=[Target(CODE, "test", "test")],
            **kwargs,
        )

    monkeypatch.setattr(signals, "run_eod", offline_eod)
    first = signals.eod_job(ctx)
    job_id = _job(ctx, "signals.eod", first, 30)
    noop = signals.eod_retry_job(ctx)
    assert not noop["retried"]
    _job(ctx, "signals.eod_retry", noop, 48)
    snapshot = signals.chain_snapshot_job(ctx)
    assert snapshot["ok"] and snapshot["snapshot_id"]
    assert snapshot["upstream_gate"]["upstream_run_id"] == job_id
    assert snapshot["upstream_gate"]["eod_run_id"] == first["run_id"]
    assert snapshot["upstream_gate"]["batch_key"] == first["record_chain"]["batch_key"]


@pytest.mark.parametrize(
    "invalid",
    ["no_chain", "wrong_batch", "aged", "tomorrow", "failed_count", "other_date", "incomplete", "stale_run"],
)
def test_snapshot_checks_actual_timer_batch_and_execution_time(ctx, monkeypatch, invalid):
    with monkeypatch.context() as patch:
        if invalid == "no_chain":
            patch.setenv("QP_RECORD_CHAIN", "0")
        retry = _recovery(ctx, patch)
    if invalid == "wrong_batch":
        retry["record_chain"]["batch_key"] = "manual:wrong-batch"
    job_id = _job(ctx, "signals.eod_retry", retry, 48)
    with Session(ctx.engine) as session:
        if invalid in ("aged", "tomorrow"):
            job = session.get(JobRun, job_id)
            offset = dt.timedelta(hours=-9) if invalid == "aged" else dt.timedelta(days=1)
            job.started_at += offset
            job.finished_at += offset
        run = session.get(EodRun, retry["run_id"])
        if invalid == "failed_count":
            run.failed_count = 1
        if invalid == "other_date":
            run.data_date = DAY - dt.timedelta(days=1)
        if invalid == "incomplete":
            run.target_count += 1
        if invalid == "stale_run":
            run.started_at -= dt.timedelta(days=1)
            run.finished_at -= dt.timedelta(days=1)
        session.commit()
    snapshot = signals.chain_snapshot_job(ctx)
    assert not snapshot["ok"] and snapshot["blocked"] == "upstream_gate"


def test_closed_session_skips_snapshot_and_still_rejects_eod_as_gate_evidence(ctx, monkeypatch):
    retry = _recovery(ctx, monkeypatch)
    _job(ctx, "signals.eod_retry", retry, 48)
    with Session(ctx.engine) as session:
        session.merge(TradingDay(origin="qp", date=DAY, is_open=False, source="test"))
        session.commit()
    assert not signals._gate(ctx, "signals.eod", expected_date=DAY, require_chain=True)["ok"]
    assert signals.chain_snapshot_job(ctx) == {
        "ok": True,
        "skipped": "non_trading_day",
        "business_date": DAY.isoformat(),
        "calendar_source": "qp_calendar",
    }


def test_recovery_compares_snapshot_to_successful_attempt_only(ctx, monkeypatch):
    retry = _recovery(ctx, monkeypatch)
    _job(ctx, "signals.eod_retry", retry, 48)
    comparison = signals.chain_snapshot_job(ctx)["compare"]
    assert comparison["ok"], comparison
    assert comparison["legacy"]["checked"] == 1
    assert comparison["legacy"]["runs"] == 2


@pytest.mark.parametrize("source", ["manual", "legacy"])
def test_eod_gate_rejects_mislinked_non_timer_artifact_even_without_chain(ctx, monkeypatch, source):
    retry = _recovery(ctx, monkeypatch)
    _job(ctx, "signals.eod_retry", retry, 48)
    with Session(ctx.engine) as session:
        run = session.get(EodRun, retry["run_id"])
        if source == "manual":
            run.details = {**run.details, "batch_source": "manual"}
        else:
            run.legacy_run_id = "legacy-from-another-run"
        session.commit()
    assert not signals._gate(ctx, "signals.eod", expected_date=DAY)["ok"]


def test_snapshot_rechecks_run_identity_if_same_batch_changes_after_gate(ctx, monkeypatch):
    from sqlalchemy import select

    from qp.models.chain import ChainSnapshot

    retry = _recovery(ctx, monkeypatch)
    _job(ctx, "signals.eod_retry", retry, 48)
    original = signals._gate

    def concurrent_attempt(*args, **kwargs):
        gate = original(*args, **kwargs)
        assert gate["ok"]
        with Session(ctx.engine) as session:
            newer = eod.run_eod(
                session,
                decision_date=DAY,
                fetcher=FakeFetcher({CODE: result(flat_bars(DAY))}),
                macro_slice=macro_ok(DAY),
                risk_state=risk(),
                targets=[Target(CODE, "test", "test")],
                batch_source="timer",
            )
            assert newer["status"] == "success" and newer["run_id"] != gate["eod_run_id"]
            assert newer["record_chain"]["batch_key"] == gate["batch_key"]
            session.commit()
        return gate

    monkeypatch.setattr(signals, "_gate", concurrent_attempt)
    out = signals.chain_snapshot_job(ctx)
    assert not out["ok"] and out["blocked"] == "upstream_gate"
    with Session(ctx.engine) as session:
        assert session.scalar(select(ChainSnapshot).where(ChainSnapshot.business_date == DAY)) is None


@pytest.mark.parametrize(
    ("status", "minute", "new_run", "allowed"),
    [
        ("running", 50, "failed", False),
        ("running", 47, "failed", False),
        ("failed", 47, "failed", False),
        ("succeeded", 47, "skipped", False),
        ("skipped_locked", 50, None, True),
        ("skipped_dup", 50, None, True),
    ],
)
def test_gate_checks_actual_attempt_order_when_eod_jobs_overlap(ctx, monkeypatch, status, minute, new_run, allowed):
    retry = _recovery(ctx, monkeypatch)
    _job(ctx, "signals.eod_retry", retry, 48)
    # EOD and retry take different job locks. Job start order need not
    # match the order in which the EOD attempts reach the database.
    with Session(ctx.engine) as session:
        at = NOW.replace(minute=minute)
        session.add(
            JobRun(
                job_name="signals.eod",
                trigger="timer",
                status=status,
                started_at=at,
                finished_at=None if status == "running" else NOW,
                result={},
            )
        )
        if new_run:
            session.add(
                EodRun(
                    decision_date=DAY,
                    data_date=DAY,
                    attempt_no=3,
                    status=new_run,
                    started_at=NOW.replace(minute=50),
                    finished_at=NOW,
                    details={"batch_source": "timer"},
                )
            )
        session.commit()
    gate = signals._gate(ctx, "signals.eod", expected_date=DAY)
    assert gate["ok"] is allowed, gate
