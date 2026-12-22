"""B3 regression tests: historical recomputation follows the frozen dataset window."""

from __future__ import annotations

import datetime as dt

import pytest
from _research_validation_support import C13_CODES, build_c13_dataset, make_weekly_event
from test_historical_recompute import _build_recompute_fixture, _daily_event

from qp.research.recompute import run_historical_recomputation
from qp.research.validation import run_phase3_reconciliation, run_phase4_reconciliation


def _window_events(day: dt.date) -> list[dict[str, str]]:
    return [
        make_weekly_event(
            C13_CODES[0],
            day,
            allowed_first=True,
            allowed_dates=[day],
            data_date=day,
            first_level="ok",
        ),
        make_weekly_event(
            C13_CODES[1],
            day,
            allowed_first=False,
            allowed_dates=[day + dt.timedelta(days=3)],
            allowed_any=True,
            data_date=day,
            first_level="critical",
        ),
    ]


@pytest.mark.parametrize("start", [dt.date(2026, 11, 2), dt.date(2027, 1, 4)])
def test_phase3_custom_window_uses_manifest_calendar_and_records_preheat(tmp_path, start):
    end = start + dt.timedelta(days=49)
    decision_day = start + dt.timedelta(days=11)
    fixture = build_c13_dataset(
        tmp_path,
        start=start,
        end=end,
        prehistory_start=start - dt.timedelta(days=560),
        weekly_events_rows=_window_events(decision_day),
    )
    days = fixture["days"]
    report = run_historical_recomputation(fixture["out_dir"], phases=("phase3",))
    phase3 = report["results"]["phase3"]
    inputs = phase3["inputs"]
    assert inputs["calendar_open_days"] == len(days)
    assert inputs["research_window_start"] == start.isoformat()
    assert inputs["research_window_end"] == end.isoformat()
    assert inputs["calendar_first_open"] == days[0].isoformat()
    assert inputs["calendar_last_open"] == days[-1].isoformat()
    assert inputs["preheat_bar_days"] > 0
    assert inputs["preheat_bar_last_date"] < start.isoformat()
    assert inputs["bar_first_date"] < start.isoformat()
    assert inputs["decision_window_bar_days"] == len(days)

    validation = run_phase3_reconciliation(fixture["out_dir"])
    h20_primary = [
        entry["python"]
        for entry in validation["events"]
        if entry["python"]["horizon"] == 20 and entry["python"]["cost_model"] == "primary"
    ]
    assert len(h20_primary) == 2
    decision_index = days.index(decision_day)
    offsets = {C13_CODES[0]: 1, C13_CODES[1]: 2}
    for row in h20_primary:
        offset = offsets[row["code"]]
        expected_entry = days[decision_index + offset]
        expected_exit = days[decision_index + offset + 19]
        assert expected_exit <= end
        assert row["status"] == "matured"
        assert row["entry_date"] == expected_entry.isoformat()
        assert row["exit_date"] == expected_exit.isoformat()
        assert row["net_return"] is not None
    assert phase3["full_sample"]["h20"]["n_events"] == 2
    assert phase3["full_sample"]["h20"]["n_matured"] == 2
    assert phase3["full_sample"]["h20"]["sample_years"] == [start.year]
    assert str(start.year) in phase3["years"]
    assert phase3["years"][str(start.year)]["partial"] is True


def test_phase3_custom_window_cross_year_summary_tracks_2027_maturity(tmp_path):
    start = dt.date(2026, 12, 7)
    end = dt.date(2027, 3, 26)
    day_2026 = dt.date(2026, 12, 18)
    day_2027 = dt.date(2027, 1, 15)
    events = [
        make_weekly_event(
            C13_CODES[0],
            day_2026,
            allowed_first=True,
            allowed_dates=[day_2026],
            data_date=day_2026,
            first_level="ok",
        ),
        make_weekly_event(
            C13_CODES[1],
            day_2027,
            allowed_first=True,
            allowed_dates=[day_2027],
            data_date=day_2027,
            first_level="critical",
        ),
    ]
    fixture = build_c13_dataset(
        tmp_path,
        start=start,
        end=end,
        prehistory_start=start - dt.timedelta(days=560),
        weekly_events_rows=events,
    )
    days = fixture["days"]
    report = run_historical_recomputation(fixture["out_dir"], phases=("phase3",))
    phase3 = report["results"]["phase3"]
    assert phase3["inputs"]["calendar_open_days"] == len(days)
    assert {day.year for day in days} == {2026, 2027}

    validation = run_phase3_reconciliation(fixture["out_dir"])
    rows = [
        entry["python"]
        for entry in validation["events"]
        if entry["python"]["horizon"] == 20 and entry["python"]["cost_model"] == "primary"
    ]
    assert len(rows) == 2 and all(row["status"] == "matured" for row in rows)
    by_code = {row["code"]: row for row in rows}
    assert by_code[C13_CODES[0]]["exit_date"] >= "2027-01-01"
    idx_2026 = days.index(day_2026)
    assert by_code[C13_CODES[0]]["entry_date"] == days[idx_2026 + 1].isoformat()
    assert by_code[C13_CODES[0]]["exit_date"] == days[idx_2026 + 1 + 19].isoformat()
    idx_2027 = days.index(day_2027)
    assert by_code[C13_CODES[1]]["entry_date"] == days[idx_2027 + 1].isoformat()
    assert by_code[C13_CODES[1]]["exit_date"] == days[idx_2027 + 1 + 19].isoformat()
    assert phase3["full_sample"]["h20"]["n_matured"] == 2
    assert phase3["years"]["2026"]["partial"] is True
    assert phase3["years"]["2027"]["partial"] is True
    assert phase3["years"]["2027"]["n_clusters"] >= 1


def test_phase4_custom_window_matches_validated_event_details(tmp_path):
    start = dt.date(2027, 1, 4)
    end = start + dt.timedelta(days=49)
    decision_day = start + dt.timedelta(days=11)
    weekly_events = [
        make_weekly_event(
            C13_CODES[0],
            decision_day,
            allowed_first=True,
            allowed_dates=[decision_day],
            data_date=decision_day,
            first_level="critical",
        ),
        make_weekly_event(
            C13_CODES[1],
            decision_day,
            allowed_first=False,
            allowed_any=False,
            allowed_dates=[],
            data_date=decision_day,
            first_level="critical",
        ),
    ]
    daily_events = [_daily_event(C13_CODES[2], decision_day, allowed=True, level="ok")]
    fixture = build_c13_dataset(
        tmp_path,
        start=start,
        end=end,
        prehistory_start=start - dt.timedelta(days=560),
        weekly_events_rows=weekly_events,
        daily_events_rows=daily_events,
    )
    validation = run_phase4_reconciliation(fixture["out_dir"])
    assert validation["summary"]["accepted"] is True

    report = run_historical_recomputation(fixture["out_dir"], phases=("phase4",))
    phase4 = report["results"]["phase4"]
    assert report["verification"]["phase4"]["accepted"] is True
    detail_keys = {
        (row["candidate"], row["cost_model"], row["code"], row["data_date"]): row for row in phase4["events"]
    }
    validation_rows = {
        (
            entry["python"]["candidate"],
            entry["python"]["cost_model"],
            entry["python"]["code"],
            entry["python"]["data_date"],
        ): entry["python"]
        for entry in validation["events"]
    }
    assert set(detail_keys) == set(validation_rows)
    for key, expected in validation_rows.items():
        actual = detail_keys[key]
        for field in ("status", "entry_date", "exit_date", "net_return", "entry_price", "exit_price"):
            assert actual.get(field) == expected.get(field), (key, field)
    matured = [row for row in detail_keys.values() if row["status"] == "matured"]
    assert matured
    assert all(row["entry_date"] and row["entry_date"] >= start.isoformat() for row in matured)
    # Every matured event's T+20 dates follow the dataset calendar, not the old 2026 calendar.
    days = fixture["days"]
    for row in matured:
        assert row["entry_date"] in {day.isoformat() for day in days}
        assert row["exit_date"] in {day.isoformat() for day in days}
    c1 = phase4["candidates"]["C1"]
    assert c1["years_with_sample"] == [2027]
    assert c1["capacity"]["n_selected"] == 1
    assert c1["capacity"]["per_year"] == {"2027": 1}
    assert c1["capacity"]["full_year_median"] is None
    assert c1["nonoverlap_20"]["n_selected"] == 1
    assert c1["nonoverlap_20"]["per_year"] == {"2027": 1}
    assert c1["nonoverlap_20"]["full_year_median"] is None
    assert c1["compounding"]["years"]["2027"]["n_trades"] == 1
    assert c1["compounding"]["compound_2020_2025"] is None
    assert c1["money"]["annual_amount_nonoverlap"] is None


def test_partial_year_flags_cover_both_window_edges():
    from qp.research.recompute.common import partial_year_flags

    default_calendar = [dt.date(2020, 1, 2), dt.date(2021, 1, 4), dt.date(2026, 1, 5)]
    flags = partial_year_flags(default_calendar, dt.date(2020, 1, 2), dt.date(2026, 11, 13))
    assert flags[2020] is False
    assert flags[2021] is False
    assert flags[2026] is True
    cross_year_calendar = [
        dt.date(2026, 1, 5),
        dt.date(2026, 12, 7),
        dt.date(2027, 1, 4),
        dt.date(2027, 3, 26),
    ]
    cross_flags = partial_year_flags(cross_year_calendar, dt.date(2026, 12, 7), dt.date(2027, 3, 26))
    assert cross_flags[2026] is True and cross_flags[2027] is True


def test_default_fixture_window_calendar_is_unchanged(tmp_path):
    fixture = _build_recompute_fixture(tmp_path, subdir="default-window")
    days = fixture["days"]
    report = run_historical_recomputation(fixture["out_dir"], phases=("phase3",))
    inputs = report["results"]["phase3"]["inputs"]
    assert inputs["calendar_open_days"] == len(days)
    assert inputs["calendar_first_open"] == days[0].isoformat()
    assert inputs["calendar_last_open"] == days[-1].isoformat()
    assert inputs["research_window_start"] == days[0].isoformat()
    assert inputs["research_window_end"] == days[-1].isoformat()
    assert report["results"]["phase3"]["full_sample"]["h20"]["n_matured"] >= 1


def test_default_main_window_recompute_preserves_frozen_protocol(tmp_path):
    start = dt.date(2020, 1, 2)
    end = dt.date(2026, 11, 13)
    decision = dt.date(2023, 6, 16)
    fixture = build_c13_dataset(
        tmp_path,
        subdir="default-main-window",
        start=start,
        end=end,
        prehistory_start=dt.date(2018, 6, 1),
        weekly_events_rows=[
            make_weekly_event(
                C13_CODES[0],
                decision,
                allowed_first=True,
                allowed_dates=[decision],
                data_date=decision,
                first_level="critical",
            ),
            make_weekly_event(
                C13_CODES[1],
                decision,
                allowed_first=False,
                allowed_any=False,
                allowed_dates=[],
                data_date=decision,
                first_level="critical",
            ),
        ],
        daily_events_rows=[_daily_event(C13_CODES[2], decision)],
    )
    report = run_historical_recomputation(fixture["out_dir"], phases=("phase3", "phase4"))
    inputs = report["results"]["phase3"]["inputs"]
    assert inputs["research_window_start"] == start.isoformat()
    assert inputs["research_window_end"] == end.isoformat()
    assert inputs["calendar_open_days"] == len(fixture["days"])
    years = report["results"]["phase3"]["years"]
    assert sorted(years) == [str(year) for year in range(2020, 2027)]
    assert {year: info["partial"] for year, info in years.items()} == {
        **{str(year): False for year in range(2020, 2026)},
        "2026": True,
    }
    for name in ("C1", "C2", "C3", "C4"):
        candidate = report["results"]["phase4"]["candidates"][name]
        assert sorted(candidate["capacity"]["per_year"]) == [str(year) for year in range(2020, 2027)]
        assert sorted(candidate["nonoverlap_20"]["per_year"]) == [str(year) for year in range(2020, 2027)]
        assert sorted(candidate["compounding"]["years"]) == [str(year) for year in range(2020, 2026)]
        assert candidate["capacity"]["full_year_median"] is not None
        assert candidate["compounding"]["compound_2020_2025"] is not None


def test_custom_end_window_compounding_lists_partial_year_trades(tmp_path):
    start = dt.date(2020, 1, 2)
    end = dt.date(2026, 12, 22)
    decision = dt.date(2026, 10, 16)
    fixture = build_c13_dataset(
        tmp_path,
        start=start,
        end=end,
        prehistory_start=start - dt.timedelta(days=560),
        weekly_events_rows=[
            make_weekly_event(
                C13_CODES[0],
                decision,
                allowed_first=True,
                allowed_dates=[decision],
                data_date=decision,
                first_level="critical",
            ),
            make_weekly_event(
                C13_CODES[1],
                decision,
                allowed_first=False,
                allowed_any=False,
                allowed_dates=[],
                data_date=decision,
                first_level="critical",
            ),
        ],
        daily_events_rows=[_daily_event(C13_CODES[2], decision)],
    )
    report = run_historical_recomputation(fixture["out_dir"], phases=("phase4",))
    candidate = report["results"]["phase4"]["candidates"]["C1"]
    assert candidate["n_matured"] == 1
    assert candidate["capacity"]["per_year"]["2026"] == 1
    compound = candidate["compounding"]
    assert compound["n_selected"] == 1
    assert compound["years"]["2026"]["n_trades"] == 1
    assert sum(row["n_trades"] for row in compound["years"].values()) == compound["n_selected"]
    assert compound["compound_2020_2025"] is not None
