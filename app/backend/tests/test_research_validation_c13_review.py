"""Independent-review counterexamples for C13 reconciliation."""

from __future__ import annotations

import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _research_validation_support import (  # noqa: E402
    C13_CODES,
    build_c13_dataset,
    open_days,
)

from qp.research.validation import (  # noqa: E402
    ValidationEngineError,
    ValidationInputError,
    reconcile_results,
    run_c13_reconciliation,
)
from qp.research.validation.python_c13 import run_c13_python  # noqa: E402
from qp.research.validation.sql_c13 import _required_row  # noqa: E402

pytestmark = pytest.mark.assets


def test_required_query_distinguishes_no_row_from_sql_null():
    with duckdb.connect() as connection:
        assert _required_row(connection, "SELECT NULL") == (None,)
        assert _required_row(connection, "SELECT 0") == (0,)
        with pytest.raises(ValidationEngineError, match="returned no row"):
            _required_row(connection, "SELECT 1 WHERE FALSE")


def test_c13_cash_constrained_buy_uses_slippage_in_affordability(tmp_path):
    days = open_days(__import__("datetime").date(2020, 1, 2), __import__("datetime").date(2020, 3, 31))
    base = build_c13_dataset(tmp_path, subdir="c13-cash-base")
    baseline = run_c13_python(base["dataset"])
    day0 = next(
        row
        for row in baseline["rows"]
        if row["record_type"] == "rebalance"
        and row["portfolio"] == "c13"
        and row["execute_date"] == days[0].isoformat()
    )
    cash = day0["cash_after"]
    signal_day = days[19]
    exec_day = days[20]
    target = "512170"
    held_top8 = [code for code in C13_CODES if code != target]
    # Choose effective open such that the slippage-aware and slippage-omitting formulas
    # straddle an integer lot boundary: correct Python affordable lots = 5, buggy SQL = 6.
    open_target = (cash - 5.0) / (100.0 * (1.0 + 0.0003) * 6.0 * 1.00025)
    base_close = base["bars"][(target, signal_day)]["close"]
    overrides = {}
    overrides[(target, signal_day)] = {"close": base_close * 5.0}
    for code in held_top8:
        overrides[(code, exec_day)] = {"volume": 0.0}
    # The frozen price basis applies the 0.9 adjustment factor for this code.
    overrides[(target, exec_day)] = {"open": open_target / 0.9}
    case = build_c13_dataset(tmp_path, subdir="c13-cash-case", bar_overrides=overrides)
    report = run_c13_reconciliation(case["dataset"])
    assert report["summary"]["integrity_errors"] == []
    assert report["summary"]["n_unexplained"] == 0, report["summary"]
    assert report["summary"]["accepted"] is True
    event = next(
        item
        for item in report["events"]
        if item["key"]
        == {
            "record_type": "rebalance",
            "portfolio": "c13",
            "execute_date": exec_day.isoformat(),
        }
    )
    py_fill = [fill for fill in event["python"]["fills"] if fill["code"] == target]
    sql_fill = [fill for fill in event["sql"]["fills"] if fill["code"] == target]
    assert py_fill and sql_fill
    assert py_fill[0]["qty"] == sql_fill[0]["qty"] == 500
    assert py_fill[0]["price"] == sql_fill[0]["price"]
    assert py_fill[0]["fee"] == sql_fill[0]["fee"]
    assert event["python"]["cash_after"] == event["sql"]["cash_after"]
    assert event["python"]["fills"] == event["sql"]["fills"]


def test_c13_parameter_overrides_are_rejected_explicitly(tmp_path):
    fixture = build_c13_dataset(tmp_path, subdir="c13-params")
    with pytest.raises(ValidationInputError) as excinfo:
        run_c13_reconciliation(fixture["dataset"], parameters={"top_k": 5})
    assert any(issue.code == "unsupported_parameter" for issue in excinfo.value.issues)
    with pytest.raises(ValidationInputError):
        run_c13_python(fixture["dataset"], parameters={"top_k": 5})


def test_explained_only_differences_have_no_minimal_failure_sample():
    left = [
        {
            "record_type": "summary",
            "portfolio": "c13",
            "execute_date": None,
            "value_open": 1000.0,
        }
    ]
    right = [
        {
            "record_type": "summary",
            "portfolio": "c13",
            "execute_date": None,
            "value_open": 1000.0 + 1e-12,
        }
    ]
    report = reconcile_results(
        "c13_same_pool",
        left_rows=left,
        right_rows=right,
        key_fields=("record_type", "portfolio", "execute_date"),
        compare_fields=("value_open",),
    )
    assert report["summary"]["difference_count"] == 1
    assert report["summary"]["accepted"] is True
    assert report["differences"][0]["explained"] is True
    assert report["minimal_failure_sample"] is None
