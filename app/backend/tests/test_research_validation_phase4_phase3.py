"""Independent DuckDB SQL validation tests for phase-4 C1-C4 and phase-3 horizons."""

from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _research_validation_support import (  # noqa: E402
    TARGET_CODES,
    build_c13_dataset,
    build_validation_dataset,
    make_weekly_event,
)

from qp.research.validation import (  # noqa: E402
    run_c13_reconciliation,
    run_phase3_reconciliation,
    run_phase4_reconciliation,
)


def _daily_event(code: str, day: dt.date) -> dict[str, str]:
    return {
        "code": code,
        "name": "测试ETF",
        "sector": "行业",
        "data_date": day.isoformat(),
        "first_decision_date": day.isoformat(),
        "last_decision_date": day.isoformat(),
        "days_triggered": "1",
        "signal_type": "daily_macd_golden_cross",
        "period": "D",
        "dif": "0.01",
        "dea": "0.005",
        "close": "1.5",
        "first_level": "ok",
        "gate": "allowed",
        "allowed_any": "True",
        "allowed_first": "True",
    }


def test_phase4_c1_c4_reconciliation_matches_with_pending_candidate(tmp_path):
    start = dt.date(2020, 1, 2)
    end = dt.date(2020, 3, 31)
    days = [start + dt.timedelta(days=i) for i in range((end - start).days + 1)]
    days = [day for day in days if day.weekday() < 5]
    weekly = [
        make_weekly_event("510500", days[0], allowed_first=True, allowed_dates=[days[0]], first_level="critical"),
        make_weekly_event("159915", days[1], allowed_first=True, allowed_dates=[days[1]], first_level="ok"),
        make_weekly_event("512480", days[2], allowed_first=False, allowed_any=False, first_level="critical"),
        make_weekly_event("512890", days[55], allowed_first=True, allowed_dates=[days[55]], first_level="ok"),
    ]
    daily = [_daily_event("513180", days[3])]
    fixture = build_c13_dataset(
        tmp_path,
        subdir="phase4-candidates",
        start=start,
        end=end,
        weekly_events_rows=weekly,
        daily_events_rows=daily,
    )
    report = run_phase4_reconciliation(fixture["out_dir"])
    summary = report["summary"]
    assert summary["accepted"] is True
    assert summary["n_unexplained"] == 0
    assert summary["n_keys"] == 12  # C1=3, C2=1, C3=1, C4=1 events, primary+double
    python_rows = [entry["python"] for entry in report["events"]]
    pending = [
        row
        for row in python_rows
        if row["candidate"] == "C1" and row["code"] == "512890" and row["cost_model"] == "primary"
    ]
    assert len(pending) == 1
    assert pending[0]["status"] == "pending"
    assert pending[0]["entry_date"] is not None
    assert pending[0]["exit_date"] is None
    assert pending[0]["entry_price"] is not None
    c4 = [
        row
        for row in python_rows
        if row["candidate"] == "C4" and row["code"] == "513180" and row["cost_model"] == "primary"
    ]
    assert len(c4) == 1 and c4[0]["status"] == "matured"


def test_phase3_horizon_reconciliation_matches_with_pending_horizon(tmp_path):
    start = dt.date(2020, 1, 2)
    end = dt.date(2020, 3, 31)
    days = [start + dt.timedelta(days=i) for i in range((end - start).days + 1)]
    days = [day for day in days if day.weekday() < 5]
    events = [
        make_weekly_event(TARGET_CODES[1], days[0], allowed_first=True, allowed_dates=[days[0]]),
        make_weekly_event(TARGET_CODES[2], days[20], allowed_first=True, allowed_dates=[days[20]]),
        make_weekly_event(TARGET_CODES[1], days[55], allowed_first=True, allowed_dates=[days[55]]),
    ]
    fixture = build_validation_dataset(
        tmp_path,
        subdir="phase3-horizons",
        start=start,
        end=end,
        events=events,
    )
    report = run_phase3_reconciliation(fixture["out_dir"])
    summary = report["summary"]
    assert summary["accepted"] is True
    assert summary["n_unexplained"] == 0
    assert summary["n_keys"] == 18  # 3 events * 3 horizons * 2 cost models
    python_rows = [entry["python"] for entry in report["events"]]
    pending = [
        row
        for row in python_rows
        if row["code"] == TARGET_CODES[1]
        and row["data_date"] == days[55].isoformat()
        and row["horizon"] == 20
        and row["cost_model"] == "primary"
    ]
    assert len(pending) == 1
    assert pending[0]["status"] == "pending"
    assert pending[0]["entry_date"] is None
    assert pending[0]["net_return"] is None
    short = [
        row
        for row in python_rows
        if row["code"] == TARGET_CODES[1]
        and row["data_date"] == days[55].isoformat()
        and row["horizon"] == 5
        and row["cost_model"] == "primary"
    ]
    assert len(short) == 1 and short[0]["status"] == "matured"
    assert short[0]["shares"] is not None and short[0]["shares"] > 0


def test_c13_reconciliation_supports_manifest_window_into_2027(tmp_path):
    fixture = build_c13_dataset(
        tmp_path,
        subdir="c13-2027",
        start=dt.date(2027, 1, 4),
        end=dt.date(2027, 3, 31),
        prehistory_start=dt.date(2025, 6, 2),
    )
    report = run_c13_reconciliation(fixture["out_dir"])
    assert report["summary"]["accepted"] is True
    assert report["summary"]["n_unexplained"] == 0
    assert report["summary"]["n_keys"] > 0


def test_phase3_reconciliation_uses_frozen_price_basis_for_null_adjusted_fields(tmp_path):
    start = dt.date(2020, 1, 2)
    end = dt.date(2020, 3, 31)
    days = [start + dt.timedelta(days=i) for i in range((end - start).days + 1)]
    days = [day for day in days if day.weekday() < 5]
    event = make_weekly_event(TARGET_CODES[1], days[0], allowed_first=True, allowed_dates=[days[0]])
    fixture = build_validation_dataset(
        tmp_path,
        subdir="phase3-null-adjust",
        start=start,
        end=end,
        events=[event],
        adjust_overrides={(TARGET_CODES[1], days[1]): {"adj_open": None}},
    )
    report = run_phase3_reconciliation(fixture["out_dir"])
    assert report["summary"]["accepted"] is True
    assert report["summary"]["n_unexplained"] == 0
    rows = [
        entry
        for entry in report["events"]
        if entry["python"]["code"] == TARGET_CODES[1]
        and entry["python"]["horizon"] == 20
        and entry["python"]["cost_model"] == "primary"
    ]
    assert len(rows) == 1
    assert rows[0]["python"]["status"] == "missing_price"
    assert rows[0]["sql"]["status"] == "missing_price"


def test_reconcile_results_rejects_empty_results():
    from qp.research.validation.compare import reconcile_results

    report = reconcile_results(
        "c3_t20",
        left_rows=[],
        right_rows=[],
        key_fields=("event_id", "cost_model"),
        compare_fields=("status",),
    )
    assert report["summary"]["n_keys"] == 0
    assert report["summary"]["accepted"] is False
    assert any(item["code"] == "empty_results" for item in report["summary"]["integrity_errors"])
