import datetime as dt

from sqlalchemy import delete
from sqlalchemy.orm import Session

from qp.models.market import TradingDay
from qp.models.signals import EodRun, RiskSnapshot, ShadowOutcome, ShadowSignal, TargetDecision
from qp.signals import chain, weekly_risk_review

START = dt.date(2026, 12, 14)
END = dt.date(2026, 12, 21)
FIRST = dt.date(2026, 11, 13)
ONE = dt.timedelta(days=1)


def _time(day):
    return dt.datetime.combine(day, dt.time(16), tzinfo=chain.CST)


def _run(session, day, states, *, source="timer", attempt=1):
    failures = states.count("data_failed")
    run = EodRun(
        decision_date=day,
        attempt_no=attempt,
        status="partial" if failures else "success",
        target_count=len(states),
        evaluated_count=len(states),
        failed_count=failures,
        started_at=_time(day),
        finished_at=_time(day),
        details={"batch_source": source},
    )
    session.add(run)
    session.flush()
    rows = []
    for index, state in enumerate(states):
        risk = state if state in {"blocked", "allowed"} else "not_applicable"
        raw_signals = (
            [{"signal_type": "weekly_macd_golden_cross", "detail": {"data_date": day.isoformat()}}]
            if risk != "not_applicable"
            else []
        )
        rows.append(
            {
                "code": f"T{index}",
                "decision_state": state,
                "data_status": "failed" if state == "data_failed" else "ok",
                "risk_action": risk,
                "raw_trigger_count": len(raw_signals),
                "raw_signals": raw_signals,
                "reason_code": state,
            }
        )
    decisions = [TargetDecision(run_id=run.run_id, decision_date=day, **row) for row in rows]
    session.add_all(decisions)
    session.flush()
    chain.register_run(session, run=run, decisions=rows, run_status=run.status, source=source, now=run.finished_at)
    return decisions


def _settle(session, decision, days, *, visible=None, **outcome):
    signal = ShadowSignal(
        decision_date=decision.decision_date,
        code=decision.code,
        source_decision_id=decision.id,
        source_run_id=decision.run_id,
        raw_trigger_count=decision.raw_trigger_count,
        recorded_at=_time(decision.decision_date),
    )
    session.add(signal)
    session.flush()
    session.add(
        ShadowOutcome(
            shadow_id=signal.id,
            horizon_sessions=20,
            entry_date=days[0],
            exit_date=days[19],
            created_at=_time(visible or days[19]),
            **outcome,
        )
    )
    return signal


def test_weekly_review_excludes_conflicting_entries_visible_by_week_end(engine, monkeypatch):
    monkeypatch.setenv("QP_RECORD_CHAIN", "1")
    days = [FIRST + index * ONE for index in range((END - FIRST).days) if (FIRST + index * ONE).weekday() < 5]
    with Session(engine) as session:
        session.execute(delete(EodRun).where(EodRun.decision_date.between(FIRST, END)))
        session.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.date.between(FIRST, END)))
        session.add_all(TradingDay(origin="qp", date=day, is_open=True, source="test") for day in days)
        session.flush()
        decisions = _run(session, days[1], ["blocked"] * 3)
        cases = [(0.5, days[4], "filled"), (0.02, END, "filled"), (0.6, days[4], "unfilled")]
        for decision, (net, visible, status) in zip(decisions, cases, strict=True):
            sample = _settle(
                session, decision, days[2:], entry_price=10, fill_status="filled", net_return=net, excess_return=0.01
            )
            session.add(
                ShadowOutcome(
                    shadow_id=sample.id,
                    horizon_sessions=3,
                    entry_date=days[2],
                    exit_date=days[4],
                    created_at=_time(visible),
                    fill_status=status,
                    fill_reason="limit_up_no_executable_liquidity" if status == "unfilled" else None,
                    entry_price=11 if status == "filled" else None,
                )
            )
        session.flush()
        review = weekly_risk_review.build(session, start=START, end=END)["shadow"]
        assert (review["due"], review["filled"], review["uncertain"], review["missing"]) == (3, 1, 2, 0)
        assert review["avg_net_return"] == 0.02


def test_weekly_risk_review_uses_due_week_and_visible_effective_attempt(engine, monkeypatch):
    monkeypatch.setenv("QP_RECORD_CHAIN", "1")
    days = [FIRST + index * ONE for index in range((END - FIRST).days + 1) if (FIRST + index * ONE).weekday() < 5]
    with Session(engine) as session:
        session.execute(delete(EodRun).where(EodRun.decision_date.between(FIRST, END)))
        session.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.date.between(FIRST, END)))
        session.add_all(TradingDay(origin="qp", date=day, is_open=True, source="test") for day in days)
        session.flush()
        # 11/16 exits 12/14. Review the closed week's matured cohort independently of activity.
        gain, uncertain, unfilled, late = _run(session, days[1], ["blocked"] * 4)
        _settle(session, gain, days[2:], fill_status="filled", net_return=0.04, excess_return=0.02)
        _settle(session, uncertain, days[2:], fill_status="uncertain", fill_reason="queue_uncertain")
        _settle(session, unfilled, days[2:], fill_status="unfilled")
        late_sample = _settle(
            session, late, days[2:], fill_status="filled", net_return=-0.30, excess_return=-0.20, visible=END
        )
        # A visible T+3 fill cannot stand in for a T+20 result collected next week.
        session.add(
            ShadowOutcome(
                shadow_id=late_sample.id,
                horizon_sessions=3,
                entry_date=days[2],
                exit_date=days[4],
                created_at=_time(days[4]),
                fill_status="filled",
                net_return=0.25,
                excess_return=0.10,
            )
        )
        (outside,) = _run(session, FIRST, ["blocked"])
        _settle(session, outside, days[1:], fill_status="filled", net_return=-0.1, excess_return=-0.2)
        (superseded,) = _run(session, days[2], ["blocked"])
        _settle(session, superseded, days[3:], fill_status="filled", net_return=-0.1, excess_return=-0.2)
        _run(session, days[2], ["no_trigger"], attempt=2)
        _, triggered, _ = _run(session, START, ["no_trigger", "blocked", "allowed"])
        session.add(
            RiskSnapshot(
                run_id=triggered.run_id,
                decision_at=_time(START),
                level="critical",
                values={"vix": 22},
                observed_at={"vix": _time(START).timestamp()},
            )
        )
        _run(session, START, ["blocked"], source="manual", attempt=2)
        _run(session, END - 3 * ONE, ["data_failed"])
        _run(session, END, ["blocked"])
        session.flush()

        result = weekly_risk_review.build(session, start=START, end=END)
        assert (result["start"], result["end"]) == ("2026-12-14", "2026-12-20")
        assert (result["decisions"], result["triggered"], result["blocked"], result["allowed"]) == (4, 2, 1, 1)
        assert result["session_days"] == 2
        assert result["data_failed"] == 1
        assert result["blocked_reasons"] == {"vix": 1, "macro_missing": 0, "growth_risk": 0, "other": 0}
        assert result["shadow"] == {
            "due": 4,
            "filled": 1,
            "positive": 1,
            "negative": 0,
            "unfilled": 1,
            "uncertain": 1,
            "missing": 1,
            "unknown_calendar": 0,
            "avg_net_return": 0.04,
            "avg_excess_return": 0.02,
        }

        # A newly unprovable exit can affect this week's total. An older
        # missing calendar day with 20 later sessions before start cannot.
        earlier = FIRST - 4 * ONE
        session.add(TradingDay(origin="qp", date=earlier, is_open=True, source="test"))
        _run(session, earlier, ["blocked"])
        session.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.date == days[2]))
        review = weekly_risk_review.build(session, start=START, end=END)["shadow"]
        assert (review["due"], review["unknown_calendar"]) == (0, 5)
