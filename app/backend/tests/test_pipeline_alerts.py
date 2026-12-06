"""Signal pipeline monitoring alerts evaluated by ops.healthcheck."""

from __future__ import annotations

import datetime as dt

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from qp.jobs.alert_rules import evaluate_alerts
from qp.models.notify import Outbox
from qp.models.ops import JobRun
from qp.models.signals import DecisionOutcome, EodRun, RiskSnapshot, TargetDecision
from qp.signals import pipeline_alerts

NOW = dt.datetime(2026, 12, 6, 9, 0, tzinfo=dt.UTC)
CST = dt.timezone(dt.timedelta(hours=8))
TODAY = NOW.astimezone(CST).date()
MACRO_MISSING = ["vix", "us_10y", "crude_oil"]


def _clean(engine) -> None:
    with Session(engine) as session:
        session.execute(delete(Outbox).where(Outbox.dedup_key.like("ops.rule:%")))
        session.execute(delete(DecisionOutcome))
        session.execute(delete(TargetDecision))
        session.execute(delete(RiskSnapshot))
        session.execute(delete(EodRun))
        session.execute(delete(JobRun))
        session.commit()


def _seed(
    engine,
    *,
    last_allowed_days: int,
    last_trigger_days: int,
    outcome_days: int,
    missing: list[str] | None = None,
    acceptance_status: str = "succeeded",
) -> None:
    with Session(engine) as session:
        run = EodRun(
            decision_date=TODAY - dt.timedelta(days=1),
            attempt_no=1,
            status="success",
            decision_outcome="no_signal",
            target_count=3,
            evaluated_count=3,
            failed_count=0,
            signal_count=0,
            allowed_signal_count=0,
            blocked_signal_count=0,
            reason_codes=[],
            details={},
            started_at=NOW,
            finished_at=NOW,
        )
        session.add(run)
        session.flush()
        allowed = TargetDecision(
            run_id=run.run_id,
            decision_date=TODAY - dt.timedelta(days=last_allowed_days),
            code="510300",
            name="沪深300ETF",
            sector="宽基",
            data_status="ok",
            decision_state="allowed",
            risk_action="allowed",
            risk_level="ok",
            reason_code="signal_allowed",
            reference_close=4.12,
            raw_trigger_count=1,
            raw_signals=[{"signal_type": "weekly_macd_golden_cross"}],
            validation_split="live_oos",
        )
        session.add(allowed)
        session.add(
            TargetDecision(
                run_id=run.run_id,
                decision_date=TODAY - dt.timedelta(days=last_trigger_days),
                code="510500",
                name="中证500ETF",
                sector="宽基",
                data_status="ok",
                decision_state="blocked",
                risk_action="blocked",
                risk_level="critical",
                reason_code="macro_risk_blocked",
                reference_close=5.12,
                raw_trigger_count=1,
                raw_signals=[{"signal_type": "weekly_macd_golden_cross"}],
                validation_split="live_oos",
            )
        )
        session.add(
            TargetDecision(
                run_id=run.run_id,
                decision_date=TODAY - dt.timedelta(days=1),
                code="159915",
                name="创业板ETF",
                sector="成长",
                data_status="ok",
                decision_state="no_trigger",
                risk_action="not_applicable",
                risk_level="critical",
                reason_code="signal_not_triggered",
                reference_close=2.12,
                raw_trigger_count=0,
                raw_signals=[],
                validation_split="live_oos",
            )
        )
        session.flush()
        session.add(
            DecisionOutcome(
                decision_id=allowed.id,
                horizon_sessions=5,
                entry_date=TODAY - dt.timedelta(days=outcome_days),
                fill_status="filled",
            )
        )
        session.add(
            RiskSnapshot(
                run_id=run.run_id,
                decision_at=NOW,
                level="critical" if missing else "ok",
                values={},
                sources={},
                observed_at={},
                available_at={},
                missing_fields=list(missing or []),
            )
        )
        session.add(
            JobRun(
                job_name="signals.acceptance",
                status=acceptance_status,
                trigger="test",
                started_at=NOW,
                finished_at=NOW,
                result={
                    "ok": acceptance_status == "succeeded",
                    "checks": [
                        {
                            "id": "A8_notify",
                            "status": "PASS" if acceptance_status == "succeeded" else "FAIL",
                            "detail": "daily notification",
                        }
                    ],
                },
            )
        )
        session.commit()


def test_stale_pipeline_emits_all_alerts(engine):
    _clean(engine)
    try:
        _seed(
            engine,
            last_allowed_days=40,
            last_trigger_days=40,
            outcome_days=20,
            missing=MACRO_MISSING,
            acceptance_status="failed",
        )
        with Session(engine) as session:
            alerts = pipeline_alerts.evaluate(session, now=NOW)
        keys = {alert.key for alert in alerts}
        assert keys == {
            "signal_macro_unavailable",
            "signal_acceptance_failed",
            "signal_first_allowed",
            "signal_no_allowed",
            "signal_no_trigger",
            "signal_outcomes_stale",
        }
        by_key = {alert.key: alert for alert in alerts}
        assert "首个 live allowed 决策" in by_key["signal_first_allowed"].body
        assert by_key["signal_first_allowed"].bucket == "once"
        assert "A8_notify=FAIL" in by_key["signal_acceptance_failed"].body
        assert "vix" in by_key["signal_macro_unavailable"].body
        assert by_key["signal_no_allowed"].bucket == "week"
        assert by_key["signal_outcomes_stale"].bucket == "week"
    finally:
        _clean(engine)


def test_fresh_pipeline_emits_only_first_allowed_alert(engine):
    _clean(engine)
    try:
        _seed(
            engine,
            last_allowed_days=1,
            last_trigger_days=1,
            outcome_days=2,
            missing=[],
            acceptance_status="succeeded",
        )
        with Session(engine) as session:
            alerts = pipeline_alerts.evaluate(session, now=NOW)
        assert {alert.key for alert in alerts} == {"signal_first_allowed"}
    finally:
        _clean(engine)


def test_alert_rules_enqueue_pipeline_alerts_with_bucket_dedup(engine):
    _clean(engine)
    try:
        _seed(
            engine,
            last_allowed_days=40,
            last_trigger_days=40,
            outcome_days=20,
            missing=MACRO_MISSING,
            acceptance_status="failed",
        )
        with Session(engine) as session:
            first = evaluate_alerts(session, 0, now=NOW)
            session.commit()
            rows = list(session.scalars(select(Outbox).where(Outbox.dedup_key.like("ops.rule:%"))))
        assert "signal_no_allowed" in first["enqueued"]
        assert "signal_macro_unavailable" in first["enqueued"]
        assert "signal_first_allowed" in first["enqueued"]
        assert len(rows) == 6
        keys = {row.dedup_key for row in rows}
        assert f"ops.rule:signal_macro_unavailable:{NOW:%Y%m%d}" in keys
        assert f"ops.rule:signal_no_allowed:{NOW:%G-W%V}" in keys
        assert "ops.rule:signal_first_allowed:once" in keys

        with Session(engine) as session:
            second = evaluate_alerts(session, 0, now=NOW)
            session.commit()
            rows_again = list(session.scalars(select(Outbox).where(Outbox.dedup_key.like("ops.rule:%"))))
        assert not second["enqueued"]
        assert len(rows_again) == 6
    finally:
        _clean(engine)
