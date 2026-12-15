"""Hypothesis property tests for validation reconciliation and diff classification."""

from __future__ import annotations

import datetime as dt
import sys
import uuid
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _research_validation_support import (  # noqa: E402
    build_validation_dataset,
    make_weekly_event,
    open_days,
)

from qp.research.validation import reconcile_results, run_c3_reconciliation  # noqa: E402

pytestmark = pytest.mark.assets
PROPERTY_SETTINGS = settings(
    max_examples=8,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)


@PROPERTY_SETTINGS
@given(
    entry_cents=st.integers(min_value=1, max_value=2_500_000),
    exit_cents=st.integers(min_value=1, max_value=2_500_000),
    bench_entry_cents=st.integers(min_value=1, max_value=2_500_000),
    bench_exit_cents=st.integers(min_value=1, max_value=2_500_000),
    entry_volume=st.sampled_from([0.0, 1000.0]),
    exit_volume=st.sampled_from([0.0, 1000.0]),
    bench_entry_volume=st.sampled_from([0.0, 1000.0]),
    bench_exit_volume=st.sampled_from([0.0, 1000.0]),
)
def test_c3_property_python_and_sql_agree_for_random_prices_and_volumes(
    tmp_path,
    entry_cents,
    exit_cents,
    bench_entry_cents,
    bench_exit_cents,
    entry_volume,
    exit_volume,
    bench_entry_volume,
    bench_exit_volume,
):
    days = open_days(dt.date(2020, 1, 2), dt.date(2020, 3, 31))
    entry_day, exit_day = days[1], days[20]

    def bar(price, volume):
        value = price / 100.0
        return {
            "open": value,
            "high": value + 0.01,
            "low": max(0.005, value - 0.01),
            "close": value,
            "volume": volume,
        }

    token = uuid.uuid4().hex
    fixture = build_validation_dataset(
        tmp_path,
        subdir=f"prop-{token}",
        codes=("510300", "510500"),
        events=[make_weekly_event("510500", days[0], allowed_first=False)],
        bar_overrides={
            ("510500", entry_day): bar(entry_cents, entry_volume),
            ("510500", exit_day): bar(exit_cents, exit_volume),
            ("510300", entry_day): bar(bench_entry_cents, bench_entry_volume),
            ("510300", exit_day): bar(bench_exit_cents, bench_exit_volume),
        },
        research_start=days[0],
        research_end=days[-1],
    )
    report = run_c3_reconciliation(fixture["dataset"])
    assert report["summary"]["integrity_errors"] == []
    assert report["summary"]["n_unexplained"] == 0
    assert report["summary"]["accepted"] is True
    assert report["summary"]["difference_count"] == 0, report["differences"][:3]
    for item in report["events"]:
        row = item["python"]
        if row["selected"] and row["entry_price"] is not None:
            assert row["shares"] % 100 == 0 and row["shares"] >= 100
            assert row["cash_after_buy"] >= 0.0
            assert row["buy_amount"] + row["buy_fee"] <= 1_000_000.0 + 1e-6
        if row["status"] == "matured":
            assert row["cash_final"] == pytest.approx(1_000_000.0 * (1.0 + row["net_return"]), abs=1e-6)
            assert row["gross_return"] is not None
        else:
            assert row["net_return"] is None and row["sell_fee"] is None


@PROPERTY_SETTINGS
@given(
    delta=st.floats(min_value=-1e-13, max_value=1e-13, allow_nan=False, allow_infinity=False),
    field=st.sampled_from(["value_open", "turnover", "nav_close", "final_nav", "yearly", "vol", "sharpe"]),
)
def test_c13_precision_explanation_is_scoped_and_never_hides_semantic_diffs(delta, field):
    if field == "yearly":
        left_value = {"2020": 0.1}
        right_value = {"2020": 0.1 + delta}
    else:
        left_value = 1000.0
        right_value = 1000.0 + delta
    left = [
        {
            "record_type": "summary",
            "portfolio": "c13",
            "execute_date": None,
            field: left_value,
            "total_return": 0.1,
        }
    ]
    right = [
        {
            "record_type": "summary",
            "portfolio": "c13",
            "execute_date": None,
            field: right_value,
            "total_return": 0.1,
        }
    ]
    report = reconcile_results(
        "c13_same_pool",
        left_rows=left,
        right_rows=right,
        key_fields=("record_type", "portfolio", "execute_date"),
        compare_fields=(field, "total_return"),
    )
    if left_value == right_value:
        assert report["summary"]["difference_count"] == 0
        assert report["summary"]["accepted"] is True
        return
    assert report["summary"]["n_unexplained"] == 0, report["summary"]
    assert report["summary"]["accepted"] is True
    assert report["differences"]
    assert all(
        diff["explained"] and diff["explanation_id"] == "c13_floating_accumulation" for diff in report["differences"]
    )

    # A semantic/value mismatch or an unregistered field must never be explained.
    wrong_left = [
        {
            "record_type": "summary",
            "portfolio": "c13",
            "execute_date": None,
            field: left_value,
            "total_return": 0.2 if field != "total_return" else 0.1,
        }
    ]
    if field != "total_return":
        wrong_right = [
            {
                "record_type": "summary",
                "portfolio": "c13",
                "execute_date": None,
                field: right_value,
                "total_return": 0.3,
            }
        ]
        wrong_report = reconcile_results(
            "c13_same_pool",
            left_rows=wrong_left,
            right_rows=wrong_right,
            key_fields=("record_type", "portfolio", "execute_date"),
            compare_fields=(field, "total_return"),
        )
        assert wrong_report["summary"]["n_unexplained"] > 0
        assert wrong_report["summary"]["accepted"] is False


@PROPERTY_SETTINGS
@given(
    left_status=st.sampled_from(["matured", "pending", "missing_price", "unfillable"]),
    right_status=st.sampled_from(["matured", "pending", "missing_price", "unfillable"]),
    left_value=st.integers(min_value=-100, max_value=100),
    right_value=st.integers(min_value=-100, max_value=100),
)
def test_reconcile_is_exact_about_status_and_large_numeric_differences(
    left_status, right_status, left_value, right_value
):
    left = [{"event_id": "e1", "cost_model": "primary", "status": left_status, "net_return": left_value / 1000.0}]
    right = [{"event_id": "e1", "cost_model": "primary", "status": right_status, "net_return": right_value / 1000.0}]
    report = reconcile_results(
        "c3_t20",
        left_rows=left,
        right_rows=right,
        key_fields=("event_id", "cost_model"),
        compare_fields=("status", "net_return"),
    )
    expected_clean = left_status == right_status and abs(left_value - right_value) <= 0
    if expected_clean:
        assert report["summary"]["accepted"] is True
        assert report["summary"]["difference_count"] == 0
    else:
        assert report["summary"]["accepted"] is False
        assert report["summary"]["n_unexplained"] > 0
        if left_status != right_status:
            assert "status" in report["summary"]["field_diff_counts"]
        if left_value != right_value:
            assert "net_return" in report["summary"]["field_diff_counts"]
