"""Hypothesis properties for dual-engine natural observation window and calendar."""

from __future__ import annotations

import datetime as dt
import tempfile
from pathlib import Path

from _dual_engine_archive_support import observation_writer  # noqa: F401
from hypothesis import given, settings
from hypothesis import strategies as st

from qp.research.dualengine import REQUIRED_NATURAL_DAYS, ExplicitCalendar, evaluate_window

START = dt.date(2020, 3, 16)


@settings(max_examples=6, deadline=None)
@given(
    kinds=st.lists(
        st.sampled_from(["natural", "manual", "missing"]),
        min_size=REQUIRED_NATURAL_DAYS,
        max_size=REQUIRED_NATURAL_DAYS,
    )
)
def test_window_complete_iff_all_ten_open_days_are_valid_natural(write_observation, kinds):
    days = [START + dt.timedelta(days=index) for index in range(REQUIRED_NATURAL_DAYS)]
    with tempfile.TemporaryDirectory(prefix="qp-dual-prop-window-") as temp:
        root = Path(temp) / "observations"
        for day, kind in zip(days, kinds, strict=True):
            if kind != "missing":
                write_observation(root, day, trigger=kind)
        calendar = ExplicitCalendar({day: True for day in days}, origin="test")
        result = evaluate_window(root, calendar=calendar, start=days[0], as_of=days[-1])
        natural_count = kinds.count("natural")
        manual_count = kinds.count("manual")
        assert result["observed_days"] == natural_count
        assert result["trading_days_elapsed"] == REQUIRED_NATURAL_DAYS
        assert result["manual_records_ignored"] == manual_count
        assert result["missing_days"] == [days[i].isoformat() for i, kind in enumerate(kinds) if kind != "natural"]
        assert result["complete"] is (natural_count == REQUIRED_NATURAL_DAYS)
        assert result["status"] == ("complete" if natural_count == REQUIRED_NATURAL_DAYS else "failed")


@settings(max_examples=80, deadline=None)
@given(
    rows=st.dictionaries(
        st.dates(min_value=dt.date(2020, 1, 1), max_value=dt.date(2020, 12, 31)),
        st.booleans(),
        min_size=1,
        max_size=13,
    ),
    day=st.dates(min_value=dt.date(2019, 12, 1), max_value=dt.date(2021, 2, 1)),
)
def test_explicit_calendar_tri_state_contract(rows, day):
    calendar = ExplicitCalendar(rows, origin="prop")
    status = calendar.status(day)
    if day in rows:
        assert status.state == ("open" if rows[day] else "closed")
        assert status.source == "prop_calendar"
        return
    if day.weekday() >= 5:
        assert status.state == "closed" and status.source == "calendar_weekend"
    elif day < min(rows) or day > max(rows):
        assert status.state == "unknown" and status.reason == "calendar_not_covered"
    else:
        assert status.state == "unknown" and status.reason == "calendar_gap"
