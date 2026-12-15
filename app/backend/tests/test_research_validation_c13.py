"""C13 Python-vs-DuckDB reconciliation regression and counterexample tests."""

from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _research_validation_support import (  # noqa: E402
    C13_CODES,
    build_c13_dataset,
    open_days,
)

from qp.research.validation import run_c13_reconciliation  # noqa: E402

pytestmark = pytest.mark.assets


def _events(report):
    return {
        (item["key"]["record_type"], item["key"]["portfolio"], item["key"].get("execute_date")): item
        for item in report["events"]
    }


def _assert_reconciled(report):
    assert report["summary"]["integrity_errors"] == []
    assert report["summary"]["n_unexplained"] == 0, report["summary"]
    assert report["summary"]["accepted"] is True
    for diff in report["differences"]:
        assert diff["explained"] is True
        assert diff["explanation_id"] == "c13_floating_accumulation"
        assert diff["diff_type"] == "numeric_precision", diff
    for item in report["events"]:
        assert item["match"] is (not item["diffs"])
        assert all(diff["explained"] for diff in item["diffs"])


def test_c13_reconciliation_matches_on_synthetic(tmp_path):
    fixture = build_c13_dataset(tmp_path, subdir="c13-base")
    days = fixture["days"]
    report = run_c13_reconciliation(fixture["dataset"])
    _assert_reconciled(report)
    assert report["case"] == "c13_same_pool"
    assert report["engines"]["python"]["name"] == "existing_python_phase5"
    assert report["engines"]["sql"]["name"] == "duckdb_sql_c13"
    events = _events(report)
    expected_dates = [days[index].isoformat() for index in range(0, len(days), 20)]
    for mode in ("c13", "ew_same_pool_20d", "ew_broad_20d"):
        rebalance_dates = sorted(key[2] for key in events if key[0] == "rebalance" and key[1] == mode)
        assert rebalance_dates == expected_dates
    benchmark_dates = sorted(key[2] for key in events if key[0] == "rebalance" and key[1] == "benchmark_510300")
    assert benchmark_dates == [days[0].isoformat()]
    for mode in ("c13", "ew_same_pool_20d", "ew_broad_20d", "benchmark_510300"):
        summary = events[("summary", mode, None)]
        for engine in ("python", "sql"):
            row = summary[engine]
            assert row["return_status"] == "available"
            assert row["total_return"] is not None
            assert row["final_nav"] is not None
            assert row["yearly"]
            assert row["rebalances_count"] == (1 if mode == "benchmark_510300" else len(expected_dates))
            if mode == "c13":
                assert row["rolling_3y"]["n"] >= 0
    exec0 = days[0].isoformat()
    top = events[("rebalance", "c13", exec0)]
    for engine in ("python", "sql"):
        row = top[engine]
        assert row["n_target"] == 8 and len(row["target"]) == 8
        assert row["n_eligible"] == 9 and len(row["eligible"]) == 9
        assert row["fills"]
        assert row["cash_after"] is not None and row["nav_close"] is not None
        assert row["shares_after"]
    broad = events[("rebalance", "ew_broad_20d", exec0)]
    for engine in ("python", "sql"):
        assert len(broad[engine]["target"]) == 9


def test_c13_zero_volume_target_is_skipped_without_cancelling_others(tmp_path):
    fixture_days = open_days(dt.date(2020, 1, 2), dt.date(2020, 3, 31))
    blocked_code = C13_CODES[1]
    fixture = build_c13_dataset(
        tmp_path,
        subdir="c13-zero-volume",
        bar_overrides={(blocked_code, fixture_days[0]): {"volume": 0.0}},
    )
    report = run_c13_reconciliation(fixture["dataset"])
    _assert_reconciled(report)
    events = _events(report)
    first = events[("rebalance", "c13", fixture_days[0].isoformat())]
    for engine in ("python", "sql"):
        row = first[engine]
        assert blocked_code in row["target"]
        assert row["missing"] == [blocked_code]
        assert all(fill["code"] != blocked_code for fill in row["fills"])
        assert row["fills"]


def test_c13_benchmark_entry_unfilled_is_reported_not_scored(tmp_path):
    days = open_days(dt.date(2020, 1, 2), dt.date(2020, 3, 31))
    fixture = build_c13_dataset(
        tmp_path,
        subdir="c13-benchmark-unfilled",
        bar_overrides={("510300", days[0]): {"volume": 0.0}},
    )
    report = run_c13_reconciliation(fixture["dataset"])
    _assert_reconciled(report)
    events = _events(report)
    benchmark = events[("summary", "benchmark_510300", None)]
    for engine in ("python", "sql"):
        row = benchmark[engine]
        assert row["return_status"] == "benchmark_entry_unfilled"
        for field in ("total_return", "cagr", "vol", "sharpe", "max_drawdown"):
            assert row[field] is None
        assert row["yearly"] and all(value is None for value in row["yearly"].values())
        assert row["rolling_3y"]["n"] == 0
        assert row["min_positions"] == 0 and row["max_positions"] == 0
    top = events[("summary", "c13", None)]
    assert top["python"]["return_status"] == "available"
    assert top["python"]["total_return"] is not None


def test_c13_cross_year_rebalances_and_precision(tmp_path):
    start = dt.date(2024, 12, 16)
    end = dt.date(2025, 2, 28)
    days = open_days(start, end)
    overrides = {}
    for code_index, code in enumerate(C13_CODES):
        for index, day in enumerate(days):
            if index > len(days) - 1:
                continue
            base = 1.123456 + code_index * 0.211111 + index * 0.001111
            overrides[(code, day)] = {
                "open": round(base, 6),
                "high": round(base + 0.012345, 6),
                "low": round(base - 0.011111, 6),
                "close": round(base + 0.004321, 6),
                "amount": 6_000_000.0 + index * 13.37,
            }
    fixture = build_c13_dataset(
        tmp_path,
        subdir="c13-cross-year",
        start=start,
        end=end,
        bar_overrides=overrides,
    )
    report = run_c13_reconciliation(fixture["dataset"])
    _assert_reconciled(report)
    events = _events(report)
    execute_dates = sorted(key[2] for key in events if key[0] == "rebalance" and key[1] == "c13")
    assert execute_dates
    assert any(date.startswith("2024-") for date in execute_dates)
    assert any(date.startswith("2025-") for date in execute_dates)
    for mode in ("c13", "ew_same_pool_20d", "ew_broad_20d"):
        first = events[("rebalance", mode, execute_dates[0])]
        assert first["python"]["fills"]
        assert first["python"]["fills"] == first["sql"]["fills"]


def test_c13_future_append_does_not_change_earlier_rebalances(tmp_path):
    base_end = dt.date(2020, 2, 28)
    full_end = dt.date(2020, 3, 31)
    base = build_c13_dataset(tmp_path, subdir="c13-base-window", end=base_end)
    base_report = run_c13_reconciliation(base["dataset"])
    _assert_reconciled(base_report)
    base_events = _events(base_report)
    full_days = open_days(dt.date(2020, 1, 2), full_end)
    late_overrides = {
        (code, day): {"open": 20.0 + index * 0.1, "close": 20.5 + index * 0.1}
        for code in C13_CODES
        for index, day in enumerate(full_days)
        if day > base_end
    }
    extended = build_c13_dataset(
        tmp_path,
        subdir="c13-extended-window",
        end=full_end,
        bar_overrides=late_overrides,
    )
    extended_report = run_c13_reconciliation(extended["dataset"])
    _assert_reconciled(extended_report)
    extended_events = _events(extended_report)
    common_rebalance_keys = [key for key in base_events if key[0] == "rebalance" and key[1] != "benchmark_510300"]
    assert common_rebalance_keys
    for key in common_rebalance_keys:
        for engine in ("python", "sql"):
            base_row = base_events[key][engine]
            extended_row = extended_events[key][engine]
            for field in (
                "target",
                "eligible",
                "missing",
                "fills",
                "n_target",
                "n_eligible",
                "cash_after",
                "shares_after",
            ):
                assert base_row[field] == extended_row[field]
            assert base_row["traded"] == pytest.approx(extended_row["traded"], rel=0, abs=1e-9)
            assert base_row["value_open"] == pytest.approx(extended_row["value_open"], rel=0, abs=1e-6)
            assert base_row["nav_close"] == pytest.approx(extended_row["nav_close"], rel=0, abs=1e-6)
