"""Reports do not require a sequence of sessions. Explicit calendar checks remain strict."""

from __future__ import annotations

import datetime as dt
import tempfile
from pathlib import Path

from _dual_engine_archive_support import observation_writer  # noqa: F401
from hypothesis import given, settings
from hypothesis import strategies as st

from qp.research.dualengine import ExplicitCalendar, verify_observations


@settings(max_examples=6, deadline=None)
@given(kinds=st.lists(st.sampled_from(["natural", "manual", "missing"]), min_size=1, max_size=4))
def test_verification_depends_only_on_existing_evidence(write_observation, kinds):
    with tempfile.TemporaryDirectory(prefix="qp-dual-archive-") as temp:
        root = Path(temp) / "reports"
        root.mkdir()
        for index, kind in enumerate(kinds):
            if kind != "missing":
                write_observation(root, dt.date(2020, 3, 16 + index), trigger=kind)
        result = verify_observations(root)
        assert result["ok"], result["errors"]
        assert sorted(record["trigger"] for record in result["records"]) == sorted(
            kind for kind in kinds if kind != "missing"
        )
        assert not {"observed_days", "required_days", "missing_days", "complete"}.intersection(result)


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
