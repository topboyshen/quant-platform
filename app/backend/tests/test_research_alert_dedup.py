"""B4 regression tests: deduplicate research freeze failure and recovery alerts."""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

import qp.jobs.research  # noqa: F401  (register research jobs)
from qp.jobs import JOBS
from qp.jobs.alert_rules import evaluate_alerts
from qp.jobs.registry import JobSpec
from qp.models.notify import Outbox
from qp.models.ops import JobRun

NOW = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.UTC)
RESEARCH_JOBS = ("research.freeze_daily",)


def _clean(engine) -> None:
    with Session(engine) as session:
        session.execute(delete(Outbox).where(Outbox.dedup_key.like("ops.rule:%")))
        session.execute(
            delete(JobRun).where(
                JobRun.job_name.in_((*RESEARCH_JOBS, "research.dual_engine", "test.alert.job", "test.other.timer"))
            )
        )
        session.commit()


def _run(engine, name: str, status: str, *, trigger: str = "timer", result=None, day_offset: int = 0) -> int:
    stamp = NOW + dt.timedelta(days=day_offset)
    with Session(engine) as session:
        run = JobRun(
            job_name=name,
            status=status,
            trigger=trigger,
            started_at=stamp,
            finished_at=stamp,
            result=result if result is not None else {},
        )
        session.add(run)
        session.commit()
        return run.id


def _evaluate(engine, now: dt.datetime) -> list[str]:
    with Session(engine) as session:
        out = evaluate_alerts(session, 0, now=now)
        session.commit()
        return out["enqueued"]


def _outbox(engine, prefix: str) -> list[Outbox]:
    with Session(engine) as session:
        return list(session.scalars(select(Outbox).where(Outbox.dedup_key.like(f"{prefix}%")).order_by(Outbox.id)))


@pytest.mark.parametrize("job_name", RESEARCH_JOBS)
def test_research_failure_alerts_once_per_pair_and_mode_across_22_inspections(engine, monkeypatch, job_name):
    _clean(engine)
    monkeypatch.setenv("QP_NOTIFY_MODE", "shadow")
    older = _run(engine, job_name, "failed")
    newer = _run(engine, job_name, "blocked")
    try:
        enqueued: list[str] = []
        for index in range(22):
            enqueued.extend(_evaluate(engine, NOW + dt.timedelta(minutes=5 * index)))
        key = f"job_consecutive:{job_name}"
        rows = _outbox(engine, f"ops.rule:{key}:")
        assert enqueued.count(key) == 1
        assert len(rows) == 1
        assert rows[0].mode == "shadow" and rows[0].recipient == "ops"
        assert f"{older}/{'failed'}" in rows[0].body and f"{newer}/blocked" in rows[0].body

        # Same failure pair in live mode is a separate notification mode.
        monkeypatch.setenv("QP_NOTIFY_MODE", "live")
        live_once = _evaluate(engine, NOW + dt.timedelta(hours=3))
        assert live_once.count(key) == 1
        for index in range(21):
            assert key not in _evaluate(engine, NOW + dt.timedelta(hours=3, minutes=5 * (index + 1)))
        rows = _outbox(engine, f"ops.rule:{key}:")
        assert sorted(row.mode for row in rows) == ["live", "shadow"]
        assert len(_outbox(engine, "ops.rule:job_recovered:")) == 0
    finally:
        _clean(engine)


@pytest.mark.parametrize("job_name", RESEARCH_JOBS)
def test_new_timer_failure_pair_notifies_again_and_skipped_runs_do_not_change_pair(engine, monkeypatch, job_name):
    _clean(engine)
    monkeypatch.setenv("QP_NOTIFY_MODE", "shadow")
    first = _run(engine, job_name, "failed")
    second = _run(engine, job_name, "failed")
    key = f"job_consecutive:{job_name}"
    try:
        assert key in _evaluate(engine, NOW)
        assert key not in _evaluate(engine, NOW + dt.timedelta(minutes=5))
        # A new failed scheduled run changes the pair and notifies once more.
        third = _run(engine, job_name, "failed")
        assert key in _evaluate(engine, NOW + dt.timedelta(minutes=10))
        assert key not in _evaluate(engine, NOW + dt.timedelta(minutes=15))
        # skipped_dup / skipped_locked runs never count as failures or successes.
        _run(engine, job_name, "skipped_dup")
        _run(engine, job_name, "skipped_locked")
        assert key not in _evaluate(engine, NOW + dt.timedelta(minutes=20))
        rows = _outbox(engine, f"ops.rule:{key}:")
        assert len(rows) == 2
        assert f"{first}/failed then {second}/failed" in rows[0].body
        assert f"{second}/failed then {third}/failed" in rows[1].body
    finally:
        _clean(engine)


@pytest.mark.parametrize("job_name", RESEARCH_JOBS)
def test_only_scheduled_business_success_sends_one_recovery_notification(engine, monkeypatch, job_name):
    _clean(engine)
    monkeypatch.setenv("QP_NOTIFY_MODE", "shadow")
    failed = _run(engine, job_name, "failed")
    failed_newer = _run(engine, job_name, "failed", day_offset=1)
    key = f"job_consecutive:{job_name}"
    recovery_key = f"job_recovered:{job_name}"
    try:
        assert key in _evaluate(engine, NOW)
        # Manual backfill success and skipped scheduler attempts are not business recovery.
        _run(engine, job_name, "succeeded", trigger="manual", result={"ok": True})
        _run(engine, job_name, "skipped_dup", trigger="timer", result={})
        _run(engine, job_name, "skipped_locked", trigger="timer", result={})
        assert recovery_key not in _evaluate(engine, NOW + dt.timedelta(minutes=5))
        assert len(_outbox(engine, "ops.rule:job_recovered:")) == 0
        failure_rows = _outbox(engine, f"ops.rule:{key}:")
        assert len(failure_rows) == 1
        assert f"{failed}/failed" in failure_rows[0].body
        assert f"{failed_newer}/failed" in failure_rows[0].body

        # A scheduled successful business run sends exactly one recovery notification.
        success = _run(engine, job_name, "succeeded", trigger="timer", result={"ok": True})
        assert recovery_key in _evaluate(engine, NOW + dt.timedelta(minutes=10))
        for index in range(5):
            assert recovery_key not in _evaluate(engine, NOW + dt.timedelta(minutes=15 + index))
        recovered_rows = _outbox(engine, f"ops.rule:{recovery_key}:")
        assert len(recovered_rows) == 1
        assert recovered_rows[0].mode == "shadow"
        assert "recovered" in recovered_rows[0].body and str(success) in recovered_rows[0].body
        assert f"{failed_newer}/failed" in recovered_rows[0].body

        # Later scheduled successes do not repeat the recovery notification.
        _run(engine, job_name, "succeeded", trigger="timer", result={"ok": True})
        assert recovery_key not in _evaluate(engine, NOW + dt.timedelta(minutes=30))
        assert len(_outbox(engine, "ops.rule:job_recovered:")) == 1
    finally:
        _clean(engine)


def test_other_jobs_keep_hourly_consecutive_failure_notification_behavior(engine, monkeypatch):
    _clean(engine)
    monkeypatch.setenv("QP_NOTIFY_MODE", "shadow")
    JOBS["test.other.timer"] = JobSpec("test.other.timer", lambda _ctx: {}, "test", None, None)
    try:
        _run(engine, "test.other.timer", "failed")
        _run(engine, "test.other.timer", "failed")
        key = "job_consecutive:test.other.timer"
        assert key in _evaluate(engine, NOW)
        assert key not in _evaluate(engine, NOW + dt.timedelta(minutes=5))
        # Non-research jobs retain their hourly bucket dedup key.
        assert key in _evaluate(engine, NOW + dt.timedelta(hours=1))
        rows = _outbox(engine, f"ops.rule:{key}:")
        assert len(rows) == 2
        assert {row.dedup_key.split(":")[-1] for row in rows} == {
            NOW.strftime("%Y%m%dT%H"),
            (NOW + dt.timedelta(hours=1)).strftime("%Y%m%dT%H"),
        }
    finally:
        JOBS.pop("test.other.timer", None)
        _clean(engine)


@pytest.mark.parametrize("job_name", RESEARCH_JOBS)
def test_holiday_skip_is_not_business_recovery(engine, monkeypatch, job_name):
    _clean(engine)
    monkeypatch.setenv("QP_NOTIFY_MODE", "shadow")
    _run(engine, job_name, "failed")
    _run(engine, job_name, "failed", day_offset=1)
    failure_key = f"job_consecutive:{job_name}"
    recovery_key = f"job_recovered:{job_name}"
    try:
        assert failure_key in _evaluate(engine, NOW + dt.timedelta(days=1))
        _run(
            engine,
            job_name,
            "succeeded",
            trigger="timer",
            result={"ok": True, "skipped": "market_closed"},
            day_offset=2,
        )
        assert recovery_key not in _evaluate(engine, NOW + dt.timedelta(days=2))
        assert len(_outbox(engine, f"ops.rule:{recovery_key}:")) == 0

        _run(engine, job_name, "succeeded", trigger="timer", result={"ok": True}, day_offset=3)
        assert recovery_key in _evaluate(engine, NOW + dt.timedelta(days=3))
        assert recovery_key not in _evaluate(engine, NOW + dt.timedelta(days=3, minutes=5))
        assert len(_outbox(engine, f"ops.rule:{recovery_key}:")) == 1
    finally:
        _clean(engine)


@pytest.mark.parametrize("job_name", RESEARCH_JOBS)
def test_resolved_incident_does_not_supply_recovery_for_isolated_failure(engine, monkeypatch, job_name):
    _clean(engine)
    monkeypatch.setenv("QP_NOTIFY_MODE", "shadow")
    failure_key = f"job_consecutive:{job_name}"
    recovery_key = f"job_recovered:{job_name}"
    try:
        _run(engine, job_name, "failed")
        _run(engine, job_name, "failed", day_offset=1)
        assert failure_key in _evaluate(engine, NOW + dt.timedelta(days=1))
        _run(engine, job_name, "succeeded", trigger="timer", result={"ok": True}, day_offset=2)
        assert recovery_key in _evaluate(engine, NOW + dt.timedelta(days=2))
        assert len(_outbox(engine, f"ops.rule:{recovery_key}:")) == 1

        # One isolated failure after a resolved incident has no first alert and
        # therefore cannot trigger a recovery notification on the next success.
        _run(engine, job_name, "failed", day_offset=3)
        assert failure_key not in _evaluate(engine, NOW + dt.timedelta(days=3))
        _run(engine, job_name, "succeeded", trigger="timer", result={"ok": True}, day_offset=4)
        assert recovery_key not in _evaluate(engine, NOW + dt.timedelta(days=4))
        assert len(_outbox(engine, f"ops.rule:{recovery_key}:")) == 1
    finally:
        _clean(engine)


def test_retired_observation_failures_cannot_raise_new_alerts(engine):
    _clean(engine)
    try:
        name = "research.dual_engine"
        assert name not in JOBS
        for _ in range(2):
            _run(engine, name, "failed")
        assert all(name not in key for key in _evaluate(engine, NOW))
        assert not _outbox(engine, f"ops.rule:job_consecutive:{name}:")
    finally:
        _clean(engine)
