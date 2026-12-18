"""Adapter exposing the frozen phase-4 C1-C4 Python engine as validation rows."""

from __future__ import annotations

import datetime as dt
from typing import Any

from qp.research.freeze import FrozenDataset
from qp.signals.return_convention import compute_benchmark_return, compute_ledger

from .common import (
    ValidationEngineError,
    ValidationInputError,
    as_dataset,
    engine_version_hashes,
    research_modules,
)
from .parameters import LOT, NOTIONAL
from .python_engine import frozen_sqlite_connection, manifest_window

PHASE4_COMPARE_FIELDS: tuple[str, ...] = (
    "candidate",
    "cost_model",
    "code",
    "data_date",
    "decision_date",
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


def _as_date(value: Any) -> dt.date:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value)[:10])


def _iso(value: Any) -> str | None:
    return _as_date(value).isoformat() if value is not None else None


def _event_rows(handle: FrozenDataset, event_set: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    seen: set[tuple[str, dt.date]] = set()
    for raw in handle.read_table("events").to_pylist():
        if raw.get("event_set") != event_set:
            continue
        code = str(raw["code"])
        data_date = _as_date(raw["data_date"])
        key = (code, data_date)
        if key in seen:
            raise ValidationInputError(f"duplicate {event_set} event key: {code}@{data_date}")
        seen.add(key)
        allowed_dates = sorted(_as_date(day) for day in (raw.get("allowed_dates") or []))
        rows.append(
            {
                "code": code,
                "name": str(raw.get("name") or ""),
                "sector": str(raw.get("sector") or ""),
                "data_date": data_date.isoformat(),
                "first_decision_date": _as_date(raw["first_decision_date"]).isoformat(),
                "last_decision_date": _as_date(raw["last_decision_date"]).isoformat()
                if raw.get("last_decision_date") is not None
                else "",
                "days_triggered": "" if raw.get("days_triggered") is None else str(raw["days_triggered"]),
                "allowed_any": "True" if bool(raw.get("allowed_any")) else "False",
                "allowed_first": "True" if bool(raw.get("allowed_first")) else "False",
                "allowed_dates": "|".join(day.isoformat() for day in allowed_dates),
                "first_level": str(raw.get("first_level") or ""),
                "levels": str(raw.get("levels") or ""),
                "gates": str(raw.get("gates") or ""),
                "gate": str(raw.get("gate") or ""),
                "dif": "" if raw.get("dif") is None else str(raw["dif"]),
                "dea": "" if raw.get("dea") is None else str(raw["dea"]),
                "weekly_close": "" if raw.get("weekly_close") is None else str(raw["weekly_close"]),
                "close": "" if raw.get("close") is None else str(raw["close"]),
                "oil_ambiguous": ""
                if raw.get("oil_ambiguous") is None
                else ("True" if raw["oil_ambiguous"] else "False"),
            }
        )
    rows.sort(key=lambda row: (row["code"], row["data_date"]))
    return rows


def _params(cost: Any, qa: Any) -> dict[str, Any]:
    return {
        "notional": float(qa.NOTIONAL),
        "lot_size": int(qa.LOT),
        "commission_rate": float(cost.commission_rate),
        "min_commission": float(cost.min_commission),
        "slippage_rate": float(cost.slippage),
        "stamp_duty_rate": float(getattr(cost, "stamp_duty", 0.0)),
    }


def _row(candidate: str, result: Any, cost: Any, qa: Any, weekly: Any, bars: dict[str, Any]) -> dict[str, Any]:
    params = _params(cost, qa)
    entry_price = result.entry_price
    exit_price = result.exit_price
    entry_ledger = None
    exit_ledger = None
    if entry_price is not None:
        entry_ledger = compute_ledger(
            float(entry_price),
            float(exit_price if exit_price is not None else entry_price),
            **params,
        )
        if entry_ledger is None:
            raise ValidationEngineError(
                f"phase4 {candidate}/{cost.name} entry ledger missing: {result.event.key} status={result.status}"
            )
    if result.status == "matured":
        if entry_price is None or exit_price is None:
            raise ValidationEngineError(f"phase4 {candidate}/{cost.name} matured row lacks prices: {result.event.key}")
        exit_ledger = compute_ledger(float(entry_price), float(exit_price), **params)
        if exit_ledger is None:
            raise ValidationEngineError(
                f"phase4 {candidate}/{cost.name} canonical ledger rejects matured row: {result.event.key}"
            )
        if result.net is None or abs(exit_ledger.net_return - result.net) > 1e-9 * max(1.0, abs(result.net)):
            raise ValidationEngineError(
                f"phase4 {candidate}/{cost.name} net return differs from canonical ledger: {result.event.key}"
            )
        if result.gross is None or abs(exit_ledger.gross_return - result.gross) > 1e-9 * max(1.0, abs(result.gross)):
            raise ValidationEngineError(
                f"phase4 {candidate}/{cost.name} gross return differs from canonical ledger: {result.event.key}"
            )
        benchmark_bars = bars.get(qa.BENCHMARK_CODE, {})
        benchmark_entry = benchmark_bars.get(result.entry_date)
        benchmark_exit = benchmark_bars.get(result.exit_date)
        expected_benchmark = None
        if (
            benchmark_entry is not None
            and benchmark_exit is not None
            and weekly.tradable(benchmark_entry, "open")
            and weekly.tradable(benchmark_exit, "close")
        ):
            expected = compute_benchmark_return(float(benchmark_entry.open), float(benchmark_exit.close), **params)
            expected_benchmark = expected.net_return
        if expected_benchmark != result.benchmark_net and not (
            expected_benchmark is not None
            and result.benchmark_net is not None
            and abs(expected_benchmark - result.benchmark_net) <= 1e-9 * max(1.0, abs(result.benchmark_net))
        ):
            raise ValidationEngineError(
                f"phase4 {candidate}/{cost.name} benchmark differs from canonical ledger: {result.event.key}"
            )
        expected_excess = (
            None if result.net is None or result.benchmark_net is None else result.net - result.benchmark_net
        )
        if expected_excess != result.excess and not (
            expected_excess is not None
            and result.excess is not None
            and abs(expected_excess - result.excess) <= 1e-9 * max(1.0, abs(result.excess))
        ):
            raise ValidationEngineError(
                f"phase4 {candidate}/{cost.name} excess differs from net minus benchmark net: {result.event.key}"
            )
    return {
        "candidate": candidate,
        "cost_model": cost.name,
        "code": result.event.code,
        "data_date": result.event.data_date.isoformat(),
        "decision_date": result.event.first_allowed_date.isoformat(),
        "status": result.status,
        "entry_date": _iso(result.entry_date),
        "exit_date": _iso(result.exit_date),
        "entry_price": entry_price,
        "exit_price": exit_price,
        "gross_return": result.gross,
        "net_return": result.net,
        "benchmark_net_return": result.benchmark_net,
        "excess_return": result.excess,
        "mdd": result.mdd,
        "benchmark_mdd": result.benchmark_mdd,
        "buy_price": entry_ledger.entry_fill if entry_ledger is not None else None,
        "shares": entry_ledger.shares if entry_ledger is not None else None,
        "buy_amount": entry_ledger.buy_amount if entry_ledger is not None else None,
        "buy_fee": entry_ledger.buy_fee if entry_ledger is not None else None,
        "cash_after_buy": entry_ledger.cash_after_buy if entry_ledger is not None else None,
        "sell_price": exit_ledger.exit_fill if exit_ledger is not None else None,
        "sell_amount": exit_ledger.sell_amount if exit_ledger is not None else None,
        "sell_fee": exit_ledger.sell_fee if exit_ledger is not None else None,
        "cash_final": exit_ledger.final_equity if exit_ledger is not None else None,
    }


def run_phase4_python(dataset: FrozenDataset | Any) -> dict[str, Any]:
    handle = as_dataset(dataset)
    modules = research_modules()
    script = modules["run_phase4_comparison"]
    weekly = modules["net_income_compare"]
    qa = weekly.qa
    if abs(float(qa.NOTIONAL) - NOTIONAL) > 1e-9 or int(qa.LOT) != LOT:
        raise ValidationEngineError("existing phase-4 engine notional/lot differ from shared parameters")
    weekly_rows = _event_rows(handle, "weekly_macd")
    daily_rows = _event_rows(handle, "daily_macd")
    candidates = script.build_candidates(weekly_rows, daily_rows)
    if set(candidates) != set(script.FAMILY):
        raise ValidationInputError(f"phase-4 candidates differ from family: {sorted(candidates)}")
    window_start, window_end = manifest_window(handle)
    connection = frozen_sqlite_connection(handle)
    original_end = qa.END
    original_bar_end = qa.BAR_END
    try:
        qa.END = window_end
        if window_end.isoformat() > str(qa.BAR_END):
            qa.BAR_END = window_end.isoformat()
        calendar = [day for day in qa.load_calendar(connection) if window_start <= day <= window_end]
        bars = weekly.load_bars(connection)
    finally:
        qa.END = original_end
        qa.BAR_END = original_bar_end
        connection.close()
    if not calendar:
        raise ValidationEngineError("phase-4 calendar is empty")
    rows: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for name in script.FAMILY:
        events = candidates[name]
        counts[name] = len(events)
        for cost in (qa.PRIMARY_COST, qa.DOUBLE_COST):
            results = weekly.compute_horizon(events, calendar, bars, cost)
            for result in results:
                rows.append(_row(name, result, cost, qa, weekly, bars))
    rows.sort(key=lambda row: (row["candidate"], row["cost_model"], row["code"], row["data_date"]))
    return {
        "name": "existing_python_phase4",
        "implementation": "research/phase4-profit-candidates-20261210:build_candidates+compute_horizon",
        "version": engine_version_hashes(),
        "rows": rows,
        "counts": {"candidate_events": counts},
        "parameters": {
            "horizon": script.HORIZON,
            "notional": float(qa.NOTIONAL),
            "cost_models": ["primary", "double"],
            "family": list(script.FAMILY),
        },
    }
