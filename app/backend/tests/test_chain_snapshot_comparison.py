"""Single-snapshot checks and regression guards for the retired observation schedule."""

from __future__ import annotations

import datetime as dt
import hashlib
import json

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from qp.jobs.registry import JOBS
from qp.models.market import TradingDay
from qp.models.signals import EodRun, ShadowOutcome, ShadowSignal, TargetDecision
from qp.signals import chain, chain_compare
from qp.signals.chain_snapshot import latest_snapshot

DAY = dt.date(2026, 6, 1)  # Monday, outside the fixture calendar
CST = dt.timezone(dt.timedelta(hours=8))


def _at(day: dt.date, hour: int, minute: int = 0) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(hour, minute), tzinfo=CST)


@pytest.fixture()
def chain_on(monkeypatch):
    monkeypatch.setenv("QP_RECORD_CHAIN", "1")
    return True


def _wipe(engine) -> None:
    from qp.models.chain import (
        ChainAttempt,
        ChainBatch,
        ChainDecision,
        ChainEligibility,
        ChainImportRegister,
        ChainOutcome,
        ChainPolicy,
        ChainSnapshot,
        ChainSnapshotItem,
        ChainState,
        ChainUniverse,
        ChainUniverseMember,
    )

    with Session(engine) as session:
        for model in (
            ChainSnapshotItem,
            ChainSnapshot,
            ChainImportRegister,
            ChainOutcome,
            ChainState,
            ChainEligibility,
            ChainAttempt,
            ChainDecision,
            ChainBatch,
            ChainUniverseMember,
            ChainUniverse,
            ChainPolicy,
        ):
            session.execute(text(f"ALTER TABLE signals.{model.__tablename__} DISABLE TRIGGER USER"))
            session.execute(model.__table__.delete())
            session.execute(text(f"ALTER TABLE signals.{model.__tablename__} ENABLE TRIGGER USER"))
        session.execute(ShadowOutcome.__table__.delete())
        session.execute(ShadowSignal.__table__.delete())
        session.commit()


def _cleanup_day(engine, day: dt.date) -> None:
    with Session(engine) as session:
        session.execute(TargetDecision.__table__.delete().where(TargetDecision.decision_date == day))
        session.execute(EodRun.__table__.delete().where(EodRun.decision_date == day))
        session.execute(TradingDay.__table__.delete().where(TradingDay.origin == "qp", TradingDay.date == day))
        session.commit()


def _calendar(engine, start: dt.date, days: int = 10) -> None:
    with Session(engine) as session:
        cursor = start
        added = 0
        while added < days:
            if cursor.weekday() < 5:
                session.merge(TradingDay(origin="qp", date=cursor, is_open=True, source="test"))
                added += 1
            cursor += dt.timedelta(days=1)
        session.commit()


def _decisions() -> list[dict]:
    return [
        {
            "code": "510300",
            "name": "沪深300ETF",
            "sector": "宽基",
            "data_status": "ok",
            "decision_state": "allowed",
            "risk_action": "allowed",
            "risk_level": "ok",
            "reason_code": "r",
            "reference_close": 1.0,
            "raw_trigger_count": 1,
            "raw_signals": [],
            "validation_split": "live_oos",
        },
        {
            "code": "510500",
            "name": "中证500ETF",
            "sector": "宽基",
            "data_status": "ok",
            "decision_state": "no_trigger",
            "risk_action": "not_applicable",
            "risk_level": "ok",
            "reason_code": "r",
            "reference_close": 1.0,
            "raw_trigger_count": 0,
            "raw_signals": [],
            "validation_split": "live_oos",
        },
        {
            "code": "159915",
            "name": "创业板ETF",
            "sector": "成长",
            "data_status": "ok",
            "decision_state": "blocked",
            "risk_action": "blocked",
            "risk_level": "critical",
            "reason_code": "r",
            "reference_close": 1.0,
            "raw_trigger_count": 1,
            "raw_signals": [],
            "validation_split": "live_oos",
        },
    ]


def _seed_day(
    engine,
    day: dt.date,
    *,
    snapshot: bool = True,
    run_status: str = "success",
    finished: bool = True,
) -> int:
    decisions = _decisions()
    with Session(engine) as session:
        run = EodRun(
            decision_date=day,
            attempt_no=1,
            status=run_status,
            decision_outcome="emitted" if finished else None,
            target_count=3,
            evaluated_count=3,
            failed_count=0,
            signal_count=2,
            allowed_signal_count=1,
            blocked_signal_count=1,
            reason_codes=[],
        )
        run.started_at = _at(day, 15, 30)
        run.finished_at = _at(day, 15, 33) if finished else None
        session.add(run)
        session.flush()
        for row in decisions:
            session.add(
                TargetDecision(
                    run_id=run.run_id,
                    decision_date=day,
                    code=row["code"],
                    name=row["name"],
                    sector=row["sector"],
                    data_status=row["data_status"],
                    decision_state=row["decision_state"],
                    risk_action=row["risk_action"],
                    risk_level=row["risk_level"],
                    reason_code=row["reason_code"],
                    reference_close=row["reference_close"],
                    raw_trigger_count=row["raw_trigger_count"],
                    raw_signals=[],
                    validation_split="live_oos",
                )
            )
        session.flush()
        chain.register_run(
            session, run=run, decisions=decisions, run_status=run_status, now=run.finished_at or run.started_at
        )
        session.flush()
        if snapshot:
            out = chain.build_snapshot(session, business_date=day, now=_at(day, 15, 55))
            assert out["ok"], out
        session.commit()
        return run.run_id


def _finish_run(engine, run_id: int, day: dt.date) -> None:
    with Session(engine) as session:
        run = session.get(EodRun, run_id)
        assert run is not None
        run.status = "success"
        run.decision_outcome = "emitted"
        run.finished_at = _at(day, 15, 33)
        session.commit()


def test_native_snapshot_can_be_compared_immediately(engine, chain_on):
    _wipe(engine)
    _cleanup_day(engine, DAY)
    _calendar(engine, DAY)
    try:
        _seed_day(engine, DAY)
        with Session(engine) as session:
            out = chain_compare.compare(session, DAY)
            assert out["ok"] and out["status"] == "complete"
            assert out["legacy"]["checked"] == 3
            assert out["legacy"]["risk_allowed"] == out["legacy"]["risk_blocked"] == 1
    finally:
        _cleanup_day(engine, DAY)
        _wipe(engine)


def test_extra_target_is_detected_by_the_snapshot_comparison(engine, chain_on):
    _wipe(engine)
    _cleanup_day(engine, DAY)
    _calendar(engine, DAY)
    try:
        run_id = _seed_day(engine, DAY)
        with Session(engine) as session:
            session.add(
                TargetDecision(
                    run_id=run_id,
                    decision_date=DAY,
                    code="518880",
                    name="黄金ETF",
                    sector="商品",
                    data_status="ok",
                    decision_state="no_trigger",
                    risk_action="not_applicable",
                    risk_level="ok",
                    reason_code="r",
                    reference_close=1.0,
                    raw_trigger_count=0,
                    raw_signals=[],
                    validation_split="live_oos",
                )
            )
            session.commit()
            out = chain_compare.compare(session, DAY)
        assert not out["ok"]
        assert "checked" in out["diffs"]
    finally:
        _cleanup_day(engine, DAY)
        _wipe(engine)


def test_comparison_rejects_missing_snapshot(engine, chain_on):
    _wipe(engine)
    _cleanup_day(engine, DAY)
    _calendar(engine, DAY)
    try:
        _seed_day(engine, DAY, snapshot=False)
        with Session(engine) as session:
            out = chain_compare.compare(session, DAY)
        assert not out["ok"] and out["reason"] == "no_snapshot"
    finally:
        _cleanup_day(engine, DAY)
        _wipe(engine)


def _insert_snapshot_with_loss(engine, day: dt.date) -> None:
    from qp.models.chain import ChainSnapshot

    with Session(engine) as session:
        base = session.scalar(
            select(ChainSnapshot)
            .where(ChainSnapshot.business_date == day)
            .order_by(ChainSnapshot.generated_at.desc())
            .limit(1)
        )
        assert base is not None
        body = dict(base.body or {})
        loss = dict(body.get("loss") or {})
        loss["universe_members_without_decision"] = 1
        body["loss"] = loss
        digest = hashlib.sha256(
            json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest()
        session.add(
            ChainSnapshot(
                snapshot_id="snp_" + digest[:32],
                business_date=day,
                cutoff_at=base.cutoff_at + dt.timedelta(minutes=1),
                protocol_version=base.protocol_version,
                eligibility_policy_version=base.eligibility_policy_version,
                universe_version=base.universe_version,
                batch_keys=list(base.batch_keys or []),
                body=body,
                digest=digest,
                generated_at=base.generated_at + dt.timedelta(minutes=1),
                generator_version=base.generator_version,
            )
        )
        session.commit()


def test_incomplete_snapshot_stays_incomplete_when_run_finishes(engine, chain_on):
    _wipe(engine)
    _cleanup_day(engine, DAY)
    _calendar(engine, DAY)
    try:
        run_id = _seed_day(engine, DAY, run_status="running", finished=False)
        _finish_run(engine, run_id, DAY)
        with Session(engine) as session:
            snap = latest_snapshot(session, DAY)
            assert snap.body["status"] == "incomplete"
    finally:
        _cleanup_day(engine, DAY)
        _wipe(engine)


def test_snapshot_api_preserves_engineering_loss(engine, chain_on):
    _wipe(engine)
    _cleanup_day(engine, DAY)
    _calendar(engine, DAY)
    try:
        _seed_day(engine, DAY)
        _insert_snapshot_with_loss(engine, DAY)
        with Session(engine) as session:
            from qp.api.chain import chain_snapshot

            out = chain_snapshot(date=DAY, db=session)
            assert out["body"]["loss"]["universe_members_without_decision"] == 1
    finally:
        _cleanup_day(engine, DAY)
        _wipe(engine)


def test_partial_run_can_be_compared(engine, chain_on):
    _wipe(engine)
    _cleanup_day(engine, DAY)
    _calendar(engine, DAY)
    try:
        run_id = _seed_day(engine, DAY)
        with Session(engine) as session:
            run = session.get(EodRun, run_id)
            run.status = "partial"
            session.commit()
            assert chain_compare.compare(session, DAY)["ok"]
    finally:
        _cleanup_day(engine, DAY)
        _wipe(engine)


def test_chain_commands_and_routes_do_not_offer_daily_observation(capsys):
    from qp.api.main import app
    from qp.cli import main

    paths = set(app.openapi()["paths"])
    assert "/api/signals/chain/window" not in paths
    assert {"/api/signals/chain/snapshot", "/api/signals/chain/attribution"} <= paths
    assert "signals.chain_window" not in JOBS
    assert {"signals.chain_snapshot", "signals.acceptance", "signals.shadow_outcomes"} <= JOBS.keys()
    with pytest.raises(SystemExit) as rejected:
        main(["chain", "window"])
    assert rejected.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


@pytest.mark.assets
def test_chain_timer_is_retired_and_snapshot_and_acceptance_remain():
    from pathlib import Path

    units = Path(__file__).resolve().parents[2] / "deploy/systemd"
    assert not (units / "qp-signals-chain-window.timer").exists()
    assert (units / "qp-signals-chain-snapshot.timer").is_file()
    assert (units / "qp-signals-acceptance.timer").is_file()
