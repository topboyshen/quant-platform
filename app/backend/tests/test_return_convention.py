"""Canonical return convention: initial-notional equity, same-cost net benchmark."""

from __future__ import annotations

import datetime as dt

import pytest

from qp.market.kline import DailyBar
from qp.signals.outcome_core import OutcomeSettings, evaluate_decision
from qp.signals.return_convention import (
    LEGACY_RETURN_CONVENTION,
    RETURN_CONVENTION_VERSION,
    compute_benchmark_return,
    compute_excess,
    compute_ledger,
    return_metrics,
)

DAY = dt.date(2027, 3, 1)
SESSIONS = []
_cursor = DAY + dt.timedelta(days=1)
while len(SESSIONS) < 20:
    if _cursor.weekday() < 5:
        SESSIONS.append(_cursor)
    _cursor += dt.timedelta(days=1)


def _bar(day: dt.date, *, open_: float, close: float, high: float | None = None, low: float | None = None) -> DailyBar:
    return DailyBar(
        day,
        open=open_,
        high=high if high is not None else max(open_, close),
        low=low if low is not None else min(open_, close),
        close=close,
        volume=1000.0,
    )


def _code_bars() -> list[DailyBar]:
    bars = [_bar(DAY, open_=9.8, close=9.8, high=9.9, low=9.7)]
    bars.append(_bar(SESSIONS[0], open_=10.0, close=10.2, high=10.4, low=9.9))
    bars.append(_bar(SESSIONS[1], open_=10.2, close=10.5, high=10.6, low=10.0))
    bars.append(_bar(SESSIONS[2], open_=10.5, close=10.7, high=10.8, low=10.3))
    bars.append(_bar(SESSIONS[3], open_=10.7, close=11.0, high=11.2, low=10.6))
    for index, day in enumerate(SESSIONS[4:], start=5):
        bars.append(_bar(day, open_=11.0, close=11.0 + index * 0.01, high=11.3, low=10.8))
    return bars


def _benchmark_bars() -> list[DailyBar]:
    return [
        _bar(day, open_=100.0, close=100.0 + index * 0.5, high=112.0, low=99.0)
        for index, day in enumerate(SESSIONS, start=1)
    ]


def _decision() -> dict:
    return {"decision_id": 1, "decision_date": DAY, "reference_close": 9.8, "completed_horizons": set()}


def _settings(**overrides) -> OutcomeSettings:
    values = {
        "benchmark_code": "510300",
        "notional": 100_000.0,
        "commission_rate": 0.0003,
        "min_commission": 5.0,
        "slippage_rate": 0.0005,
        "stamp_duty_rate": 0.0,
    }
    values.update(overrides)
    return OutcomeSettings(**values)


def _params(settings: OutcomeSettings) -> dict:
    return {
        "notional": settings.notional,
        "lot_size": settings.lot_size,
        "commission_rate": settings.commission_rate,
        "min_commission": settings.min_commission,
        "slippage_rate": settings.slippage_rate,
        "stamp_duty_rate": settings.stamp_duty_rate,
    }


def test_canonical_ledger_uses_initial_notional_equity_and_costs():
    ledger = compute_ledger(
        10.0,
        10.2,
        notional=100_000.0,
        lot_size=100,
        commission_rate=0.0003,
        min_commission=5.0,
        slippage_rate=0.0005,
        stamp_duty_rate=0.0,
    )
    assert ledger is not None
    assert ledger.convention == RETURN_CONVENTION_VERSION
    assert ledger.shares == 9900
    assert ledger.entry_fill == pytest.approx(10.005)
    assert ledger.exit_fill == pytest.approx(10.1949)
    assert ledger.buy_amount == pytest.approx(99049.5)
    assert ledger.buy_fee == pytest.approx(29.71485)
    assert ledger.cash_after_buy == pytest.approx(920.78515)
    assert ledger.sell_amount == pytest.approx(100929.51)
    assert ledger.sell_fee == pytest.approx(30.278853)
    assert ledger.final_equity == pytest.approx(101820.016297, abs=1e-9)
    assert ledger.gross_return == pytest.approx(0.02)
    assert ledger.gross_return_on_notional == pytest.approx(0.0198)
    assert ledger.invested_fraction == pytest.approx(0.990495)
    assert ledger.fees_return == pytest.approx(60.0 / 100_000.0, abs=1e-7)
    assert ledger.slippage_return == pytest.approx(0.0009999, abs=1e-12)
    assert ledger.net_return == pytest.approx(0.01820016297, abs=1e-11)
    assert ledger.net_return == pytest.approx(
        ledger.gross_return_on_notional - ledger.slippage_return - ledger.fees_return,
        abs=1e-12,
    )


def test_canonical_ledger_rejects_a_lot_whose_fees_breach_the_notional():
    # One 100-share lot costs 99,999.975 before commission, so fees exceed 100,000.
    assert (
        compute_ledger(
            999.5,
            999.5,
            notional=100_000.0,
            lot_size=100,
            commission_rate=0.0003,
            min_commission=5.0,
            slippage_rate=0.0005,
            stamp_duty_rate=0.0,
        )
        is None
    )
    # Without a commission constraint the same lot is affordable; the shared rules apply both.
    assert compute_ledger(999.5, 999.5, notional=100_000.0, min_commission=0.0, commission_rate=0.0) is not None


def test_benchmark_uses_the_same_cost_model_and_excess_is_net_minus_net():
    benchmark = compute_benchmark_return(
        100.0,
        100.5,
        notional=100_000.0,
        lot_size=100,
        commission_rate=0.0003,
        min_commission=5.0,
        slippage_rate=0.0005,
        stamp_duty_rate=0.0,
    )
    assert benchmark.gross_return == pytest.approx(0.005)
    assert benchmark.net_return == pytest.approx(0.003056400675, abs=1e-12)
    assert benchmark.net_return != pytest.approx(benchmark.gross_return)
    assert benchmark.ledger is not None and benchmark.ledger.shares == 900
    assert benchmark.ledger.entry_fill == pytest.approx(100.05)
    assert benchmark.ledger.sell_amount == pytest.approx(90404.775)
    assert compute_excess(0.01820016297, benchmark.net_return) == pytest.approx(0.01820016297 - benchmark.net_return)
    assert compute_excess(0.01, None) is None
    metrics = return_metrics(
        gross_return=0.02,
        net_return=0.01820016297,
        benchmark_gross_return=benchmark.gross_return,
        benchmark_net_return=benchmark.net_return,
    )
    assert metrics == {
        "gross_return": 0.02,
        "net_return": 0.01820016297,
        "benchmark_gross_return": benchmark.gross_return,
        "benchmark_net_return": benchmark.net_return,
        "excess_vs_gross_benchmark": pytest.approx(0.01820016297 - benchmark.gross_return),
        "excess_vs_net_benchmark": pytest.approx(0.01820016297 - benchmark.net_return),
    }
    empty = return_metrics(
        gross_return=None,
        net_return=None,
        benchmark_gross_return=None,
        benchmark_net_return=None,
    )
    assert all(value is None for value in empty.values())
    assert set(empty) == {
        "gross_return",
        "net_return",
        "benchmark_gross_return",
        "benchmark_net_return",
        "excess_vs_gross_benchmark",
        "excess_vs_net_benchmark",
    }


def test_benchmark_unaffordable_leaves_benchmark_and_excess_empty():
    settings = _settings(notional=5_000.0)
    rows = {
        row["horizon_sessions"]: row
        for row in evaluate_decision(
            _decision(),
            code_bars=_code_bars(),
            benchmark_bars=_benchmark_bars(),
            as_of=SESSIONS[-1],
            settings=settings,
            sessions=SESSIONS,
        )
    }
    one = rows[1]
    assert one["fill_status"] == "filled"
    assert one["net_return"] is not None
    assert one["benchmark_return"] is None
    assert one["excess_return"] is None
    assert one["details"]["benchmark_gross_return"] == pytest.approx(0.005)
    assert one["details"]["benchmark_shares"] is None


def test_kernel_outcome_emits_canonical_convention_fields():
    settings = _settings()
    rows = {
        row["horizon_sessions"]: row
        for row in evaluate_decision(
            _decision(),
            code_bars=_code_bars(),
            benchmark_bars=_benchmark_bars(),
            as_of=SESSIONS[-1],
            settings=settings,
            sessions=SESSIONS,
        )
    }
    one = rows[1]
    ledger = compute_ledger(10.0, 10.2, **_params(settings))
    benchmark = compute_benchmark_return(100.0, 100.5, **_params(settings))
    assert ledger is not None and benchmark.net_return is not None
    assert one["return_convention"] == RETURN_CONVENTION_VERSION
    assert one["details"]["return_convention"] == RETURN_CONVENTION_VERSION
    assert one["gross_return"] == pytest.approx(ledger.gross_return)
    assert one["net_return"] == pytest.approx(ledger.net_return)
    assert one["benchmark_return"] == pytest.approx(benchmark.net_return)
    assert one["excess_return"] == pytest.approx(ledger.net_return - benchmark.net_return)
    assert one["excess_return"] != pytest.approx(ledger.net_return - benchmark.gross_return)
    details = one["details"]
    assert details["benchmark_net_return"] == pytest.approx(benchmark.net_return)
    assert details["benchmark_gross_return"] == pytest.approx(benchmark.gross_return)
    assert details["excess_vs_net_benchmark"] == pytest.approx(ledger.net_return - benchmark.net_return)
    assert details["excess_vs_gross_benchmark"] == pytest.approx(ledger.net_return - benchmark.gross_return)
    assert details["shares"] == ledger.shares
    assert details["entry_fill"] == pytest.approx(ledger.entry_fill)
    assert details["exit_fill"] == pytest.approx(ledger.exit_fill)
    assert details["cash_after_buy"] == pytest.approx(ledger.cash_after_buy)
    assert details["final_equity"] == pytest.approx(ledger.final_equity)
    assert details["fees_return"] == pytest.approx(ledger.fees_return)
    assert details["slippage_return"] == pytest.approx(ledger.slippage_return)
    assert details["gross_return_on_notional"] == pytest.approx(ledger.gross_return_on_notional)
    assert details["invested_fraction"] == pytest.approx(ledger.invested_fraction)
    assert details["benchmark_gross_return"] == pytest.approx(benchmark.gross_return)
    assert details["benchmark_entry_fill"] == pytest.approx(benchmark.ledger.entry_fill)
    assert details["benchmark_exit_fill"] == pytest.approx(benchmark.ledger.exit_fill)
    assert details["benchmark_shares"] == benchmark.ledger.shares
    assert LEGACY_RETURN_CONVENTION not in {one["return_convention"], details["return_convention"]}


def test_pending_exit_does_not_emit_gross_benchmark_as_net_benchmark():
    decision = {"decision_id": 1, "decision_date": "2026-11-02", "reference_close": 1.0, "completed_horizons": set()}
    code = [
        _bar(dt.date(2026, 11, 2), open_=1.0, close=1.0),
        _bar(dt.date(2026, 11, 3), open_=1.0, close=1.02),
        _bar(dt.date(2026, 11, 4), open_=1.01, close=1.01),
        _bar(dt.date(2026, 11, 5), open_=0.90, close=0.90, high=0.90, low=0.90),
        _bar(dt.date(2026, 11, 6), open_=0.80, close=0.80),
    ]
    bench = [_bar(row.date, open_=1.0, close=1.0) for row in code]
    row = {
        row["horizon_sessions"]: row
        for row in evaluate_decision(decision, code_bars=code, benchmark_bars=bench, as_of=dt.date(2026, 11, 6))
    }[3]
    assert row["fill_reason"] == "limit_down_no_executable_liquidity"
    assert row["fill_status"] == "unfilled"
    assert row["net_return"] is None
    assert row["benchmark_return"] is None
    assert row["excess_return"] is None
    assert row["return_convention"] == RETURN_CONVENTION_VERSION


def test_convention_constants_are_distinct():
    assert RETURN_CONVENTION_VERSION != LEGACY_RETURN_CONVENTION
    assert RETURN_CONVENTION_VERSION and LEGACY_RETURN_CONVENTION


def test_migration_0021_marks_existing_rows_legacy_without_rewriting_values(engine):
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from test_m4_outcomes import cleanup, seed_decision

    from qp.cli import _alembic_cfg
    from qp.models.signals import DecisionOutcome

    decision_id = seed_decision(engine)
    try:
        with Session(engine) as session:
            session.add(
                DecisionOutcome(
                    decision_id=decision_id,
                    horizon_sessions=1,
                    entry_date=DAY,
                    exit_date=DAY,
                    entry_price=10.0,
                    exit_price=10.2,
                    gross_return=0.02,
                    net_return=0.0183693048,
                    benchmark_return=0.005,
                    excess_return=0.0133693048,
                    fill_status="filled",
                    fill_reason="next_session_open",
                    details={},
                )
            )
            session.commit()
        migration = ScriptDirectory.from_config(_alembic_cfg()).get_revision("0021").module
        with Session(engine) as session:
            with Operations.context(MigrationContext.configure(session.connection())):
                migration.downgrade()
                migration.upgrade()
            session.commit()
        with Session(engine) as session:
            row = session.scalar(
                select(DecisionOutcome).where(
                    DecisionOutcome.decision_id == decision_id,
                    DecisionOutcome.horizon_sessions == 1,
                )
            )
            assert row is not None
            assert row.return_convention == LEGACY_RETURN_CONVENTION
            assert float(row.gross_return) == pytest.approx(0.02)
            assert float(row.net_return) == pytest.approx(0.0183693048)
            assert float(row.benchmark_return) == pytest.approx(0.005)
            assert float(row.excess_return) == pytest.approx(0.0133693048)
    finally:
        cleanup(engine)
