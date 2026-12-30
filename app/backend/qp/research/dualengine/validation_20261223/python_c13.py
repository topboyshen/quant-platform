"""Adapter feeding the frozen dataset to the existing phase-5 C13 engine."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from collections.abc import Mapping
from typing import Any

from qp.research.freeze import FrozenDataset

from .common import (
    ValidationEngineError,
    as_dataset,
    engine_version_hashes,
    research_modules,
    validate_c13_parameters,
)
from .python_engine import frozen_sqlite_connection

C13_MODE_MAP = {
    "c13": "top",
    "ew_same_pool_20d": "ew",
    "ew_broad_20d": "ew_broad",
    "benchmark_510300": "benchmark",
}

C13_SUMMARY_KEYS = (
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

C13_REBALANCE_KEYS = (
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


def _load_c13_bars(connection: Any, rotation: Any, window_end: dt.date) -> dict[str, list[dict[str, Any]]]:
    """Frozen C13 loader with the upper bar bound extended to the dataset window."""

    qa = rotation.qa
    codes = sorted({target.code for target in qa.TARGETS} | {rotation.BENCHMARK})
    placeholders = ",".join("?" for _ in codes)
    upper = max("2026-12-31", window_end.isoformat())
    query = f"""
        select b.code, b.date,
               case when a.code is null then b.open else a.adj_open end as open,
               case when a.code is null then b.close else a.adj_close end as close,
               b.volume, b.amount
        from bar b
        left join adjust_factor a on a.code = b.code and a.date = b.date
        where b.code in ({placeholders}) and b.date between ? and ?
        order by b.code, b.date
    """
    rows = connection.execute(query, (*codes, "2013-01-01", upper)).fetchall()
    bars: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for code, day, open_, close, volume, amount in rows:
        if open_ is None or not rotation.valid_price(float(open_)):
            continue
        close_value = float(close) if close is not None else None
        bars[str(code)].append(
            {
                "date": qa.parse_date(day),
                "open": float(open_),
                "close": close_value if rotation.valid_price(close_value) else None,
                "volume": float(volume or 0),
                "amount": float(amount or 0),
            }
        )
    return dict(bars)


def run_c13_python(
    dataset: FrozenDataset | Any,
    *,
    parameters: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    handle = as_dataset(dataset)
    validate_c13_parameters(parameters)
    modules = research_modules()
    rotation = modules["c13_evaluation"]
    qa = modules["quality_analysis"]
    window = handle.manifest["parameters"]["research_window"]
    start_date = dt.date.fromisoformat(str(window["start"]))
    end_date = dt.date.fromisoformat(str(window["end"]))
    if start_date > end_date:
        raise ValidationEngineError("C13 research_window start is after end")
    connection = frozen_sqlite_connection(handle)
    original_end = qa.END
    original_bar_end = qa.BAR_END
    try:
        # The frozen phase scripts pin END to the original archive window; reconcile
        # the verified dataset window by temporarily extending that bound only.
        qa.END = end_date
        if end_date.isoformat() > str(qa.BAR_END):
            qa.BAR_END = end_date.isoformat()
        calendar, calendar_source = rotation.build_calendar(connection, start_date, end_date)
        history, _ = rotation.build_calendar(connection, dt.date(2013, 1, 1), start_date - dt.timedelta(days=1))
        bars = _load_c13_bars(connection, rotation, end_date)
    finally:
        qa.END = original_end
        qa.BAR_END = original_bar_end
        connection.close()
    if not calendar:
        raise ValidationEngineError("C13 calendar is empty")
    instrument_codes = {str(row["code"]) for row in handle.read_table("instruments").to_pylist()}
    if instrument_codes and set(bars) != instrument_codes:
        raise ValidationEngineError(
            f"existing c13 loader codes differ from frozen instruments: {sorted(set(bars) ^ instrument_codes)}"
        )
    indices = rotation.index_bars(bars)
    try:
        plan = rotation.rebalance_plan(bars, indices, calendar, history=history)
    except ValueError as exc:
        raise ValidationEngineError(str(exc)) from exc

    output_rows: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    original_trade = rotation.trade
    for mode_name, mode in C13_MODE_MAP.items():
        captured: list[dict[str, Any]] = []

        def wrapper(cash, shares, target, bars_arg, indices_arg, day, _captured=captured):
            before = dict(shares)
            target_copy = dict(target)
            result = original_trade(cash, shares, target, bars_arg, indices_arg, day)
            new_cash, fills, traded, missing = result
            _captured.append(
                {
                    "day": day,
                    "target_input": target_copy,
                    "shares_before": before,
                    "shares_after": dict(shares),
                    "fills": [dict(item) for item in fills],
                    "traded": traded,
                    "missing": list(missing),
                    "cash_after": new_cash,
                }
            )
            return result

        rotation.trade = wrapper
        try:
            portfolio = rotation.run_portfolio(bars, indices, calendar, rebalance_mode=mode, plan=plan)
        finally:
            rotation.trade = original_trade
        navs = portfolio["navs"]
        dates = portfolio["dates"]
        nav_by_day = {day.isoformat(): nav for day, nav in zip(dates, navs, strict=True)}
        rebalances = portfolio["rebalances"]
        turnover_rows = portfolio["turnover"]
        if not (len(rebalances) == len(turnover_rows) == len(captured)):
            raise ValidationEngineError(
                f"C13 captured length mismatch for {mode_name}: "
                f"{len(rebalances)}, {len(turnover_rows)}, {len(captured)}"
            )
        for rebalance, turnover, capture in zip(rebalances, turnover_rows, captured, strict=True):
            execute = str(rebalance["execute"])
            row: dict[str, Any] = {
                "record_type": "rebalance",
                "portfolio": mode_name,
                "signal_date": str(rebalance["signal"]),
                "execute_date": execute,
                "target": list(rebalance["target"]),
                "eligible": list(rebalance["eligible"]),
                "missing": list(rebalance["missing"]),
                "fills": capture["fills"],
                "traded": turnover["traded"],
                "value_open": turnover["value_open"],
                "turnover": turnover["turnover"],
                "n_target": rebalance["n_target"],
                "n_eligible": rebalance["n_eligible"],
                "cash_after": capture["cash_after"],
                "shares_after": [[code, qty] for code, qty in sorted(capture["shares_after"].items())],
                "nav_close": nav_by_day.get(execute),
            }
            for key in C13_SUMMARY_KEYS:
                row[key] = None
            output_rows.append(row)
        metrics = portfolio["metrics"]
        summary: dict[str, Any] = {
            "record_type": "summary",
            "portfolio": mode_name,
            "return_status": portfolio["return_status"],
            "total_return": metrics.get("total_return"),
            "cagr": metrics.get("cagr"),
            "vol": metrics.get("vol"),
            "sharpe": metrics.get("sharpe"),
            "max_drawdown": metrics.get("max_drawdown"),
            "yearly": portfolio["yearly"],
            "rolling_3y": portfolio["rolling_3y"],
            "avg_exposure": portfolio["avg_exposure"],
            "avg_positions": portfolio["avg_positions"],
            "min_positions": portfolio["min_positions"],
            "max_positions": portfolio["max_positions"],
            "avg_turnover": portfolio["avg_turnover"],
            "initial_nav": navs[0],
            "final_nav": navs[-1],
            "nav_count": len(navs),
            "nav_min": min(navs),
            "nav_max": max(navs),
            "rebalances_count": len(rebalances),
            "missing_events": portfolio["missing_events"],
        }
        for key in C13_REBALANCE_KEYS:
            summary[key] = None
        output_rows.append(summary)
        counts[mode_name] = len(rebalances)
    return {
        "name": "existing_python_phase5",
        "implementation": "research/phase5-rotation-20261210/c13_evaluation.py:run_portfolio",
        "version": engine_version_hashes(),
        "rows": output_rows,
        "counts": {
            "rebalances_by_portfolio": counts,
            "calendar_days": len(calendar),
            "calendar_source": calendar_source,
        },
        "parameters": {
            "lookback": 250,
            "top_k": 8,
            "rebalance_sessions": 20,
            "portfolio_modes": list(C13_MODE_MAP),
            "calendar_source": calendar_source,
        },
    }
