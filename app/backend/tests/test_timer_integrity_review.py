"""Regressions for EOD source attribution and snapshot/reader integrity."""

from dataclasses import replace

from sqlalchemy import create_engine, event, select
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

from qp.jobs import registry, signals
from qp.models.chain import ChainSnapshot
from qp.models.ops import JobRun
from qp.models.signals import EodRun, RuleShadowSignal, TargetDecision, TrendSignal
from qp.signals import chain_read, chain_window, rule_shadow, shadow
from qp.signals.chain_base import scheduled_run
from qp.signals.universe import TARGETS, Target


def test_same_day_failed_job_cannot_commit_after_final_gate_before_snapshot(ctx, monkeypatch):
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


def test_explicit_historical_manual_evidence_overrides_old_timer_batch(ctx):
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
                job_name="signals.eod",
                trigger="manual",
                status="succeeded",
                started_at=run.started_at,
                finished_at=run.finished_at,
                result={"run_id": run_id, "ok": True, "decision_date": DAY.isoformat(), "status": "success"},
            )
        )
        session.flush()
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
                signal_type="unrelated",
                period="W",
                data_date=ACCEPTANCE_DAY,
                title="orphan",
                detail={},
                confidence=0.9,
            )
        )
        session.commit()
    before, gate_before = _assess(conn)
    assert "A6_signals" in before["failed"] and "G2_acceptance" in gate_before["blocking"]
    manual_id = _acceptance_attempt(conn, 2, source="manual")
    with Session(conn) as session:
        decision = session.scalars(
            select(TargetDecision).where(TargetDecision.run_id == manual_id, TargetDecision.code == target.code)
        ).one()
        decision.raw_trigger_count = 1  # Isolated audit row, no shared signal write.
        session.commit()
    after, gate_after = _assess(conn)
    assert "A6_signals" in after["failed"] and "G2_acceptance" in gate_after["blocking"]


def test_rule_shadow_binds_prior_offline_sample_to_scheduled_risk(ctx, monkeypatch):
    original = rule_shadow.generate

    def offline(session, **kwargs):
        return original(
            session,
            frames={CODE: breakout_bars(DAY, last_volume=300)},
            targets=[Target(CODE, "test", "test")],
            **kwargs,
        )

    monkeypatch.setattr(rule_shadow, "generate", offline)
    with Session(ctx.engine) as session:
        assert rule_shadow.generate(session, day=DAY)["inserted"] == 1
        session.commit()
    timer = _conflicting_runs(ctx, monkeypatch)
    assert signals.rule_shadow_job(ctx)["ok"]
    with Session(ctx.engine) as session:
        stored = session.scalars(
            select(RuleShadowSignal).where(RuleShadowSignal.decision_date == DAY, RuleShadowSignal.code == CODE)
        ).one()
        assert stored.risk_level == timer["risk_level"]


def test_superseded_shadow_is_not_current_but_row_is_retained(ctx):
    with Session(ctx.engine) as session:
        first = _attempt(session, "timer", blocked=True)
        assert shadow.record(session, decision_date=DAY)["inserted"] == 1
        _attempt(session, "timer")
        assert shadow.record(session, decision_date=DAY)["inserted"] == 0
        window = chain_window.report(session, start=DAY, end=DAY, sessions=1, now=NOW.replace(hour=17))
        assert window["rows"][0]["shadow_samples"] == 0
        assert shadow.summary(session)["samples"] == 0
        from qp.models.signals import ShadowSignal

        assert session.scalar(select(ShadowSignal.source_run_id).where(ShadowSignal.decision_date == DAY)) == first
