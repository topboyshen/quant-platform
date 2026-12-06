"""Formal signal go-live gate."""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session

from qp.models.ops import JobRun
from qp.models.signals import DecisionOutcome, EodRun, RiskSnapshot, TargetDecision
from qp.signals import go_live_gate

TODAY = dt.date(2026, 12, 6)
CST = dt.timezone(dt.timedelta(hours=8))
NOW = dt.datetime(2026, 12, 6, 16, 0, tzinfo=CST)


def _clean(engine) -> None:
    with Session(engine) as session:
        session.execute(delete(DecisionOutcome))
        session.execute(delete(TargetDecision))
        session.execute(delete(RiskSnapshot))
        session.execute(delete(EodRun))
        session.execute(delete(JobRun))
        session.commit()


def _run(session: Session, day: dt.date, *, legacy_run_id: str | None = None, status: str = "success") -> EodRun:
    run = EodRun(
        decision_date=day,
        attempt_no=1,
        status=status,
        decision_outcome="no_signal",
        target_count=30,
        evaluated_count=30,
        failed_count=0,
        signal_count=0,
        allowed_signal_count=0,
        blocked_signal_count=0,
        reason_codes=[],
        details={},
        legacy_run_id=legacy_run_id,
        started_at=NOW,
        finished_at=NOW,
    )
    session.add(run)
    session.flush()
    return run


def _decision(
    session: Session,
    run: EodRun,
    day: dt.date,
    code: str,
    *,
    state: str = "allowed",
    signal_data_date: dt.date | None = None,
    signal_type: str = "weekly_macd_golden_cross",
) -> TargetDecision:
    raw = (
        [
            {
                "signal_type": signal_type,
                "period": "W",
                "detail": {"data_date": (signal_data_date or day).isoformat()},
            }
        ]
        if state == "allowed"
        else []
    )
    decision = TargetDecision(
        run_id=run.run_id,
        decision_date=day,
        code=code,
        name=code,
        sector="宽基",
        data_status="ok",
        decision_state=state,
        risk_action="allowed" if state == "allowed" else "not_applicable",
        risk_level="ok",
        reason_code="signal_allowed" if state == "allowed" else "signal_not_triggered",
        reference_close=1.0,
        raw_trigger_count=1 if state == "allowed" else 0,
        raw_signals=raw,
        validation_split="live_oos",
    )
    session.add(decision)
    session.flush()
    return decision


def _outcome(
    session: Session,
    decision: TargetDecision,
    *,
    net: float = 0.02,
    excess: float = 0.01,
    entry: dt.date | None = None,
    fill_status: str = "filled",
) -> DecisionOutcome:
    outcome = DecisionOutcome(
        decision_id=decision.id,
        horizon_sessions=20,
        entry_date=entry or (TODAY - dt.timedelta(days=5)),
        exit_date=TODAY - dt.timedelta(days=1),
        fill_status=fill_status,
        net_return=net if fill_status == "filled" else None,
        excess_return=excess if fill_status == "filled" else None,
    )
    session.add(outcome)
    session.flush()
    return outcome


def _seed_positive(
    session: Session,
    *,
    count: int = 30,
    legacy: bool = False,
    entry: dt.date | None = None,
    net: float = 0.02,
    excess: float = 0.01,
    macro_missing: list[str] | None = None,
    acceptance_status: str = "succeeded",
) -> EodRun:
    run = _run(session, TODAY - dt.timedelta(days=1), legacy_run_id="legacy-1" if legacy else None)
    for index in range(count):
        decision = _decision(session, run, TODAY - dt.timedelta(days=1), f"C{index:03d}")
        _outcome(session, decision, net=net, excess=excess, entry=entry)
    session.add(
        RiskSnapshot(
            run_id=run.run_id,
            decision_at=NOW,
            level="critical" if macro_missing else "ok",
            values={},
            sources={},
            observed_at={},
            available_at={},
            missing_fields=list(macro_missing or []),
        )
    )
    session.add(
        JobRun(
            job_name="signals.acceptance",
            status=acceptance_status,
            trigger="test",
            started_at=NOW,
            finished_at=NOW,
            result={"ok": acceptance_status == "succeeded"},
        )
    )
    session.flush()
    return run


def test_gate_passes_with_mature_positive_sample(engine):
    _clean(engine)
    try:
        with Session(engine) as session:
            _seed_positive(session)
            session.commit()
            result = go_live_gate.evaluate(session, as_of=TODAY)
        assert result["verdict"] == "PASS"
        assert result["blocking"] == []
        assert result["sample"]["live_allowed_decisions"] == 30
        assert result["sample"]["live_allowed_events"] == 30
        assert result["sample"]["matured_t20_events"] == 30
        assert result["sample"]["avg_excess_return"] == pytest.approx(0.01)
    finally:
        _clean(engine)


def test_gate_collapses_daily_repetition_to_one_event(engine):
    _clean(engine)
    try:
        with Session(engine) as session:
            signal_day = TODAY - dt.timedelta(days=10)
            for offset in range(5):
                run = _run(session, TODAY - dt.timedelta(days=offset + 1))
                decision = _decision(
                    session,
                    run,
                    TODAY - dt.timedelta(days=offset + 1),
                    "512980",
                    signal_data_date=signal_day,
                )
                _outcome(session, decision)
            result = go_live_gate.evaluate(session, as_of=TODAY)
        assert result["verdict"] == "FAIL"
        assert result["sample"]["live_allowed_decisions"] == 5
        assert result["sample"]["live_allowed_events"] == 1
        assert result["sample"]["matured_t20_events"] == 1
        assert "G5_matured_t20_events" in result["blocking"]
    finally:
        _clean(engine)


def test_gate_excludes_legacy_imported_sample(engine):
    _clean(engine)
    try:
        with Session(engine) as session:
            _seed_positive(session, count=30, legacy=True)
            live_day = TODAY - dt.timedelta(days=2)
            live = _run(session, live_day)
            _decision(session, live, live_day, "510300", state="no_trigger")
            session.add(
                RiskSnapshot(
                    run_id=live.run_id,
                    decision_at=NOW,
                    level="ok",
                    values={},
                    sources={},
                    observed_at={},
                    available_at={},
                    missing_fields=[],
                )
            )
            session.add(
                JobRun(
                    job_name="signals.acceptance",
                    status="succeeded",
                    trigger="test",
                    started_at=NOW,
                    finished_at=NOW,
                    result={"ok": True},
                )
            )
            session.flush()
            result = go_live_gate.evaluate(session, as_of=TODAY)
        assert result["verdict"] == "FAIL"
        assert result["sample"]["live_allowed_decisions"] == 0
        assert result["sample"]["matured_t20_events"] == 0
    finally:
        _clean(engine)


def test_gate_fails_on_stale_or_negative_outcomes(engine):
    _clean(engine)
    try:
        with Session(engine) as session:
            _seed_positive(session, entry=TODAY - dt.timedelta(days=20))
            session.commit()
            stale = go_live_gate.evaluate(session, as_of=TODAY)
        assert stale["verdict"] == "FAIL"
        assert "G4_outcome_freshness" in stale["blocking"]

        _clean(engine)
        with Session(engine) as session:
            _seed_positive(session, net=-0.02, excess=-0.01)
            session.commit()
            negative = go_live_gate.evaluate(session, as_of=TODAY)
        assert negative["verdict"] == "FAIL"
        assert {"G6_t20_avg_excess", "G7_t20_median_excess", "G8_t20_win_rate"} <= set(negative["blocking"])
    finally:
        _clean(engine)


def test_gate_fails_on_macro_gap_and_acceptance_failure(engine):
    _clean(engine)
    try:
        with Session(engine) as session:
            _seed_positive(
                session,
                macro_missing=["vix", "us_10y", "crude_oil"],
                acceptance_status="failed",
            )
            session.commit()
            result = go_live_gate.evaluate(session, as_of=TODAY)
        assert result["verdict"] == "FAIL"
        assert {"G2_acceptance", "G3_macro_data"} <= set(result["blocking"])
    finally:
        _clean(engine)


def test_go_live_gate_cli_is_registered():
    from qp.cli import main

    with pytest.raises(SystemExit) as out:
        main(["signals", "go-live-gate", "--help"])
    assert out.value.code == 0
