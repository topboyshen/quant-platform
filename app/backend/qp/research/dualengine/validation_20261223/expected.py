"""Derive the expected reconciliation key universe from frozen input and stage rules."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any

from qp.research.freeze import FrozenDataset

from .parameters import BENCHMARK_CODE, C13_PARAMETERS, COST_MODELS
from .python_engine import manifest_window

PHASE3_HORIZONS = (5, 10, 20)
PHASE4_FAMILY = ("C1", "C2", "C3", "C4")
MODEL_NAMES = ("primary", "double")
QP_CALENDAR_START = dt.date(2020, 1, 1)
QP_CALENDAR_FIRST_DAY = dt.date(2020, 1, 2)


def _as_date(value: Any) -> dt.date:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value)[:10])


def _events(handle: FrozenDataset, event_set: str) -> list[Mapping[str, Any]]:
    return [row for row in handle.read_table("events").to_pylist() if row.get("event_set") == event_set]


def expected_c3_keys(
    handle: FrozenDataset,
    *,
    cost_models: Mapping[str, Any] | Sequence[str] | None = None,
) -> list[tuple[Any, ...]]:
    models = COST_MODELS if cost_models is None else cost_models
    keys: list[tuple[Any, ...]] = []
    for row in _events(handle, "weekly_macd"):
        event_id = str(row["event_id"])
        for name in models:
            keys.append((event_id, str(name)))
    return keys


def _c13_calendar(handle: FrozenDataset, start: dt.date, end: dt.date) -> list[dt.date]:
    open_days = sorted(
        {_as_date(row["date"]) for row in handle.read_table("calendar").to_pylist() if bool(row.get("is_open"))}
    )
    qp_days = [day for day in open_days if QP_CALENDAR_FIRST_DAY <= day <= end]
    if start >= QP_CALENDAR_START:
        return [day for day in qp_days if day >= start]
    derived = sorted(
        {
            _as_date(row["date"])
            for row in handle.read_table("bars_raw").to_pylist()
            if str(row.get("code")) == BENCHMARK_CODE
            and float(row.get("volume") or 0.0) > 0
            and start <= _as_date(row["date"]) <= min(end, QP_CALENDAR_START - dt.timedelta(days=1))
        }
    )
    return [*derived, *[day for day in qp_days if day <= end]]


def expected_c13_keys(
    handle: FrozenDataset,
    *,
    parameters: Mapping[str, Any] | None = None,
) -> list[tuple[Any, ...]]:
    params = C13_PARAMETERS if parameters is None else parameters
    window_start, window_end = manifest_window(handle)
    calendar = _c13_calendar(handle, window_start, window_end)
    execute_dates: list[dt.date] = []
    if calendar:
        execute_dates.append(calendar[0])
        for index in range(19, len(calendar) - 1, 20):
            execute_dates.append(calendar[index + 1])
    modes = params.get("portfolio_modes") or C13_PARAMETERS["portfolio_modes"]
    keys: list[tuple[Any, ...]] = []
    for mode in modes:
        keys.append(("summary", str(mode), None))
        if str(mode) == "benchmark_510300":
            # The benchmark portfolio is buy-and-hold: one initial rebalance only.
            mode_dates = execute_dates[:1]
        else:
            mode_dates = execute_dates
        for day in mode_dates:
            keys.append(("rebalance", str(mode), day.isoformat()))
    return keys


def expected_phase3_keys(handle: FrozenDataset) -> list[tuple[Any, ...]]:
    keys: list[tuple[Any, ...]] = []
    for row in _events(handle, "weekly_macd"):
        if not bool(row.get("allowed_any")):
            continue
        code = str(row["code"]).strip()
        data_date = _as_date(row["data_date"]).isoformat()
        for cost_name in MODEL_NAMES:
            for horizon in PHASE3_HORIZONS:
                keys.append((int(horizon), cost_name, code, data_date))
    return keys


def expected_phase4_keys(handle: FrozenDataset) -> list[tuple[Any, ...]]:
    candidates: dict[str, list[tuple[str, str]]] = {name: [] for name in PHASE4_FAMILY}
    for row in _events(handle, "weekly_macd"):
        code = str(row["code"]).strip()
        data_date = _as_date(row["data_date"]).isoformat()
        if not bool(row.get("allowed_first")):
            candidates["C3"].append((code, data_date))
        if bool(row.get("allowed_any")):
            candidates["C1"].append((code, data_date))
            if str(row.get("first_level") or "").strip() == "critical":
                candidates["C2"].append((code, data_date))
    for row in _events(handle, "daily_macd"):
        if bool(row.get("allowed_any")):
            candidates["C4"].append((str(row["code"]).strip(), _as_date(row["data_date"]).isoformat()))
    keys: list[tuple[Any, ...]] = []
    for candidate in PHASE4_FAMILY:
        for code, data_date in candidates[candidate]:
            for cost_name in MODEL_NAMES:
                keys.append((candidate, cost_name, code, data_date))
    return keys
