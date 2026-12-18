"""Adapter exposing the frozen phase-3 weekly MACD Python engine as validation rows.

The frozen phase-3 script's legacy ``simulate`` is replaced in-process with the
canonical ``equity_net_same_cost_v1`` ledger helper, matching the historical
recomputation protocol; the frozen script file is not modified.
"""

from __future__ import annotations

import datetime as dt
import math
from collections import defaultdict
from contextlib import contextmanager
from typing import Any

from qp.research.freeze import FrozenDataset
from qp.signals.return_convention import compute_ledger

from .common import (
    ValidationEngineError,
    ValidationInputError,
    as_dataset,
    engine_version_hashes,
    research_modules,
)
from .parameters import LOT, NOTIONAL
from .python_engine import frozen_sqlite_connection, manifest_window

PHASE3_HORIZONS: tuple[int, ...] = (5, 10, 20)
PHASE3_NOTIONAL = 1_000_000.0
PHASE3_LOT = 100

PHASE3_COMPARE_FIELDS: tuple[str, ...] = (
    "horizon",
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


def canonical_simulate(
    entry_price: float,
    exit_price: float,
    cost: Any,
    *,
    notional: float = PHASE3_NOTIONAL,
    lot_size: int = PHASE3_LOT,
) -> dict[str, Any] | None:
    if entry_price is None or exit_price is None or entry_price <= 0 or exit_price <= 0:
        return None
    ledger = compute_ledger(
        float(entry_price),
        float(exit_price),
        notional=notional,
        lot_size=lot_size,
        commission_rate=float(cost.commission_rate),
        min_commission=float(cost.min_commission),
        slippage_rate=float(cost.slippage),
        stamp_duty_rate=float(getattr(cost, "stamp_duty", 0.0)),
    )
    if ledger is None:
        return None
    return {
        "shares": ledger.shares,
        "buy_amount": ledger.buy_amount,
        "buy_fee": ledger.buy_fee,
        "sell_amount": ledger.sell_amount,
        "sell_fee": ledger.sell_fee,
        "net": ledger.net_return,
    }


@contextmanager
def _canonical_simulate(qa: Any):
    original = qa.simulate
    qa.simulate = canonical_simulate
    try:
        yield
    finally:
        qa.simulate = original


def _build_events(handle: FrozenDataset, qa: Any) -> list[Any]:
    events = []
    seen: set[tuple[str, dt.date]] = set()
    for row in handle.read_table("events").to_pylist():
        if row.get("event_set") != "weekly_macd":
            continue
        code = str(row["code"]).strip()
        data_date = _as_date(row["data_date"])
        key = (code, data_date)
        if key in seen:
            raise ValidationInputError(f"duplicate weekly_macd event: {code}@{data_date}")
        seen.add(key)
        if not bool(row.get("allowed_any")):
            continue
        allowed_dates = tuple(sorted({_as_date(day) for day in (row.get("allowed_dates") or [])}))
        if not allowed_dates:
            raise ValidationInputError(f"allowed_any weekly event lacks allowed_dates: {code}@{data_date}")
        events.append(
            qa.Event(
                code=code,
                name=str(row.get("name") or "").strip(),
                sector=str(row.get("sector") or "").strip(),
                data_date=data_date,
                first_decision_date=_as_date(row["first_decision_date"]),
                allowed_dates=allowed_dates,
                first_level=str(row.get("first_level") or "").strip(),
                allowed_first=bool(row.get("allowed_first")),
            )
        )
    events.sort(key=lambda item: (item.code, item.data_date.isoformat()))
    return events


def _params(cost: Any, qa: Any) -> dict[str, Any]:
    return {
        "notional": float(qa.NOTIONAL),
        "lot_size": int(qa.LOT),
        "commission_rate": float(cost.commission_rate),
        "min_commission": float(cost.min_commission),
        "slippage_rate": float(cost.slippage),
        "stamp_duty_rate": float(getattr(cost, "stamp_duty", 0.0)),
    }


def _row(result: Any, cost: Any, qa: Any) -> dict[str, Any]:
    params = _params(cost, qa)
    row: dict[str, Any] = {
        "horizon": int(result.horizon),
        "cost_model": cost.name,
        "code": result.event.code,
        "data_date": result.event.data_date.isoformat(),
        "decision_date": result.event.first_allowed_date.isoformat(),
        "status": result.status,
        "entry_date": _iso(result.entry_date),
        "exit_date": _iso(result.exit_date),
        "entry_price": result.entry_price,
        "exit_price": result.exit_price,
        "buy_price": None,
        "shares": None,
        "buy_amount": None,
        "buy_fee": None,
        "cash_after_buy": None,
        "sell_price": None,
        "sell_amount": None,
        "sell_fee": None,
        "cash_final": None,
        "gross_return": result.gross,
        "net_return": result.net,
        "benchmark_net_return": result.benchmark_net,
        "excess_return": result.excess,
        "mdd": result.mdd,
        "benchmark_mdd": result.benchmark_mdd,
    }
    if result.status in {"matured", "missing_benchmark"}:
        if result.entry_price is None or result.exit_price is None:
            raise ValidationEngineError(
                f"phase3 {cost.name} {result.status} row lacks prices: {result.event.key} h{result.horizon}"
            )
        ledger = compute_ledger(float(result.entry_price), float(result.exit_price), **params)
        if ledger is None:
            raise ValidationEngineError(
                f"phase3 {cost.name} canonical ledger rejects simulated row: {result.event.key} h{result.horizon}"
            )
        if result.net is None or abs(ledger.net_return - result.net) > 1e-9 * max(1.0, abs(result.net)):
            raise ValidationEngineError(
                f"phase3 {cost.name} net return differs from canonical ledger: {result.event.key} h{result.horizon}"
            )
        row.update(
            {
                "buy_price": ledger.entry_fill,
                "shares": ledger.shares,
                "buy_amount": ledger.buy_amount,
                "buy_fee": ledger.buy_fee,
                "cash_after_buy": ledger.cash_after_buy,
                "sell_price": ledger.exit_fill,
                "sell_amount": ledger.sell_amount,
                "sell_fee": ledger.sell_fee,
                "cash_final": ledger.final_equity,
            }
        )
        if result.benchmark_net is not None:
            pass
    return row


@contextmanager
def _patched_window(qa: Any, start: dt.date, end: dt.date):
    original_start = qa.START
    original_end = qa.END
    original_bar_end = qa.BAR_END
    try:
        qa.START = start
        qa.END = end
        if end.isoformat() > str(qa.BAR_END):
            qa.BAR_END = end.isoformat()
        yield
    finally:
        qa.START = original_start
        qa.END = original_end
        qa.BAR_END = original_bar_end


def load_phase3_bars(connection: Any, qa: Any, window_end: dt.date) -> dict[str, dict[dt.date, Any]]:
    """Load bars with the frozen price-basis rule (adj_* when a record exists else raw).

    The frozen script's loader coalesces NULL adjusted fields back to raw prices and
    hard-codes BAR_END; this adapter preserves NULL-by-basis and extends only the
    upper date bound to the verified dataset window. A bar with any non-usable OHLC
    field is treated as absent (missing_price) in both engines.
    """

    upper = max(str(qa.BAR_END), window_end.isoformat())
    codes = sorted({target.code for target in qa.TARGETS} | {qa.BENCHMARK_CODE})
    placeholders = ",".join("?" for _ in codes)
    query = f"""
        select b.code, b.date,
               case when a.code is null then b.open else a.adj_open end,
               case when a.code is null then b.high else a.adj_high end,
               case when a.code is null then b.low else a.adj_low end,
               case when a.code is null then b.close else a.adj_close end,
               b.volume
        from bar b
        left join adjust_factor a on a.code = b.code and a.date = b.date
        where b.code in ({placeholders}) and b.date between ? and ?
        order by b.code, b.date
    """
    rows = connection.execute(query, (*codes, str(qa.BAR_START), upper)).fetchall()
    bars: dict[str, dict[dt.date, Any]] = defaultdict(dict)
    for code, stamp, open_, high, low, close, volume in rows:
        values = (open_, high, low, close, volume)
        if any(value is None or not math.isfinite(float(value)) for value in values):
            continue
        if any(float(value) <= 0 for value in values[:4]) or float(volume) < 0:
            continue
        day = qa.parse_date(stamp)
        bars[str(code)][day] = qa.Bar(
            date=day,
            open=float(open_),
            high=float(high),
            low=float(low),
            close=float(close),
            volume=float(volume),
        )
    return dict(bars)


def run_phase3_python(dataset: FrozenDataset | Any) -> dict[str, Any]:
    handle = as_dataset(dataset)
    modules = research_modules()
    qa = modules["quality_analysis"]
    if abs(float(qa.NOTIONAL) - NOTIONAL) > 1e-9 or int(qa.LOT) != LOT:
        raise ValidationEngineError("existing phase-3 engine notional/lot differ from shared parameters")
    if abs(float(qa.NOTIONAL) - PHASE3_NOTIONAL) > 1e-9 or int(qa.LOT) != PHASE3_LOT:
        raise ValidationEngineError("phase-3 engine notional/lot differ from validation constants")
    events = _build_events(handle, qa)
    window_start, window_end = manifest_window(handle)
    connection = frozen_sqlite_connection(handle)
    try:
        with _patched_window(qa, window_start, window_end):
            calendar = [day for day in qa.load_calendar(connection) if window_start <= day <= window_end]
            bars = load_phase3_bars(connection, qa, window_end)
    finally:
        connection.close()
    if not calendar:
        raise ValidationEngineError("phase-3 calendar is empty")
    benchmark_bars = bars.get(qa.BENCHMARK_CODE, {})
    costs = (qa.PRIMARY_COST, qa.DOUBLE_COST)
    rows: list[dict[str, Any]] = []
    with _canonical_simulate(qa):
        results = qa.compute_results(events, calendar, bars, costs)
    for result in results:
        cost = qa.PRIMARY_COST if result.cost_name == "primary" else qa.DOUBLE_COST
        row = _row(result, cost, qa)
        if result.status == "matured" and result.benchmark_net is not None:
            benchmark_entry = benchmark_bars.get(result.entry_date)
            benchmark_exit = benchmark_bars.get(result.exit_date)
            if benchmark_entry is not None and benchmark_exit is not None:
                expected = canonical_simulate(float(benchmark_entry.open), float(benchmark_exit.close), cost)
                expected_net = expected["net"] if expected is not None else None
                if expected_net != result.benchmark_net and not (
                    expected_net is not None
                    and abs(expected_net - result.benchmark_net) <= 1e-9 * max(1.0, abs(result.benchmark_net))
                ):
                    raise ValidationEngineError(
                        f"phase3 {cost.name} benchmark differs from canonical ledger: "
                        f"{result.event.key} h{result.horizon}"
                    )
        rows.append(row)
    rows.sort(key=lambda row: (row["horizon"], row["cost_model"], row["code"], row["data_date"]))
    return {
        "name": "existing_python_phase3",
        "implementation": "research/phase3-quality-20261210/quality_analysis.py:compute_results+canonical simulate",
        "version": engine_version_hashes(),
        "rows": rows,
        "counts": {
            "events": len(events),
            "horizons": list(PHASE3_HORIZONS),
            "cost_models": ["primary", "double"],
        },
        "parameters": {
            "horizons": list(PHASE3_HORIZONS),
            "notional": float(qa.NOTIONAL),
            "lot": int(qa.LOT),
            "cost_models": ["primary", "double"],
        },
    }
