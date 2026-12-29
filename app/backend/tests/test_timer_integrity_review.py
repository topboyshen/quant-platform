"""Regressions for EOD source attribution and snapshot/reader integrity."""

import datetime as dt
from dataclasses import replace

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event, select, text, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from test_acceptance_integration_p1 import _assess, _deliver
from test_acceptance_integration_p1 import _attempt as _acceptance_attempt
from test_acceptance_integration_p1 import conn as conn
from test_eod_retry_gate_p1 import CODE, DAY, NOW, _job, _recovery
from test_eod_retry_gate_p1 import ctx as ctx
from test_m4_acceptance import DAY as ACCEPTANCE_DAY
from test_m4_eod import breakout_bars
from test_timer_downstream import _attempt
from test_timer_isolation import _conflicting_runs

import qp.api.main  # noqa: F401
from qp.api.signals import shadow_samples
from qp.cli import _alembic_cfg
from qp.jobs import registry, signals
from qp.models.chain import ChainSnapshot
from qp.models.ops import JobRun
from qp.models.signals import EodRun, RuleShadowSignal, ShadowOutcome, ShadowSignal, TrendSignal
from qp.signals import chain_read, chain_window, rule_shadow, shadow
from qp.signals.chain_base import scheduled_run, scheduled_run_ids
from qp.signals.universe import TARGETS, Target


def test_same_day_failed_job_cannot_commit_after_final_review_before_snapshot(ctx, monkeypatch):
    retry = _recovery(ctx, monkeypatch)
    _job(ctx, "signals.eod_retry", retry, 48)
    # Use the real registry on a second connection. Its EOD implementation
    # fails before attempting any signals-side write, e.g. due to unavailable input.
    contender = create_engine(ctx.engine.engine.url, connect_args={"options": "-c lock_timeout=250ms"})
    spec = registry.JOBS["signals.eod"]
    monkeypatch.setitem(registry.JOBS, spec.name, replace(spec, func=lambda _: {"ok": False, "probe": "eod-race"}))
    monkeypatch.setattr(registry, "sync_job_defs", lambda _: None)
    gate = signals.require_eod_success
    reads = 0
    blocked = False
    committed_id = None

    def stamp(_, connection, row):
        if connection.engine is contender:
            row.started_at = NOW

    def interleave(*args, **kwargs):
        nonlocal reads, blocked, committed_id
        result = gate(*args, **kwargs)
        reads += 1
        if reads != 2:
            return result
        with Session(contender) as session:
            assert session.scalar(select(ChainSnapshot).where(ChainSnapshot.business_date == DAY)) is None
        try:
            failed = registry.run_job(contender, spec.name, trigger="timer")
        except OperationalError as error:
            assert error.orig.sqlstate == "55P03"  # lock_not_available
            blocked = True
        else:
            committed_id = failed.id
            assert failed.status == "failed"
        return result

    event.listen(JobRun, "before_insert", stamp)
    monkeypatch.setattr(signals, "require_eod_success", interleave)
    try:
        out = signals.chain_snapshot_job(ctx)
        assert reads == 2
        with Session(ctx.engine) as session:
            saved = session.scalar(select(ChainSnapshot).where(ChainSnapshot.business_date == DAY))
            assert (blocked or not out["ok"]) and (blocked or saved is None), (
                f"Failed timer {committed_id} committed before publication of {saved and saved.snapshot_id}"
            )
    finally:
        event.remove(JobRun, "before_insert", stamp)
        if committed_id is not None:
            with Session(contender) as session:
                session.delete(session.get(JobRun, committed_id))
                session.commit()
        contender.dispose()


def test_publication_fails_closed_when_a_concurrent_job_writer_holds_the_table(ctx, monkeypatch):
    retry = _recovery(ctx, monkeypatch)
    _job(ctx, "signals.eod_retry", retry, 48)
    with Session(ctx.engine.engine) as writer:
        writer.add(JobRun(job_name="signals.eod", status="running", trigger="timer", started_at=NOW))
        writer.flush()
        result = signals.chain_snapshot_job(ctx)
        assert result["blocked"] == "upstream_gate" and result["gate"]["reason"] == "upstream_job_lock_timeout"
    with Session(ctx.engine) as session:
        assert session.scalar(select(ChainSnapshot).where(ChainSnapshot.business_date == DAY)) is None


def test_final_gate_serializes_terminal_job_updates(ctx, monkeypatch):
    retry = _recovery(ctx, monkeypatch)
    _job(ctx, "signals.eod_retry", retry, 48)
    gate = signals.require_eod_success
    reads = 0

    def interleave(*args, **kwargs):
        nonlocal reads
        result = gate(*args, **kwargs)
        reads += 1
        if reads == 2:
            with Session(ctx.engine.engine) as writer:
                writer.execute(text("SET LOCAL lock_timeout = '250ms'"))
                with pytest.raises(OperationalError) as error:
                    writer.execute(update(JobRun).where(JobRun.job_name == "signals.eod_retry").values(status="failed"))
                assert error.value.orig.sqlstate == "55P03"
        return result

    monkeypatch.setattr(signals, "require_eod_success", interleave)
    assert signals.chain_snapshot_job(ctx)["ok"] and reads == 2


@pytest.mark.parametrize(("name", "trigger"), [("signals.eod", "manual"), ("signals.eod_retry", "api")])
def test_explicit_historical_manual_evidence_overrides_old_timer_batch(ctx, name, trigger):
    with Session(ctx.engine) as session:
        run_id = _attempt(session, "timer")
        # Older EOD writers used the timer chain batch for manual invocations
        # and had no EodRun batch_source field. The job artifact is unambiguous.
        run = session.get(EodRun, run_id)
        run.details = {k: v for k, v in run.details.items() if k != "batch_source"}
        session.flush()
        rows = chain_read.decision_rows(session, horizon=20, start=DAY, end=DAY, natural_only=True, eligible_only=True)
        assert [(row["run_id"], row["batch_source"]) for row in rows] == [(run_id, "timer")]
        session.add(
            JobRun(
                job_name=name,
                trigger=trigger,
                status="succeeded",
                started_at=run.started_at,
                finished_at=run.finished_at,
                result={"run_id": run_id, "ok": True, "decision_date": DAY.isoformat(), "status": "success"},
            )
        )
        session.flush()
        assert (
            session.scalar(scheduled_run_ids(DAY, cutoff=run.finished_at).where(EodRun.decision_date == DAY)) == run_id
        )
        assert (
            session.scalar(
                scheduled_run_ids(DAY, cutoff=run.finished_at + dt.timedelta(seconds=1)).where(
                    EodRun.decision_date == DAY
                )
            )
            is None
        )
        selected = scheduled_run(session, DAY)
        rows = chain_read.decision_rows(session, horizon=20, start=DAY, end=DAY, natural_only=True, eligible_only=True)
        assert (selected, rows) == (None, [])


def test_manual_trigger_cannot_explain_unrelated_shared_signal(conn):
    run_id = _acceptance_attempt(conn, 1)
    _deliver(conn, run_id)
    target = TARGETS[0]
    with Session(conn) as session:
        session.add(
            TrendSignal(
                decision_date=ACCEPTANCE_DAY,
                code=target.code,
                name=target.name,
                signal_type="weekly_breakout",
                period="W",
                data_date=ACCEPTANCE_DAY,
                title="orphan",
                detail={},
                confidence=0.9,
            )
        )
        session.commit()
    before, review_before = _assess(conn)
    assert "A6_signals" in before["failed"] and "acceptance" in review_before["issues"]
    _acceptance_attempt(conn, 2, source="manual", triggers=True)
    after, review_after = _assess(conn)
    assert "A6_signals" in after["failed"] and "acceptance" in review_after["issues"]


@pytest.mark.parametrize("field", ["signal_type", "period", "data_date"])
def test_superseded_timer_only_explains_the_same_signal_identity(conn, field):
    _acceptance_attempt(conn, 1, triggers=True)
    current = _acceptance_attempt(conn, 2)
    _deliver(conn, current)
    before, _ = _assess(conn)
    assert "A6_signals" not in before["failed"]
    with Session(conn) as session:
        # Other scheduled days may also carry this code. Mutate only this fixture's record.
        stored = session.scalars(
            select(TrendSignal).where(TrendSignal.code == TARGETS[0].code, TrendSignal.decision_date == ACCEPTANCE_DAY)
        ).one()
        setattr(
            stored,
            field,
            {"signal_type": "different", "period": "D", "data_date": ACCEPTANCE_DAY - dt.timedelta(days=1)}[field],
        )
        session.commit()
    after, _ = _assess(conn)
    assert "A6_signals" in after["failed"]


@pytest.mark.parametrize("scheduled_volume", [300, 350, 50])
def test_rule_shadow_binds_prior_offline_sample_to_scheduled_risk(ctx, monkeypatch, scheduled_volume):
    original = rule_shadow.generate

    def offline(session, **kwargs):
        return original(
            session,
            frames={CODE: breakout_bars(DAY, last_volume=scheduled_volume if kwargs.get("eod_run_id") else 300)},
            targets=[Target(CODE, "test", "test")],
            **kwargs,
        )

    monkeypatch.setattr(rule_shadow, "generate", offline)
    with Session(ctx.engine) as session:
        assert rule_shadow.generate(session, day=DAY)["inserted"] == 1
        session.commit()
    timer = _conflicting_runs(ctx, monkeypatch)
    result = signals.rule_shadow_job(ctx)
    with Session(ctx.engine) as session:
        stored = session.scalars(
            select(RuleShadowSignal).where(RuleShadowSignal.decision_date == DAY, RuleShadowSignal.code == CODE)
        ).one()
        if scheduled_volume == 300:
            assert result["ok"] and result["bound"] == 1
            assert stored.risk_level == stored.detail["risk_level"] == timer["risk_level"]
            assert stored.detail["eod_run_id"] == timer["run_id"]
            replay = signals.rule_shadow_job(ctx)
            assert replay["ok"] and replay["inserted"] == replay.get("bound", 0) == 0
        else:
            assert result["blocked"] == "rule_shadow_evidence_conflict"
            assert not result["ok"] and stored.risk_level is None and "eod_run_id" not in stored.detail


def test_superseded_shadow_is_not_current_but_row_is_retained(ctx):
    with Session(ctx.engine) as session:
        first = _attempt(session, "timer", blocked=True)
        assert shadow.record(session, decision_date=DAY)["inserted"] == 1
        _attempt(session, "timer")
        assert shadow.record(session, decision_date=DAY)["inserted"] == 0
        window = chain_window.report(session, start=DAY, end=DAY, sessions=1, now=NOW.replace(hour=17))
        assert window["rows"][0]["shadow_samples"] == 0
        assert shadow.summary(session)["samples"] == 0
        assert shadow_samples(db=session, limit=10, offset=0) == {"total": 0, "rows": []}
        assert shadow._incomplete_sample_dates(session) == []
        assert shadow.collect(session, as_of=DAY)["checked"] == 0
        assert session.scalar(select(ShadowSignal.source_run_id).where(ShadowSignal.decision_date == DAY)) == first


def test_shadow_reblock_retains_prior_outcome_and_migration_refuses_lossy_downgrade(ctx):
    migration = ScriptDirectory.from_config(_alembic_cfg()).get_revision("0019").module
    with Session(ctx.engine) as session, Operations.context(MigrationContext.configure(ctx.engine)):
        # Simulate an upgrade with an existing shadow and settlement. Old samples
        # without an explicit run ID remain provable through the decision FK.
        first = _attempt(session, "timer", blocked=True)
        shadow.record(session, decision_date=DAY)
        old = session.scalars(select(ShadowSignal).where(ShadowSignal.source_run_id == first)).one()
        old.source_run_id = None
        old.recorded_at = NOW.replace(minute=31)
        session.add(ShadowOutcome(shadow_id=old.id, horizon_sessions=1, created_at=NOW.replace(minute=32)))
        session.flush()
        migration.downgrade()
        migration.upgrade()
        assert shadow.summary(session)["outcomes"] == 1
        second = _attempt(session, "timer", blocked=True)
        assert shadow.record(session, decision_date=DAY) == {"ok": True, "inserted": 1, "total": 1}
        assert shadow.record(session, decision_date=DAY)["inserted"] == 0
        with pytest.raises(RuntimeError, match="without losing shadow attempt history"):
            migration.downgrade()
        assert session.scalar(select(ShadowOutcome.id).where(ShadowOutcome.shadow_id == old.id))
        assert shadow.summary(session)["outcomes"] == 0
        listing = shadow_samples(db=session, limit=10, offset=0)
        assert listing["total"] == 1 and listing["rows"][0]["outcomes"] == {}
        assert session.get(ShadowSignal, listing["rows"][0]["id"]).source_run_id == second
        earlier = chain_window.report(session, start=DAY, sessions=1, now=NOW.replace(minute=40))["rows"][0]
        assert earlier["shadow_samples"] == earlier["shadow_outcomes"] == 1


def test_historical_manual_batch_cannot_start_the_first_native_window(conn):
    run_id = _acceptance_attempt(conn, 1, label=False)
    with Session(conn) as session:
        run = session.get(EodRun, run_id)
        visible = run.finished_at + dt.timedelta(minutes=10)
        before = chain_window.report(session, sessions=1, now=visible)
        assert before["window_start"] == ACCEPTANCE_DAY.isoformat()
        session.add(
            JobRun(
                job_name="signals.eod",
                trigger="manual",
                status="succeeded",
                started_at=run.started_at,
                finished_at=visible + dt.timedelta(minutes=1),
                result={"run_id": run_id},
            )
        )
        session.flush()
        assert chain_window.report(session, sessions=1, now=visible)["window_start"] == before["window_start"]
        later = chain_window.report(session, sessions=1, now=visible + dt.timedelta(minutes=2))
        assert later["status"] == "NOT_STARTED"


@pytest.mark.parametrize("close", [11.00005, 11.00015, 11.00025])
def test_rule_shadow_decimal_halfway_prices_survive_gated_replay(ctx, monkeypatch, close):
    original = rule_shadow.generate

    def offline(session, **kwargs):
        return original(
            session,
            frames={CODE: breakout_bars(DAY, last_volume=300, last_close=close)},
            targets=[Target(CODE, "test", "test")],
            **kwargs,
        )

    monkeypatch.setattr(rule_shadow, "generate", offline)
    _conflicting_runs(ctx, monkeypatch)
    for count in (1, 0):
        out = signals.rule_shadow_job(ctx)
        assert out["ok"] and out["inserted"] == count
    with Session(ctx.engine) as session:
        stored = session.scalars(
            select(RuleShadowSignal).where(RuleShadowSignal.decision_date == DAY, RuleShadowSignal.code == CODE)
        ).one()
        assert stored.reference_close == session.scalar(text("SELECT CAST(:price AS numeric(18,4))"), {"price": close})
        assert stored.detail["close"] == close


@pytest.mark.parametrize("backfilled", [False, True])
def test_rule_shadow_rechecks_job_after_fetch_before_publishing(ctx, monkeypatch, backfilled):
    original = rule_shadow.generate
    inputs = {
        "frames": {CODE: breakout_bars(DAY, last_volume=300)},
        "targets": [Target(CODE, "test", "test")],
    }
    if backfilled:
        with Session(ctx.engine) as session:
            assert original(session, day=DAY, **inputs)["inserted"] == 1
            session.commit()
    _conflicting_runs(ctx, monkeypatch)
    with Session(ctx.engine.engine, expire_on_commit=False) as writer:
        failed = JobRun(
            job_name="signals.eod",
            trigger="timer",
            status="failed",
            started_at=NOW.replace(minute=51),
            finished_at=NOW.replace(minute=52),
            error="input unavailable before create_run",
        )

        def interleave(session, **kwargs):
            # An independent registration can fail before creating an EOD run,
            # leaving the same scheduled run ID in place throughout the fetch.
            writer.add(failed)
            writer.commit()
            assert not signals._gate(ctx, "signals.eod", expected_date=DAY)["ok"]
            return original(session, **inputs, **kwargs)

        monkeypatch.setattr(rule_shadow, "generate", interleave)
        try:
            result = signals.rule_shadow_job(ctx)
            assert not result["ok"] and result["blocked"] == "upstream_gate"
            assert result["gate"]["latest_run_id"] == failed.id
            with Session(ctx.engine) as session:
                stored = session.scalar(
                    select(RuleShadowSignal).where(RuleShadowSignal.decision_date == DAY, RuleShadowSignal.code == CODE)
                )
                if backfilled:
                    assert stored is not None and stored.risk_level is None and "eod_run_id" not in stored.detail
                else:
                    assert stored is None
        finally:
            if failed.id is not None:
                writer.execute(text("SET LOCAL lock_timeout = '2s'"))
                writer.delete(failed)
                writer.commit()
