"""C3 T+20 Python-vs-DuckDB reconciliation regression and counterexample tests."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _research_validation_support import (  # noqa: E402
    TARGET_CODES,
    build_validation_dataset,
    make_weekly_event,
    open_days,
)

from qp.research.validation import (  # noqa: E402
    ValidationInputError,
    reconcile_results,
    run_c3_reconciliation,
    write_report,
)

pytestmark = pytest.mark.assets


def _by_key(report):
    return {(item["key"]["event_id"], item["key"]["cost_model"]): item for item in report["events"]}


def _assert_reconciled(report):
    assert report["summary"]["integrity_errors"] == []
    assert report["summary"]["n_unexplained"] == 0, report["summary"]
    assert report["summary"]["accepted"] is True
    assert report["summary"]["difference_count"] == 0, report["differences"][:3]
    for item in report["events"]:
        assert item["match"] is True
        assert item["diffs"] == []


def test_c3_reconciliation_matches_on_base_synthetic(tmp_path):
    fixture = build_validation_dataset(tmp_path, subdir="base")
    dataset = fixture["dataset"]
    report = run_c3_reconciliation(dataset)
    _assert_reconciled(report)

    assert report["case"] == "c3_t20"
    assert report["dataset"]["dataset_id"] == dataset.manifest["dataset_id"]
    assert report["dataset"]["manifest_sha256"] == dataset.manifest_sha256
    assert report["engines"]["python"]["name"] == "existing_python_phase4"
    assert report["engines"]["sql"]["name"] == "duckdb_sql"
    assert report["parameters"]["horizon"] == 20
    assert set(report["parameters"]["cost_models"]) == {"primary", "double"}
    rows = _by_key(report)
    assert len(rows) == 3 * 2
    for cost_name in ("primary", "double"):
        allowed = rows[("weekly_macd:510300:" + fixture["days"][0].isoformat(), cost_name)]
        assert allowed["python"]["selected"] is False
        assert allowed["sql"]["selected"] is False
        assert allowed["python"]["exclusion_reason"] == "allowed_first_true"
        assert allowed["sql"]["exclusion_reason"] == "allowed_first_true"
        assert allowed["python"]["status"] == "excluded"
        assert allowed["sql"]["status"] == "excluded"
        for code, decision_index, entry_index, exit_index in (
            ("510500", 0, 1, 20),
            ("159915", 1, 2, 21),
        ):
            event_id = f"weekly_macd:{code}:{fixture['days'][decision_index].isoformat()}"
            item = rows[(event_id, cost_name)]
            assert item["match"] is True
            for engine in ("python", "sql"):
                row = item[engine]
                assert row["selected"] is True
                assert row["exclusion_reason"] is None
                assert row["status"] == "matured"
                assert row["entry_date"] == fixture["days"][entry_index].isoformat()
                assert row["exit_date"] == fixture["days"][exit_index].isoformat()
                assert row["shares"] is not None and row["shares"] % 100 == 0 and row["shares"] > 0
                assert row["buy_fee"] is not None and row["sell_fee"] is not None
                assert row["cash_after_buy"] >= 0
                assert row["net_return"] is not None
                assert row["gross_return"] is not None
                assert row["benchmark_net_return"] is not None
                assert row["excess_return"] == pytest.approx(row["net_return"] - row["benchmark_net_return"], abs=1e-15)
                assert row["mdd"] is not None and row["benchmark_mdd"] is not None
                assert row["cash_final"] == pytest.approx(1_000_000.0 * (1.0 + row["net_return"]), abs=1e-6)

    out = tmp_path / "report.json"
    write_report(report, out)
    assert json.loads(out.read_text(encoding="utf-8"))["summary"]["accepted"] is True
    with pytest.raises(FileExistsError):
        write_report(report, out)


def test_c3_halt_zero_volume_entry_and_exit(tmp_path):
    days = open_days(dt.date(2020, 1, 2), dt.date(2020, 3, 31))
    entry = days[1]
    exit_day = days[21]
    fixture = build_validation_dataset(
        tmp_path,
        subdir="halt",
        bar_overrides={
            ("510500", entry): {"volume": 0.0},
            ("159915", exit_day): {"volume": 0.0},
        },
    )
    report = run_c3_reconciliation(fixture["dataset"])
    _assert_reconciled(report)
    rows = _by_key(report)
    entry_halt = rows[(f"weekly_macd:510500:{days[0].isoformat()}", "primary")]
    for engine in ("python", "sql"):
        row = entry_halt[engine]
        assert row["status"] == "unfillable"
        assert row["entry_date"] == entry.isoformat()
        assert row["entry_price"] is None
        assert row["shares"] is None
        assert row["net_return"] is None
    exit_halt = rows[(f"weekly_macd:159915:{days[1].isoformat()}", "primary")]
    for engine in ("python", "sql"):
        row = exit_halt[engine]
        assert row["status"] == "unfillable"
        assert row["entry_date"] == days[2].isoformat()
        assert row["exit_date"] == exit_day.isoformat()
        assert row["entry_price"] is not None
        assert row["exit_price"] is None
        assert row["shares"] is not None
        assert row["sell_price"] is None and row["sell_fee"] is None and row["cash_final"] is None
        assert row["net_return"] is None


def test_c3_missing_bars_entry_exit_and_holding_mdd(tmp_path):
    days = open_days(dt.date(2020, 1, 2), dt.date(2020, 3, 31))
    fixture = build_validation_dataset(
        tmp_path,
        subdir="missing",
        bar_overrides={("159915", days[21]): {"volume": 0.0}},
        omit_bars={("510500", days[1])},
    )
    report = run_c3_reconciliation(fixture["dataset"])
    _assert_reconciled(report)
    rows = _by_key(report)
    missing_entry = rows[(f"weekly_macd:510500:{days[0].isoformat()}", "primary")]
    for engine in ("python", "sql"):
        row = missing_entry[engine]
        assert row["status"] == "missing_price"
        assert row["entry_date"] == days[1].isoformat()
        assert row["entry_price"] is None and row["shares"] is None

    # Missing a middle holding day invalidates MDD but keeps the verified net return.
    holding = days[10]
    fixture2 = build_validation_dataset(
        tmp_path,
        subdir="missing-holding",
        omit_bars={("510500", holding)},
    )
    report2 = run_c3_reconciliation(fixture2["dataset"])
    _assert_reconciled(report2)
    rows2 = _by_key(report2)
    item = rows2[(f"weekly_macd:510500:{days[0].isoformat()}", "primary")]
    for engine in ("python", "sql"):
        row = item[engine]
        assert row["status"] == "matured"
        assert row["net_return"] is not None
        assert row["mdd"] is None
    # Missing the exit bar is a distinct status with entry already filled.
    fixture3 = build_validation_dataset(
        tmp_path,
        subdir="missing-exit",
        omit_bars={("159915", days[21])},
    )
    report3 = run_c3_reconciliation(fixture3["dataset"])
    _assert_reconciled(report3)
    rows3 = _by_key(report3)
    exit_missing = rows3[(f"weekly_macd:159915:{days[1].isoformat()}", "primary")]
    for engine in ("python", "sql"):
        row = exit_missing[engine]
        assert row["status"] == "missing_price"
        assert row["entry_price"] is not None
        assert row["exit_price"] is None
        assert row["net_return"] is None


def test_c3_missing_reference_row_is_preserved(tmp_path):
    # Keep this named test explicit for missing行情 coverage without changing expectations.
    days = open_days(dt.date(2020, 1, 2), dt.date(2020, 3, 31))
    fixture = build_validation_dataset(
        tmp_path,
        subdir="missing-entry",
        omit_bars={("510500", days[1])},
    )
    report = run_c3_reconciliation(fixture["dataset"])
    _assert_reconciled(report)
    row = _by_key(report)[(f"weekly_macd:510500:{days[0].isoformat()}", "primary")]["sql"]
    assert row["status"] == "missing_price"


def test_c3_limit_up_and_limit_down_with_zero_volume_and_positive_volume(tmp_path):
    days = open_days(dt.date(2020, 1, 2), dt.date(2020, 3, 31))
    # Entry limit-up with volume=0 cannot fill; exit limit-down with volume=0 cannot sell.
    fixture = build_validation_dataset(
        tmp_path,
        subdir="limits",
        bar_overrides={
            ("510500", days[1]): {"open": 1.1, "high": 1.1, "low": 1.1, "close": 1.1, "volume": 0.0},
            ("159915", days[21]): {"open": 1.8, "high": 1.8, "low": 1.8, "close": 1.8, "volume": 0.0},
        },
    )
    report = run_c3_reconciliation(fixture["dataset"])
    _assert_reconciled(report)
    rows = _by_key(report)
    assert rows[(f"weekly_macd:510500:{days[0].isoformat()}", "primary")]["sql"]["status"] == "unfillable"
    assert rows[(f"weekly_macd:159915:{days[1].isoformat()}", "primary")]["sql"]["status"] == "unfillable"

    # A price-limit bar with positive volume is treated as tradable by the frozen protocol:
    # volume is the only fill-evidence field available in the snapshot.
    fixture2 = build_validation_dataset(
        tmp_path,
        subdir="limits-positive-volume",
        bar_overrides={
            ("510500", days[1]): {"open": 1.1, "high": 1.1, "low": 1.1, "close": 1.1, "volume": 50000.0},
        },
    )
    report2 = run_c3_reconciliation(fixture2["dataset"])
    _assert_reconciled(report2)
    row2 = _by_key(report2)[(f"weekly_macd:510500:{days[0].isoformat()}", "primary")]["sql"]
    assert row2["status"] == "matured"


def test_c3_minimum_commission_and_insufficient_cash(tmp_path):
    days = open_days(dt.date(2020, 1, 2), dt.date(2020, 3, 31))
    price = (1_000_000.0 - 5.0) / 100.0  # one 100-share lot costs 999,995, commission minimum 5 fills it
    fixture = build_validation_dataset(
        tmp_path,
        subdir="min-fee",
        bar_overrides={
            ("510500", days[1]): {"open": price, "high": price, "low": price, "close": price},
            ("510500", days[20]): {"open": price, "high": price, "low": price, "close": price},
        },
    )
    custom_costs = {
        "min_fee": {
            "name": "min_fee",
            "commission_rate": 0.0,
            "min_commission": 5.0,
            "slippage": 0.0,
            "stamp_duty": 0.0,
        }
    }
    report = run_c3_reconciliation(fixture["dataset"], cost_models=custom_costs)
    _assert_reconciled(report)
    item = _by_key(report)[(f"weekly_macd:510500:{days[0].isoformat()}", "min_fee")]
    for engine in ("python", "sql"):
        row = item[engine]
        assert row["status"] == "matured"
        assert row["shares"] == 100
        assert row["buy_amount"] == pytest.approx(999_995.0)
        assert row["buy_fee"] == pytest.approx(5.0)
        assert row["sell_fee"] == pytest.approx(5.0)
        assert row["cash_after_buy"] == pytest.approx(0.0)
        assert row["cash_final"] == pytest.approx(999_990.0)
        assert row["net_return"] == pytest.approx(-0.00001)

    # Insufficient cash: one lot plus commission exceeds the 1,000,000 notional.
    price2 = 9994.0
    fixture2 = build_validation_dataset(
        tmp_path,
        subdir="insufficient-cash",
        bar_overrides={
            ("510500", days[1]): {"open": price2, "high": price2, "low": price2, "close": price2},
            ("510500", days[20]): {"open": price2, "high": price2, "low": price2, "close": price2},
        },
    )
    report2 = run_c3_reconciliation(fixture2["dataset"])
    _assert_reconciled(report2)
    for cost_name in ("primary", "double"):
        item2 = _by_key(report2)[(f"weekly_macd:510500:{days[0].isoformat()}", cost_name)]
        for engine in ("python", "sql"):
            row = item2[engine]
            assert row["status"] == "unfillable"
            assert row["entry_price"] is None and row["shares"] is None


def test_c3_cross_year_holding_and_pending_maturity(tmp_path):
    start = dt.date(2024, 12, 3)
    end = dt.date(2025, 2, 28)
    days = open_days(start, end)
    fixture = build_validation_dataset(
        tmp_path,
        subdir="cross-year",
        start=start,
        end=end,
        events=[
            make_weekly_event("510500", days[15], allowed_first=False),
            make_weekly_event("159915", days[-3], allowed_first=False),  # fills entry, exit beyond calendar
            make_weekly_event("510300", days[-1], allowed_first=False),  # decision on last day -> pending, no entry
        ],
    )
    report = run_c3_reconciliation(fixture["dataset"])
    _assert_reconciled(report)
    rows = _by_key(report)
    cross = rows[(f"weekly_macd:510500:{days[15].isoformat()}", "primary")]
    for engine in ("python", "sql"):
        row = cross[engine]
        assert row["status"] == "matured"
        assert row["entry_date"] == days[16].isoformat()
        assert row["exit_date"].startswith("2025-")
        assert dt.date.fromisoformat(row["exit_date"]).year == 2025
        assert row["net_return"] is not None

    late_fill = rows[(f"weekly_macd:159915:{days[-3].isoformat()}", "primary")]
    for engine in ("python", "sql"):
        row = late_fill[engine]
        assert row["status"] == "pending"
        assert row["entry_date"] == days[-2].isoformat()
        assert row["exit_date"] is None
        assert row["entry_price"] is not None and row["shares"] is not None
        assert row["net_return"] is None
    no_entry = rows[(f"weekly_macd:510300:{days[-1].isoformat()}", "primary")]
    for engine in ("python", "sql"):
        row = no_entry[engine]
        assert row["status"] == "pending"
        assert row["entry_date"] is None and row["entry_price"] is None


def test_c3_benchmark_untradable_leaves_excess_empty(tmp_path):
    days = open_days(dt.date(2020, 1, 2), dt.date(2020, 3, 31))
    fixture = build_validation_dataset(
        tmp_path,
        subdir="benchmark-halt",
        bar_overrides={("510300", days[1]): {"volume": 0.0}},
    )
    report = run_c3_reconciliation(fixture["dataset"])
    _assert_reconciled(report)
    item = _by_key(report)[(f"weekly_macd:510500:{days[0].isoformat()}", "primary")]
    for engine in ("python", "sql"):
        row = item[engine]
        assert row["status"] == "matured"
        assert row["net_return"] is not None
        assert row["benchmark_net_return"] is None
        assert row["excess_return"] is None
        assert row["benchmark_mdd"] is None

    fixture2 = build_validation_dataset(
        tmp_path,
        subdir="benchmark-cash",
        bar_overrides={
            ("510300", days[1]): {"open": 9994.0, "high": 9994.0, "low": 9994.0, "close": 9994.0},
            ("510300", days[20]): {"open": 9994.0, "high": 9994.0, "low": 9994.0, "close": 9994.0},
        },
    )
    report2 = run_c3_reconciliation(fixture2["dataset"])
    _assert_reconciled(report2)
    item2 = _by_key(report2)[(f"weekly_macd:510500:{days[0].isoformat()}", "primary")]
    for engine in ("python", "sql"):
        row = item2[engine]
        assert row["status"] == "matured"
        assert row["benchmark_net_return"] is None
        assert row["excess_return"] is None


def test_c3_precision_changes_match(tmp_path):
    days = open_days(dt.date(2020, 1, 2), dt.date(2020, 3, 31))
    overrides = {}
    for code_index, code in enumerate(TARGET_CODES):
        for index, day in enumerate(days):
            base = 1.123456 + code_index * 0.333333 + index * 0.001234
            overrides[(code, day)] = {
                "open": round(base, 6),
                "high": round(base + 0.021111, 6),
                "low": round(base - 0.019999, 6),
                "close": round(base + 0.007777, 6),
                "amount": round(123456.78 + index * 7.77, 4),
            }
    fixture = build_validation_dataset(tmp_path, subdir="precision", bar_overrides=overrides)
    report = run_c3_reconciliation(fixture["dataset"])
    _assert_reconciled(report)
    item = _by_key(report)[(f"weekly_macd:510500:{days[0].isoformat()}", "primary")]
    assert item["python"]["net_return"] == item["sql"]["net_return"]
    assert item["python"]["buy_fee"] == item["sql"]["buy_fee"]


def test_c3_future_append_and_lookahead_do_not_change_earlier_results(tmp_path):
    days = open_days(dt.date(2020, 1, 2), dt.date(2020, 3, 31))
    base_days = open_days(dt.date(2020, 1, 2), dt.date(2020, 2, 28))
    base_fixture = build_validation_dataset(
        tmp_path,
        subdir="base-window",
        start=dt.date(2020, 1, 2),
        end=dt.date(2020, 2, 28),
    )
    base_report = run_c3_reconciliation(base_fixture["dataset"])
    _assert_reconciled(base_report)
    base_rows = _by_key(base_report)

    # Extend calendar and bars with later dates, including large price changes after the exits.
    late_overrides = {
        ("510500", day): {"open": 50.0, "high": 51.0, "low": 49.0, "close": 50.5} for day in days if day > base_days[-1]
    }
    extended = build_validation_dataset(
        tmp_path,
        subdir="extended-window",
        start=dt.date(2020, 1, 2),
        end=dt.date(2020, 3, 31),
        bar_overrides=late_overrides,
    )
    extended_report = run_c3_reconciliation(extended["dataset"])
    _assert_reconciled(extended_report)
    extended_rows = _by_key(extended_report)
    for event_id in (
        f"weekly_macd:510500:{base_days[0].isoformat()}",
        f"weekly_macd:159915:{base_days[1].isoformat()}",
    ):
        for cost_name in ("primary", "double"):
            for engine in ("python", "sql"):
                assert base_rows[(event_id, cost_name)][engine] == extended_rows[(event_id, cost_name)][engine]


def test_c3_out_of_order_rows_and_revision_isolation(tmp_path):
    baseline = build_validation_dataset(tmp_path, subdir="ordered")
    shuffled = build_validation_dataset(tmp_path, subdir="shuffled", shuffle_insert=True)
    baseline_report = run_c3_reconciliation(baseline["dataset"])
    shuffled_report = run_c3_reconciliation(shuffled["dataset"])
    _assert_reconciled(baseline_report)
    _assert_reconciled(shuffled_report)
    assert baseline["dataset"].manifest["content_sha256"] == shuffled["dataset"].manifest["content_sha256"]
    baseline_rows = _by_key(baseline_report)
    shuffled_rows = _by_key(shuffled_report)
    for key in baseline_rows:
        assert baseline_rows[key]["python"] == shuffled_rows[key]["python"]
        assert baseline_rows[key]["sql"] == shuffled_rows[key]["sql"]

    # A revised snapshot is a new frozen version; the old version stays reproducible.
    days = baseline["days"]
    revised = build_validation_dataset(
        tmp_path,
        subdir="revised",
        bar_overrides={("510500", days[20]): {"close": 9.99}},
    )
    revised_report = run_c3_reconciliation(revised["dataset"])
    _assert_reconciled(revised_report)
    assert revised["dataset"].manifest["dataset_id"] != baseline["dataset"].manifest["dataset_id"]
    rerun = run_c3_reconciliation(baseline["dataset"])
    _assert_reconciled(rerun)
    assert (
        _by_key(rerun)[(f"weekly_macd:510500:{days[0].isoformat()}", "primary")]
        == baseline_rows[(f"weekly_macd:510500:{days[0].isoformat()}", "primary")]
    )


def test_duplicate_event_keys_block_reconciliation_and_sql_guard(tmp_path):
    rows = [
        {"event_id": "weekly_macd:510500:2020-01-02", "cost_model": "primary", "status": "matured"},
        {"event_id": "weekly_macd:510500:2020-01-02", "cost_model": "primary", "status": "matured"},
    ]
    report = reconcile_results(
        "c3_t20",
        left_name="python",
        left_rows=rows,
        right_name="sql",
        right_rows=[rows[0]],
        key_fields=("event_id", "cost_model"),
        compare_fields=("status",),
    )
    assert report["summary"]["accepted"] is False
    assert any(issue["code"] == "duplicate_key" for issue in report["summary"]["integrity_errors"])

    import duckdb

    from qp.research.validation.sql_c3 import assert_unique_c3_events

    connection = duckdb.connect(":memory:")
    try:
        connection.execute(
            "create table events(event_set varchar, code varchar, data_date date, "
            "first_decision_date date, allowed_any boolean, allowed_first boolean, allowed_dates date[])"
        )
        connection.execute(
            "insert into events values "
            "('weekly_macd','510500','2020-01-02','2020-01-02',false,false,[]),"
            "('weekly_macd','510500','2020-01-02','2020-01-02',false,false,[])"
        )
        with pytest.raises(ValidationInputError) as excinfo:
            assert_unique_c3_events(connection)
        assert any(issue.code == "duplicate_event" for issue in excinfo.value.issues)
    finally:
        connection.close()
