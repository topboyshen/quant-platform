"""Exercise the real acceptance result, including retries, as evidence for G2."""

import datetime as dt
import json

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session
from test_m4_acceptance import (
    DAY,
    SLOT,
    _job,
    _scheduled_delivery,
    cleanup,
    seed_calendar,
    seed_day,
    seed_delivery_attempts,
    seed_index,
)

from qp.models.market import TradingDay
from qp.models.notify import DeliveryAttempt, Outbox
from qp.models.ops import JobRun
from qp.models.signals import EodRun, RiskSnapshot, TargetDecision, TrendSignal
from qp.signals import acceptance, chain, data_quality
from qp.signals.universe import TARGETS


@pytest.fixture
def conn(engine, monkeypatch):
    # Only synthetic delivery records. Nothing here runs the sender.
    monkeypatch.setenv("QP_SIGNALS_NOTIFY_MODE", "live")
    monkeypatch.setenv("QP_NOTIFY_KILL_SWITCH", "1")
    monkeypatch.setenv("QP_RECORD_CHAIN", "1")
    with engine.connect() as connection:
        tx = connection.begin()
        connection.execute(text("TRUNCATE signals.chain_policy, signals.chain_universe CASCADE"))
        connection.execute(delete(EodRun))
        connection.execute(delete(JobRun))
        connection.execute(delete(TradingDay).where(TradingDay.origin == "qp"))
        cleanup(connection)
        seed_calendar(connection, [DAY])
        seed_index(connection)
        yield connection
        tx.rollback()


def _attempt(conn, number, *, source="timer", failed=False, triggers=False, label=True):
    states = ("data_failed",) * len(TARGETS) if failed else ("allowed", "blocked") if triggers else ()
    key = seed_day(
        conn,
        attempt_no=number,
        publish_signals=source == "timer",
        status="failed" if failed else "success",
        states=states,
        failed_count=len(TARGETS) if failed else 0,
        signal_count=2 * int(triggers),
        allowed_signal_count=int(triggers),
        blocked_signal_count=int(triggers),
    )
    with Session(conn) as session:
        run = session.get(EodRun, key)
        run.started_at = SLOT - dt.timedelta(minutes=130 - number)
        run.finished_at = run.started_at + dt.timedelta(seconds=30)
        if label:
            run.details = {"batch_source": source}
        risk = session.scalars(select(RiskSnapshot).where(RiskSnapshot.run_id == key)).one()
        risk.decision_at, risk.values = run.started_at, {"vix": 17.0}
        rows = session.execute(select(TargetDecision.__table__).where(TargetDecision.run_id == key)).mappings()
        chain.register_run(
            session,
            run=run,
            decisions=[dict(row) for row in rows],
            run_status=run.status,
            source=source,
            now=run.finished_at,
        )
        session.commit()
    return key


def _deliver(conn, run_id):
    _scheduled_delivery(conn)
    with Session(conn) as session:
        row = session.scalars(select(Outbox).where(Outbox.dedup_key == f"watchdog:{DAY}:daily")).one()
        row.body = json.dumps(
            {
                "report_type": "eod_daily_report",
                "trade_date": DAY.isoformat(),
                "attempts": {"latest": {"run_id": run_id}},
            }
        )
        session.commit()


def _assess(conn, slot=SLOT):
    with Session(conn) as session:
        job = _job(session, "signals.acceptance", "timer", slot)
        result = acceptance.evaluate(session, DAY, today=DAY, evaluation_run_id=job.id)
        # The fixture runs on a synthetic exchange day, independent of wall time.
        result["generated_at"] = slot.isoformat()
        job.result = {**result, "ok": result["verdict"] != "FAIL"}
        session.flush()
        return result, data_quality.review(session, as_of=DAY)


def test_failed_first_attempt_does_not_poison_real_acceptance_of_successful_retry(conn):
    _attempt(conn, 1, failed=True)
    retry = _attempt(conn, 2, triggers=True)
    _deliver(conn, retry)
    result, quality = _assess(conn)
    assert result["failed"] == []
    assert result["run_quality"] == "natural"
    assert "acceptance" not in quality["issues"]


@pytest.mark.parametrize("label", [True, False])
def test_manual_batch_cannot_replace_scheduled_run_or_create_a_false_backlog(conn, label):
    expected = _attempt(conn, 1)
    _attempt(conn, 2, source="manual", triggers=True, label=label)
    _deliver(conn, expected)
    result, quality = _assess(conn)
    assert result["checks"][0]["metrics"]["run_id"] == expected
    assert result["verdict"] == "PASS" and "acceptance" not in quality["issues"]
    assert result["strategy"]["counts"] == {"no_trigger": len(TARGETS)}
    assert result["strategy"]["last_trigger_date"] is None
    tomorrow = DAY + dt.timedelta(days=1)
    seed_calendar(conn, [tomorrow])
    with Session(conn) as session:
        assert acceptance._outcome_backlog(session, tomorrow)["expected"] == 0


def test_old_trigger_cannot_enter_latest_strategy_or_hide_unrelated_orphan(conn):
    _attempt(conn, 1, triggers=True)
    _attempt(conn, 2)
    with Session(conn) as session:
        session.add(
            TrendSignal(
                decision_date=DAY,
                code="orphan",
                name="x",
                signal_type="unexpected",
                period="W",
                data_date=DAY,
                title="x",
                detail={},
                confidence=0.9,
            )
        )
        session.flush()
        report = acceptance.evaluate(session, DAY, today=DAY)
        assert report["strategy"]["last_allowed_date"] is None
        assert report["failed"] == ["A6_signals"]
        assert report["checks"][5]["metrics"]["orphans"] == ["orphan"]


def test_manual_only_day_not_selected_even_without_dual_write(conn):
    run_id = seed_day(conn)
    with Session(conn) as session:
        session.get(EodRun, run_id).details = {"batch_source": "manual"}
        assert acceptance.latest_decision_date(session, DAY) is None
        assert "A1_run" in acceptance.evaluate(session, DAY, today=DAY)["failed"]


@pytest.mark.parametrize("scenario", ["verified", "unknown_sender", "reassessment", "late_delivery"])
def test_only_timely_verified_automatic_delivery_retry_can_support_g2(conn, scenario):
    _attempt(conn, 1)
    first = SLOT - dt.timedelta(minutes=7)
    last = SLOT + dt.timedelta(minutes=1) if scenario == "late_delivery" else first + dt.timedelta(minutes=2)
    key = seed_delivery_attempts(conn, [(False, first, 1), (True, last, 2)], created_at=first)
    if scenario != "unknown_sender":
        with Session(conn) as session:
            session.get(Outbox, key).source_job_run_id = _job(session, "signals.watchdog", "timer", first).id
            success = session.scalars(
                select(DeliveryAttempt).where(DeliveryAttempt.outbox_id == key, DeliveryAttempt.ok.is_(True))
            ).one()
            sender = _job(session, "notify.send", "timer", last)
            success.detail = {"attempt": 2, "send_job_run_id": sender.id, "message_id": 501}
            session.commit()
    result, quality = _assess(conn, SLOT + dt.timedelta(minutes=5) if scenario == "reassessment" else SLOT)
    assert result["delivery"]["recovery"] == "retry"
    assert ("acceptance" not in quality["issues"]) == (scenario == "verified")


def test_scheduled_daily_report_does_not_switch_to_a_manual_attempt(conn):
    from qp.signals.watchdog import build_daily_report, run_watchdog

    scheduled = _attempt(conn, 1)
    _attempt(conn, 2, source="manual", triggers=True)
    with Session(conn) as session:
        audit = run_watchdog(session, now=SLOT, send_alert=False)
        report = build_daily_report(session, result=audit, now=SLOT)
        assert report["attempts"]["latest"]["run_id"] == scheduled
        assert report["attempts"]["attempts"] == 1
        assert report["counts"]["triggered"] == 0
        assert report["today_trend_signals"] == 0


@pytest.mark.parametrize("kind", ["eod_daily_report", "daily_combined_report"])
def test_formal_acceptance_rejects_receipt_for_a_different_attempt(conn, kind):
    _attempt(conn, 1)
    manual = _attempt(conn, 2, source="manual")
    _scheduled_delivery(conn)
    with Session(conn) as session:
        row = session.scalars(select(Outbox).where(Outbox.dedup_key == f"watchdog:{DAY}:daily")).one()
        if kind == "daily_combined_report":
            row.dedup_key = f"daily-combined:{DAY}"
        row.body = json.dumps(
            {"report_type": kind, "trade_date": DAY.isoformat(), "attempts": {"latest": {"run_id": manual}}}
        )
        session.commit()
    result, quality = _assess(conn)
    assert "A8_notify" in result["failed"]
    assert "acceptance" in quality["issues"]


def test_outcome_summary_excludes_manual_and_superseded_returns(conn):
    from qp.models.signals import DecisionOutcome
    from qp.signals.watchdog import outcome_summary

    first = _attempt(conn, 1, triggers=True)
    _attempt(conn, 2)
    with Session(conn) as session:
        key = session.scalar(
            select(TargetDecision.id).where(TargetDecision.run_id == first, TargetDecision.decision_state == "allowed")
        )
        session.add(
            DecisionOutcome(
                decision_id=key, horizon_sessions=20, fill_status="filled", net_return=0.07, excess_return=0.05
            )
        )
        session.flush()
        assert outcome_summary(session)["sample_size"] == 0


@pytest.mark.parametrize("manual_eod", [True, False])
def test_overview_and_recent_quality_show_the_same_scheduled_failure(conn, client, manual_eod):
    from qp.api.overview import _recent_quality, _signals_module

    expected = _attempt(conn, 1, failed=manual_eod)
    if manual_eod:
        _attempt(conn, 2, source="manual")
    with Session(conn) as session:
        timer = _job(session, "signals.acceptance", "timer", SLOT)
        timer.result = {"date": DAY.isoformat(), "verdict": "FAIL", "run_quality": "failed", "natural_pass": False}
        later = SLOT + dt.timedelta(hours=1)
        if not manual_eod:
            manual = _job(session, "signals.acceptance", "manual", later)
            manual.result = {"date": DAY.isoformat(), "verdict": "PASS", "run_quality": "reassessed"}
        module = _signals_module(session, DAY, due=True)
        recent = _recent_quality(session, DAY, later.astimezone(chain.CST))[-1]
        assert module["metrics"]["run_id"] == expected
        assert module["metrics"]["acceptance_verdict"] == recent["acceptance"] == "FAIL"
        assert module["status"] == "failed"
        if manual_eod:
            assert recent["eod"].startswith("failed/")
