"""Outcome explainability: formal settlement and both shadow settlements."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session

from qp.market.kline import DailyBar
from qp.models.ops import JobRun
from qp.models.signals import (
    DecisionOutcome,
    EodRun,
    RuleShadowOutcome,
    RuleShadowSignal,
    ShadowOutcome,
    ShadowSignal,
    TargetDecision,
)
from qp.signals.outcome_explain import JOB_NAMES, explain_outcome, markdown, report
from qp.signals.outcomes import evaluate_decision
from qp.signals.return_roles import COUNTERFACTUAL_UNGATED, stamp

DAY = dt.date(2026, 11, 2)
SESSIONS = [dt.date(2026, 11, 3), dt.date(2026, 11, 4), dt.date(2026, 11, 5)]
CODE = "510300"
BENCHMARK = "510300"
RULE_VERSION = "qp-swing.v2"


def _bar(day: dt.date, open_: float, close: float) -> DailyBar:
    return DailyBar(
        date=day,
        open=open_,
        high=max(open_, close) + 0.02,
        low=min(open_, close) - 0.02,
        close=close,
        volume=1_000_000.0,
    )


def _code_bars(*, drop_exit: bool = False) -> list[DailyBar]:
    bars = [
        _bar(DAY, 1.05, 1.08),
        _bar(SESSIONS[0], 1.04, 1.07),
        _bar(SESSIONS[1], 1.06, 1.08),
        _bar(SESSIONS[2], 1.07, 1.09),
    ]
    if drop_exit:
        bars = [bar for bar in bars if bar.date != SESSIONS[2]]
    return bars


def _benchmark_bars(*, drop_entry: bool = False) -> list[DailyBar]:
    bars = [_bar(day, 1.0, 1.0) for day in [DAY, *SESSIONS]]
    if drop_entry:
        bars = [bar for bar in bars if bar.date != SESSIONS[0]]
    return bars


def _rows(
    reference_close: float,
    *,
    code_bars: list[DailyBar] | None = None,
    benchmark_bars: list[DailyBar] | None = None,
    data_gaps: list[dict] | None = None,
) -> dict[int, dict]:
    decision = {
        "decision_id": 1,
        "decision_date": DAY,
        "reference_close": reference_close,
        "completed_horizons": set(),
    }
    return {
        row["horizon_sessions"]: row
        for row in evaluate_decision(
            decision,
            code_bars=code_bars or _code_bars(),
            benchmark_bars=benchmark_bars or _benchmark_bars(),
            as_of=SESSIONS[-1],
            sessions=SESSIONS,
            data_gaps=data_gaps,
        )
    }


def _explain(row: dict, *, source: str = "decision_outcome", code: str = CODE) -> dict:
    return explain_outcome(
        source=source,
        fill_status=row["fill_status"],
        fill_reason=row["fill_reason"],
        entry_date=row["entry_date"],
        exit_date=row["exit_date"],
        entry_price=row["entry_price"],
        exit_price=row["exit_price"],
        gross_return=row["gross_return"],
        net_return=row["net_return"],
        benchmark_return=row["benchmark_return"],
        excess_return=row["excess_return"],
        details=row["details"],
        horizon_sessions=row["horizon_sessions"],
        code=code,
    )


def test_normal_overnight_gap_is_computed_with_price_and_dates():
    row = _rows(1.08)[1]
    assert row["fill_status"] == "filled"

    explanation = _explain(row)

    assert explanation["computed"] is True
    assert explanation["reason_class"] == "computed"
    assert explanation["why_not_computed"] is None
    assert explanation["price_basis"] == "uncertain"
    assert explanation["window_basis"] == "calendar"
    assert explanation["holding_period"] == {
        "horizon_sessions": 1,
        "entry_date": "2026-11-03",
        "exit_date": "2026-11-03",
        "window_basis": "calendar",
        "shifted": False,
        "exit_date_recorded": True,
    }
    assert explanation["entry"] == {
        "date": "2026-11-03",
        "price": pytest.approx(1.04),
        "raw_open": pytest.approx(1.04),
        "fill": pytest.approx(1.04052),
    }
    assert explanation["exit"]["date"] == "2026-11-03"
    assert explanation["exit"]["price"] == pytest.approx(1.07)
    assert explanation["returns"]["net_return"] is not None
    assert "已计算" in explanation["summary"]


def test_price_basis_conflict_is_not_computed_and_keeps_evidence():
    row = _rows(1.0)[1]
    assert row["fill_status"] == "uncertain"
    assert row["fill_reason"] == "price_basis_conflict"

    explanation = _explain(row)

    assert explanation["computed"] is False
    assert explanation["reason_class"] == "price_basis_conflict"
    assert explanation["why_not_computed"] == "price_basis_conflict"
    assert explanation["price_basis"] == "conflict"
    assert explanation["returns"]["net_return"] is None
    assert "reference_close_mismatch" in explanation["evidence"]["conflict_kinds"]
    assert explanation["evidence"]["compared_bar_rule"] == "decision_date_close"
    assert explanation["entry"]["date"] == "2026-11-03"
    assert "价格口径冲突" in explanation["summary"]


def test_filled_row_with_conflict_basis_is_not_treated_as_computed():
    explanation = explain_outcome(
        source="decision_outcome",
        fill_status="filled",
        fill_reason="next_session_open",
        entry_date=SESSIONS[0],
        exit_date=SESSIONS[0],
        entry_price=1.04,
        exit_price=1.07,
        gross_return=0.0288,
        net_return=0.01,
        benchmark_return=0.0,
        excess_return=0.01,
        details={"price_basis": "conflict", "conflict_kinds": ["reference_close_mismatch"]},
    )

    assert explanation["computed"] is False
    assert explanation["reason_class"] == "price_basis_conflict"
    assert explanation["why_not_computed"] == "price_basis_conflict"
    assert explanation["returns"]["net_return"] == pytest.approx(0.01)


def test_missing_exit_bar_is_unfilled_without_extending_the_holding_period():
    row = _rows(1.08, code_bars=_code_bars(drop_exit=True))[3]
    assert row["fill_status"] == "unfilled"
    assert row["fill_reason"] == "exit_bar_missing_or_suspended"

    explanation = _explain(row)

    assert explanation["computed"] is False
    assert explanation["reason_class"] == "missing_market_data"
    assert explanation["why_not_computed"] == "exit_bar_missing_or_suspended"
    assert explanation["window_basis"] == "calendar"
    assert explanation["holding_period"]["horizon_sessions"] == 3
    assert explanation["holding_period"]["shifted"] is False
    assert explanation["holding_period"]["exit_date_recorded"] is False
    assert explanation["entry"]["date"] == "2026-11-03"
    assert "未顺延" in explanation["summary"]


def test_missing_benchmark_day_is_a_data_gap_not_a_shifted_window():
    gaps: list[dict] = []
    rows = _rows(1.08, benchmark_bars=_benchmark_bars(drop_entry=True), data_gaps=gaps)
    assert 1 not in rows and 3 not in rows
    assert gaps and {gap["reason"] for gap in gaps} == {"benchmark_bar_missing"}
    assert all(gap["date"] == "2026-11-03" for gap in gaps)


@pytest.mark.parametrize(
    ("fill_status", "fill_reason", "net_return", "expected"),
    [
        ("filled", "next_session_open", 0.01, "computed"),
        ("uncertain", "queue_uncertain", None, "queue_uncertain"),
        ("unfilled", "limit_up_no_executable_liquidity", None, "no_executable_liquidity"),
        ("unfilled", "entry_bar_invalid:high_below_low", None, "missing_market_data"),
        ("unfilled", "benchmark_bar_missing", None, "missing_benchmark_data"),
        ("unfilled", "decision_reference_close_missing", None, "missing_reference_close"),
        ("unfilled", "notional_below_one_board_lot", None, "position_sizing"),
        ("filled", None, None, "incomplete_fill"),
        ("unfilled", "something_else", None, "unfilled"),
        ("uncertain", "something_else", None, "uncertain"),
        (None, None, None, "unknown"),
    ],
)
def test_reason_classification(fill_status, fill_reason, net_return, expected):
    explanation = explain_outcome(
        source="shadow_outcome",
        fill_status=fill_status,
        fill_reason=fill_reason,
        entry_date=None,
        exit_date=None,
        entry_price="not-a-number",
        exit_price=None,
        gross_return=None,
        net_return=net_return,
        benchmark_return=None,
        excess_return=None,
        details={"entry_open": "not-a-number"},
    )

    assert explanation["reason_class"] == expected
    assert explanation["computed"] is (expected == "computed")
    assert explanation["price_basis"] == "not_provided"
    assert explanation["window_basis"] == "unknown"
    assert explanation["entry"]["price"] is None
    assert explanation["entry"]["raw_open"] is None
    assert explanation["summary"]


def test_report_warns_when_rows_and_job_runs_are_missing(engine):
    _cleanup(engine)
    try:
        with Session(engine) as session:
            session.add(
                JobRun(
                    job_name="signals.shadow_outcomes",
                    status="succeeded",
                    trigger="manual",
                    result={"as_of": DAY.isoformat(), "skipped": "trading_calendar_missing"},
                )
            )
            session.commit()
            out = report(session, decision_date=DAY, code="000000")
        warning_codes = {warning["code"] for warning in out["warnings"]}
        assert "no_rows_job_skipped" in warning_codes
        assert "no_rows_no_job_run" in warning_codes
    finally:
        _cleanup(engine)


def test_report_warns_on_legacy_row_without_window_or_price_basis(engine):
    _cleanup(engine)
    try:
        with Session(engine) as session:
            run = EodRun(decision_date=DAY, attempt_no=1, status="success", decision_outcome="emitted")
            session.add(run)
            session.flush()
            decision = TargetDecision(
                run_id=run.run_id,
                decision_date=DAY,
                code=CODE,
                name="沪深300ETF",
                data_status="ok",
                decision_state="allowed",
                risk_action="allowed",
                reason_code="trigger",
                reference_close=1.08,
                raw_trigger_count=1,
            )
            session.add(decision)
            session.flush()
            session.add(
                DecisionOutcome(
                    decision_id=decision.id,
                    horizon_sessions=1,
                    entry_date=SESSIONS[0],
                    exit_date=SESSIONS[0],
                    net_return=0.01,
                    fill_status="filled",
                    details={},
                )
            )
            session.commit()
            out = report(session, decision_date=DAY, sources=("decision_outcome",))
        row = out["sources"][0]["rows"][0]
        assert row["explanation"]["computed"] is True
        assert row["explanation"]["price_basis"] == "not_provided"
        assert row["explanation"]["window_basis"] == "unknown"
        warning_codes = {warning["code"] for warning in out["warnings"]}
        assert "legacy_window_basis_unknown" in warning_codes
        assert "computed_without_price_basis" in warning_codes
    finally:
        _cleanup(engine)


def _outcome_fields(row: dict) -> dict:
    return {
        "horizon_sessions": row["horizon_sessions"],
        "entry_date": row["entry_date"],
        "exit_date": row["exit_date"],
        "entry_price": row["entry_price"],
        "exit_price": row["exit_price"],
        "gross_return": row["gross_return"],
        "net_return": row["net_return"],
        "benchmark_return": row["benchmark_return"],
        "excess_return": row["excess_return"],
        "fill_status": row["fill_status"],
        "fill_reason": row["fill_reason"],
    }


def _cleanup(engine) -> None:
    with Session(engine) as session:
        for model in (RuleShadowOutcome, ShadowOutcome, DecisionOutcome):
            session.execute(delete(model))
        for model in (RuleShadowSignal, ShadowSignal, TargetDecision, EodRun):
            session.execute(delete(model))
        session.execute(delete(JobRun).where(JobRun.job_name.in_(JOB_NAMES.values())))
        session.commit()


def _seed(engine) -> dict[str, int]:
    normal = _rows(1.08)[1]
    conflict = _rows(1.0)[1]
    missing_exit = _rows(1.08, code_bars=_code_bars(drop_exit=True))[3]
    with Session(engine) as session:
        run = EodRun(
            decision_date=DAY,
            attempt_no=1,
            status="success",
            decision_outcome="emitted",
        )
        session.add(run)
        session.flush()
        decision = TargetDecision(
            run_id=run.run_id,
            decision_date=DAY,
            code=CODE,
            name="沪深300ETF",
            data_status="ok",
            decision_state="allowed",
            risk_action="allowed",
            reason_code="trigger",
            reference_close=1.0,
            raw_trigger_count=1,
        )
        session.add(decision)
        session.flush()
        session.add(DecisionOutcome(decision_id=decision.id, details=conflict["details"], **_outcome_fields(conflict)))
        # A later attempt was blocked. Leave source_run_id absent to exercise
        # historical shadow rows whose decision FK is their only run evidence.
        retry = EodRun(decision_date=DAY, attempt_no=2, status="success", decision_outcome="blocked")
        session.add(retry)
        session.flush()
        blocked = TargetDecision(
            run_id=retry.run_id,
            decision_date=DAY,
            code=CODE,
            name="沪深300ETF",
            data_status="ok",
            decision_state="blocked",
            risk_action="blocked",
            reason_code="macro_risk_blocked",
            reference_close=1.08,
            raw_trigger_count=1,
        )
        session.add(blocked)
        session.flush()
        shadow = ShadowSignal(
            decision_date=DAY,
            code=CODE,
            name="沪深300ETF",
            source_decision_id=blocked.id,
            risk_level="critical",
            reason_code="macro_risk_blocked",
            raw_trigger_count=1,
            reference_close=1.08,
        )
        session.add(shadow)
        session.flush()
        session.add(
            ShadowOutcome(
                shadow_id=shadow.id,
                details=stamp(normal["details"], COUNTERFACTUAL_UNGATED),
                **_outcome_fields(normal),
            )
        )
        rule = RuleShadowSignal(
            rule_version=RULE_VERSION,
            signal_type="volume_breakout_ma60_2x",
            decision_date=DAY,
            code=CODE,
            name="沪深300ETF",
            reference_close=1.08,
            volume_ratio=3.2,
        )
        session.add(rule)
        session.flush()
        session.add(
            RuleShadowOutcome(
                signal_id=rule.id,
                details=stamp(missing_exit["details"], COUNTERFACTUAL_UNGATED),
                **_outcome_fields(missing_exit),
            )
        )
        for source, job_name in JOB_NAMES.items():
            result = {
                "as_of": DAY.isoformat(),
                "window_basis": "calendar",
                "checked": 1,
                "inserted": 1,
                "waiting_data": 0,
                "failed": 0,
                "benchmark_ok": True,
            }
            if source == "decision_outcome":
                result.update(
                    {
                        "data_gap_count": 1,
                        "data_gaps": [{"date": "2026-11-03", "reason": "benchmark_bar_missing"}],
                    }
                )
            if source == "shadow_outcome":
                result.update({"skipped": "trading_calendar_incomplete", "calendar_holes": ["2026-11-04"]})
            session.add(
                JobRun(
                    job_name=job_name,
                    status="succeeded",
                    trigger="manual",
                    result=result,
                )
            )
        session.commit()
        return {"decision": decision.id}


def _token(engine) -> str:
    from qp.auth.sessions import create_service_token

    with Session(engine) as session:
        token = create_service_token(session, f"outcome-explain-{uuid.uuid4().hex[:8]}", ["signals:read"])
        session.commit()
    return token


def test_report_covers_formal_and_both_shadow_settlements(engine):
    _cleanup(engine)
    try:
        _seed(engine)
        with Session(engine) as session:
            out = report(session, decision_date=DAY)
        assert out["read_only"] is True
        assert out["totals"]["rows"] == 3
        assert out["totals"]["computed"] == 1
        assert out["totals"]["not_computed"] == 2
        by_source = {block["source"]: block for block in out["sources"]}
        assert set(by_source) == set(JOB_NAMES)
        assert by_source["decision_outcome"]["rows"][0]["explanation"]["reason_class"] == "price_basis_conflict"
        assert by_source["shadow_outcome"]["rows"][0]["explanation"]["reason_class"] == "computed"
        assert by_source["rule_shadow_outcome"]["rows"][0]["explanation"]["reason_class"] == "missing_market_data"
        assert by_source["decision_outcome"]["diagnostics"]["data_gap_count"] == 1
        assert by_source["decision_outcome"]["diagnostics"]["data_gaps"][0]["reason"] == "benchmark_bar_missing"
        assert by_source["shadow_outcome"]["diagnostics"]["skipped"] == "trading_calendar_incomplete"
        assert by_source["shadow_outcome"]["diagnostics"]["calendar_holes"] == ["2026-11-04"]
        text = markdown(out)
        assert "正式结算" in text and "影子结算" in text
        assert "已计算" in text and "未计算" in text
    finally:
        _cleanup(engine)


def test_api_includes_explanations_for_all_three_settlements(engine, client):
    _cleanup(engine)
    try:
        _seed(engine)
        headers = {"authorization": f"Bearer {_token(engine)}"}

        outcomes = client.get("/api/signals/outcomes", headers=headers)
        assert outcomes.status_code == 200
        row = next(row for row in outcomes.json()["rows"] if row["code"] == CODE)
        assert row["explanation"]["computed"] is False
        assert row["explanation"]["reason_class"] == "price_basis_conflict"
        assert row["explanation"]["entry"]["date"] == "2026-11-03"

        shadows = client.get("/api/signals/shadow", headers=headers)
        assert shadows.status_code == 200
        shadow_row = next(row for row in shadows.json()["rows"] if row["code"] == CODE)
        assert shadow_row["outcomes"]["1"]["explanation"]["computed"] is True
        assert shadow_row["outcomes"]["1"]["explanation"]["reason_class"] == "computed"

        rules = client.get("/api/signals/rule-shadow", headers=headers)
        assert rules.status_code == 200
        rule_row = next(row for row in rules.json()["rows"] if row["code"] == CODE)
        assert rule_row["outcomes"]["3"]["explanation"]["reason_class"] == "missing_market_data"
        assert rule_row["outcomes"]["3"]["explanation"]["why_not_computed"] == "exit_bar_missing_or_suspended"
    finally:
        _cleanup(engine)


def test_cli_reports_the_three_settlements(engine, capsys):
    from qp.cli import main

    _cleanup(engine)
    try:
        _seed(engine)
        assert main(["signals", "outcomes-explain", "--date", DAY.isoformat(), "--markdown"]) == 0
        text = capsys.readouterr().out
        assert "# 收益结果解释（2026-11-02）" in text
        assert "正式结算" in text
        assert "影子结算" in text
        assert "规则影子结算" in text
        assert "价格口径冲突" in text
        assert "缺行情" in text
    finally:
        _cleanup(engine)


def test_report_rejects_unknown_source(engine):
    with Session(engine) as session:
        with pytest.raises(ValueError, match="unknown outcome source"):
            report(session, sources=("decision_outcome", "not_a_source"))
        with pytest.raises(ValueError, match="at least one"):
            report(session, sources=())


def test_explain_rejects_unknown_source():
    with pytest.raises(ValueError, match="unknown outcome source"):
        explain_outcome(
            source="not_a_source",
            fill_status="filled",
            fill_reason="next_session_open",
            entry_date=None,
            exit_date=None,
            entry_price=None,
            exit_price=None,
            gross_return=None,
            net_return=None,
            benchmark_return=None,
            excess_return=None,
            details={},
        )
