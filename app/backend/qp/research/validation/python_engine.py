"""Adapter that feeds frozen Parquet data to the existing Python research engines.

The existing phase-4/phase-5 scripts are not modified.  This module only
reconstructs their original input shapes (in-memory SQLite and weekly event
CSV-shaped dictionaries) from the frozen dataset and unpacks their results.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from qp.research.freeze import FrozenDataset, Issue

from .common import (
    ValidationEngineError,
    ValidationInputError,
    as_dataset,
    engine_version_hashes,
    research_modules,
)
from .parameters import C3_PARAMETERS, COST_MODELS, LOT, NOTIONAL


def check_unique_event_rows(rows: Sequence[Mapping[str, Any]], event_set: str) -> None:
    keys = [(row.get("code"), row.get("data_date")) for row in rows]
    counts = Counter(keys)
    duplicates = [key for key, count in counts.items() if count > 1]
    if duplicates:
        issues = [
            Issue(
                "duplicate_event",
                "error",
                "events",
                f"duplicate event key in {event_set}: {key[0]}@{key[1]}",
                {"event_set": event_set, "code": key[0], "data_date": str(key[1]), "count": counts[key]},
            )
            for key in duplicates[:20]
        ]
        raise ValidationInputError(
            f"duplicate event keys found in {event_set}: {len(duplicates)}",
            issues=issues,
        )


def frozen_sqlite_connection(dataset: FrozenDataset) -> sqlite3.Connection:
    """Materialize frozen calendar/bar/adjust tables into an in-memory SQLite db."""

    connection = sqlite3.connect(":memory:")
    try:
        connection.execute("CREATE TABLE calendar(date TEXT, is_open INTEGER, source TEXT)")
        connection.execute(
            "CREATE TABLE bar(code TEXT, date TEXT, open REAL, high REAL, low REAL, "
            "close REAL, volume REAL, amount REAL, source TEXT)"
        )
        connection.execute(
            "CREATE TABLE adjust_factor(code TEXT, date TEXT, split_factor REAL, adj_close REAL, "
            "adj_open REAL, adj_high REAL, adj_low REAL, total_return_factor REAL, method TEXT)"
        )
        calendar = dataset.read_table("calendar").to_pydict()
        connection.executemany(
            "INSERT INTO calendar VALUES (?,?,?)",
            [
                (day.isoformat(), 1 if is_open else 0, source)
                for day, is_open, source in zip(calendar["date"], calendar["is_open"], calendar["source"], strict=True)
            ],
        )
        bars = dataset.read_table("bars_raw").to_pydict()
        connection.executemany(
            "INSERT INTO bar VALUES (?,?,?,?,?,?,?,?,?)",
            [
                (
                    code,
                    day.isoformat(),
                    open_,
                    high,
                    low,
                    close,
                    volume,
                    amount,
                    source,
                )
                for code, day, open_, high, low, close, volume, amount, source in zip(
                    bars["code"],
                    bars["date"],
                    bars["open"],
                    bars["high"],
                    bars["low"],
                    bars["close"],
                    bars["volume"],
                    bars["amount"],
                    bars["source"],
                    strict=True,
                )
            ],
        )
        adjust = dataset.read_table("adjust_factors").to_pydict()
        connection.executemany(
            "INSERT INTO adjust_factor VALUES (?,?,?,?,?,?,?,?,?)",
            [
                (
                    code,
                    day.isoformat(),
                    split_factor,
                    adj_close,
                    adj_open,
                    adj_high,
                    adj_low,
                    total_return_factor,
                    method,
                )
                for code, day, split_factor, adj_close, adj_open, adj_high, adj_low, total_return_factor, method in zip(
                    adjust["code"],
                    adjust["date"],
                    adjust["split_factor"],
                    adjust["adj_close"],
                    adjust["adj_open"],
                    adjust["adj_high"],
                    adjust["adj_low"],
                    adjust["total_return_factor"],
                    adjust["method"],
                    strict=True,
                )
            ],
        )
        connection.commit()
    except Exception:
        connection.close()
        raise
    return connection


def weekly_event_rows(dataset: FrozenDataset) -> list[dict[str, Any]]:
    events = dataset.read_table("events").to_pylist()
    weekly = [row for row in events if row["event_set"] == "weekly_macd"]
    check_unique_event_rows(weekly, "weekly_macd")
    return sorted(weekly, key=lambda row: (row["code"], row["data_date"], row["event_id"]))


def _weekly_csv_row(row: Mapping[str, Any]) -> dict[str, str]:
    dates = row.get("allowed_dates") or []
    return {
        "code": str(row["code"]),
        "name": str(row.get("name") or ""),
        "sector": str(row.get("sector") or ""),
        "data_date": row["data_date"].isoformat(),
        "first_decision_date": row["first_decision_date"].isoformat(),
        "last_decision_date": row["last_decision_date"].isoformat() if row.get("last_decision_date") else "",
        "days_triggered": "" if row.get("days_triggered") is None else str(row["days_triggered"]),
        "allowed_any": "True" if row["allowed_any"] else "False",
        "allowed_first": "True" if row["allowed_first"] else "False",
        "allowed_dates": "|".join(day.isoformat() for day in dates),
        "first_level": row.get("first_level") or "",
        "levels": row.get("levels") or "",
        "gates": row.get("gates") or "",
        "dif": "" if row.get("dif") is None else str(row["dif"]),
        "dea": "" if row.get("dea") is None else str(row["dea"]),
        "weekly_close": "" if row.get("weekly_close") is None else str(row["weekly_close"]),
        "oil_ambiguous": "" if row.get("oil_ambiguous") is None else ("True" if row["oil_ambiguous"] else "False"),
    }


def _python_cost_model(modules: Mapping[str, Any], name: str, spec: Mapping[str, Any]):
    qa = modules["quality_analysis"]
    return qa.CostModel(
        name,
        float(spec["commission_rate"]),
        float(spec["min_commission"]),
        float(spec["slippage"]),
        float(spec.get("stamp_duty", 0.0)),
    )


def _ledger_after_entry(
    weekly: Any,
    qa: Any,
    result: Any,
    cost: Any,
) -> dict[str, Any]:
    ledger: dict[str, Any] = {
        "entry_price": result.entry_price,
        "buy_price": None,
        "shares": None,
        "buy_amount": None,
        "buy_fee": None,
        "cash_after_buy": None,
        "exit_price": result.exit_price,
        "sell_price": None,
        "sell_amount": None,
        "sell_fee": None,
        "cash_final": None,
        "gross_return": result.gross,
        "net_return": result.net,
        "benchmark_net_return": result.benchmark_net,
        "excess_return": result.excess,
    }
    if result.entry_price is not None:
        position = weekly._buy(result.entry_price, cost)
        if position is not None:
            shares, cash_after_buy = position
            buy_price = result.entry_price * (1.0 + cost.slippage)
            buy_amount = shares * buy_price
            buy_fee = max(cost.min_commission, buy_amount * cost.commission_rate)
            ledger.update(
                buy_price=buy_price,
                shares=shares,
                buy_amount=buy_amount,
                buy_fee=buy_fee,
                cash_after_buy=cash_after_buy,
            )
            if result.status == "matured" and result.exit_price is not None:
                sell_price = result.exit_price * (1.0 - cost.slippage)
                sell_amount = shares * sell_price
                sell_fee = max(cost.min_commission, sell_amount * cost.commission_rate)
                ledger.update(
                    sell_price=sell_price,
                    sell_amount=sell_amount,
                    sell_fee=sell_fee,
                    cash_final=cash_after_buy + sell_amount - sell_fee,
                )
                # Use the existing engine's net return and verify its ledger is consistent.
                if result.net is not None:
                    realised = ledger["cash_final"] / qa.NOTIONAL - 1.0
                    if abs(realised - result.net) > 1e-9:
                        raise ValidationEngineError(
                            f"python ledger disagrees with existing net return: {realised} vs {result.net}"
                        )
    return ledger


def manifest_window(handle: FrozenDataset) -> tuple[dt.date, dt.date]:
    window = handle.manifest.get("parameters", {}).get("research_window")
    if not isinstance(window, Mapping):
        raise ValidationInputError("frozen dataset lacks parameters.research_window")
    try:
        start = dt.date.fromisoformat(str(window["start"]))
        end = dt.date.fromisoformat(str(window["end"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValidationInputError(f"invalid frozen research_window: {window!r}") from exc
    if start > end:
        raise ValidationInputError("frozen research_window start is after end")
    return start, end


def run_c3_python(
    dataset: FrozenDataset | Any,
    *,
    cost_models: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    handle = as_dataset(dataset)
    modules = research_modules()
    weekly = modules["net_income_compare"]
    qa = weekly.qa
    if abs(float(qa.NOTIONAL) - NOTIONAL) > 1e-9 or int(qa.LOT) != LOT:
        raise ValidationEngineError("existing research engine notional/lot differ from shared parameters")
    source_rows = weekly_event_rows(handle)
    csv_rows = [_weekly_csv_row(row) for row in source_rows]
    candidates = weekly.build_candidates(csv_rows)
    c3_events = {(event.code, event.data_date.isoformat()): event for event in candidates["C3"]}
    window_start, window_end = manifest_window(handle)
    connection = frozen_sqlite_connection(handle)
    original_end = qa.END
    original_bar_end = qa.BAR_END
    try:
        # The frozen phase-3/4 scripts pin END to the original archive window; validate
        # the caller's verified dataset window without editing the frozen scripts.
        qa.END = window_end
        if window_end.isoformat() > str(qa.BAR_END):
            qa.BAR_END = window_end.isoformat()
        calendar = [day for day in qa.load_calendar(connection) if window_start <= day <= window_end]
        bars = weekly.load_bars(connection)
    finally:
        qa.END = original_end
        qa.BAR_END = original_bar_end
        connection.close()

    models = COST_MODELS if cost_models is None else cost_models
    cost_by_name = {name: _python_cost_model(modules, name, spec) for name, spec in models.items()}
    output_rows: list[dict[str, Any]] = []
    selected_count: Counter[str] = Counter()
    for source in source_rows:
        event_id = str(source["event_id"])
        key = (str(source["code"]), source["data_date"].isoformat())
        candidate_event = c3_events.get(key)
        for cost_name, cost in cost_by_name.items():
            if candidate_event is None:
                output_rows.append(
                    {
                        "event_id": event_id,
                        "code": str(source["code"]),
                        "data_date": source["data_date"].isoformat(),
                        "decision_date": source["first_decision_date"].isoformat(),
                        "cost_model": cost_name,
                        "selected": False,
                        "exclusion_reason": "allowed_first_true" if source["allowed_first"] else "not_c3_candidate",
                        "status": "excluded",
                        "entry_date": None,
                        "exit_date": None,
                        "entry_price": None,
                        "buy_price": None,
                        "shares": None,
                        "buy_amount": None,
                        "buy_fee": None,
                        "cash_after_buy": None,
                        "exit_price": None,
                        "sell_price": None,
                        "sell_amount": None,
                        "sell_fee": None,
                        "cash_final": None,
                        "gross_return": None,
                        "net_return": None,
                        "benchmark_net_return": None,
                        "excess_return": None,
                        "mdd": None,
                        "benchmark_mdd": None,
                    }
                )
                continue
            selected_count[cost_name] += 1
            result = weekly.horizon_result(candidate_event, calendar, bars, cost)
            ledger = _ledger_after_entry(weekly, qa, result, cost)
            output_rows.append(
                {
                    "event_id": event_id,
                    "code": candidate_event.code,
                    "data_date": candidate_event.data_date.isoformat(),
                    "decision_date": candidate_event.first_allowed_date.isoformat(),
                    "cost_model": cost_name,
                    "selected": True,
                    "exclusion_reason": None,
                    "status": result.status,
                    "entry_date": result.entry_date.isoformat() if result.entry_date else None,
                    "exit_date": result.exit_date.isoformat() if result.exit_date else None,
                    **ledger,
                    "mdd": result.mdd,
                    "benchmark_mdd": result.benchmark_mdd,
                }
            )
    return {
        "name": "existing_python_phase4",
        "implementation": "research/phase4-profit-candidates-20261210/net_income_compare.py:horizon_result",
        "version": engine_version_hashes(),
        "rows": output_rows,
        "counts": {
            "events": len(source_rows),
            "selected_by_cost_model": dict(selected_count),
        },
        "parameters": {
            "event_set": "weekly_macd",
            "horizon": C3_PARAMETERS["horizon"],
            "cost_models": sorted(cost_by_name),
        },
    }
