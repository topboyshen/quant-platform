"""Shared frozen input parameters for independent validation engines.

Only frozen input protocols, field definitions and parameter lists live here.
Candidate screening, execution, cash and return logic remain separate in each
engine implementation.
"""

from __future__ import annotations

from copy import deepcopy

from qp.signals.return_convention import RETURN_CONVENTION_VERSION

C3_EVENT_SET = "weekly_macd"
C3_HORIZON = 20
C3_CALENDAR_START = "2020-01-02"
C3_CALENDAR_END = "2026-11-13"
BENCHMARK_CODE = "510300"
NOTIONAL = 1_000_000.0
LOT = 100

COST_MODELS: dict[str, dict[str, float | str]] = {
    "primary": {
        "name": "primary",
        "commission_rate": 0.0003,
        "min_commission": 5.0,
        "slippage": 0.0005,
        "stamp_duty": 0.0,
    },
    "double": {
        "name": "double",
        "commission_rate": 0.0006,
        "min_commission": 10.0,
        "slippage": 0.001,
        "stamp_duty": 0.0,
    },
}

C3_PARAMETERS: dict = {
    "case": "c3_t20",
    "event_set": C3_EVENT_SET,
    "horizon": C3_HORIZON,
    "notional": NOTIONAL,
    "lot": LOT,
    "benchmark_code": BENCHMARK_CODE,
    "price_basis": "adjusted_total_return_with_raw_fallback",
    "selection": {
        "event_set": "weekly_macd",
        "predicate": "allowed_first == false",
        "decision_date": "first_decision_date",
    },
    "cost_models": deepcopy(COST_MODELS),
    "return_convention": RETURN_CONVENTION_VERSION,
}

C3_COMPARE_FIELDS: tuple[str, ...] = (
    "code",
    "data_date",
    "decision_date",
    "selected",
    "exclusion_reason",
    "status",
    "entry_date",
    "exit_date",
    "entry_price",
    "buy_price",
    "shares",
    "buy_amount",
    "buy_fee",
    "cash_after_buy",
    "exit_price",
    "sell_price",
    "sell_amount",
    "sell_fee",
    "cash_final",
    "gross_return",
    "net_return",
    "benchmark_net_return",
    "excess_return",
    "mdd",
    "benchmark_mdd",
)

C13_PARAMETERS: dict = {
    "case": "c13_same_pool",
    "benchmark_code": BENCHMARK_CODE,
    "lookback": 250,
    "top_k": 8,
    "rebalance_sessions": 20,
    "min_amount": 5_000_000.0,
    "commission": 0.0003,
    "min_commission": 5.0,
    "slippage": 0.0005,
    "stamp_duty": 0.0,
    "lot": LOT,
    "initial": 1_000_000.0,
    "notional": 300_000.0,
    "history_start": "2013-01-01",
    "bar_start": "2013-01-01",
    "bar_end": "2026-12-31",
    "price_basis": "adjusted_total_return_with_raw_fallback",
    "return_convention": RETURN_CONVENTION_VERSION,
    "portfolio_modes": (
        "c13",
        "ew_same_pool_20d",
        "ew_broad_20d",
        "benchmark_510300",
    ),
}

C13_REBALANCE_FIELDS: tuple[str, ...] = (
    "portfolio",
    "signal_date",
    "execute_date",
    "target",
    "eligible",
    "missing",
    "fills",
    "traded",
    "value_open",
    "turnover",
    "n_target",
    "n_eligible",
    "cash_after",
    "shares_after",
    "nav_close",
)

C13_SUMMARY_FIELDS: tuple[str, ...] = (
    "portfolio",
    "return_status",
    "total_return",
    "cagr",
    "vol",
    "sharpe",
    "max_drawdown",
    "yearly",
    "rolling_3y",
    "avg_exposure",
    "avg_positions",
    "min_positions",
    "max_positions",
    "avg_turnover",
    "initial_nav",
    "final_nav",
    "nav_count",
    "nav_min",
    "nav_max",
    "rebalances_count",
    "missing_events",
)
