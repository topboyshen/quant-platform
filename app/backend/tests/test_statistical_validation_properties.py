"""Property-based checks for independent statistical validation primitives."""

from __future__ import annotations

import datetime as dt

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from qp.research.statistics import (
    block_bootstrap_stat,
    bootstrap_stat,
    build_event_clusters,
    holm_correction,
    permutation_test,
)

pytestmark = pytest.mark.assets

VALUES = st.lists(
    st.floats(min_value=-1.0, max_value=1.0, allow_nan=False, allow_infinity=False),
    min_size=0,
    max_size=30,
)
P_VALUE = st.one_of(
    st.none(),
    st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
)


@settings(max_examples=60, deadline=None)
@given(values=VALUES, stat=st.sampled_from(["mean", "median"]), block=st.integers(min_value=1, max_value=4))
def test_bootstrap_and_block_bootstrap_respect_bounds_and_determinism(values, stat, block):
    boot = bootstrap_stat(values, stat, n=60, seed=20261210)
    assert boot["n"] == len(values)
    if not values:
        assert boot["value"] is None and boot["ci_low"] is None and boot["p_two_sided"] is None
    else:
        expected = sum(values) / len(values) if stat == "mean" else sorted(values)[len(values) // 2]
        if stat == "median":
            ordered = sorted(values)
            m = len(ordered)
            expected = (ordered[(m - 1) // 2] + ordered[m // 2]) / 2
        assert boot["value"] == pytest.approx(expected)
        if len(values) >= 2:
            assert boot["ci_low"] <= boot["ci_high"]
            assert 0.0 <= boot["p_two_sided"] <= 1.0
    assert boot == bootstrap_stat(values, stat, n=60, seed=20261210)

    blocked = block_bootstrap_stat(values, stat, block_length=block, n=60, seed=20261210)
    assert blocked["n"] == len(values)
    assert blocked["block_length"] == block
    if len(values) >= 2:
        assert blocked["ci_low"] <= blocked["ci_high"]
        assert 0.0 <= blocked["p_two_sided"] <= 1.0
    else:
        assert blocked["p_two_sided"] is None
    assert blocked == block_bootstrap_stat(values, stat, block_length=block, n=60, seed=20261210)


@settings(max_examples=50, deadline=None)
@given(values=VALUES)
def test_permutation_test_bounds_and_positive_monotonicity(values):
    result = permutation_test(values, n=80, seed=20261211)
    assert result["n"] == len(values)
    if not values:
        assert result["p_two_sided"] is None and result["p_one_sided_positive"] is None
    else:
        assert result["observed_mean"] == pytest.approx(sum(values) / len(values))
        assert 0.0 <= result["p_two_sided"] <= 1.0
        assert 0.0 <= result["p_one_sided_positive"] <= 1.0
    assert result == permutation_test(values, n=80, seed=20261211)


def test_permutation_positive_one_sided_is_not_larger_than_two_sided():
    result = permutation_test([0.01, 0.02, 0.03, 0.04, 0.05], n=400, seed=20261211)
    assert result["p_one_sided_positive"] <= result["p_two_sided"]


@settings(max_examples=80, deadline=None)
@given(pvalues=st.dictionaries(st.sampled_from(["A", "B", "C", "D"]), P_VALUE, max_size=4))
def test_holm_correction_bounds_and_monotonicity(pvalues):
    result = holm_correction(pvalues, family_size=4, alpha=0.05)
    adjusted_values = []
    for name, p_value in pvalues.items():
        row = result[name]
        assert row["p"] == p_value
        if p_value is None:
            assert row["reject"] is False and row["adjusted_p"] is None
            continue
        assert row["adjusted_p"] is not None
        assert p_value - 1e-15 <= row["adjusted_p"] <= 1.0 + 1e-15
        if row["reject"]:
            assert row["adjusted_p"] <= 0.05 + 1e-15
        else:
            assert row["adjusted_p"] > 0.05 - 1e-15
    adjusted_values = sorted(row["adjusted_p"] for row in result.values() if row["adjusted_p"] is not None)
    assert adjusted_values == sorted(adjusted_values)


@settings(max_examples=30, deadline=None)
@given(
    rows=st.lists(
        st.tuples(
            st.sampled_from(["matured", "pending", "missing_price"]),
            st.floats(min_value=-0.5, max_value=0.5, allow_nan=False),
            st.integers(min_value=0, max_value=60),
        ),
        max_size=12,
    )
)
def test_event_cluster_means_lie_within_matured_value_ranges(rows):
    start = dt.date(2020, 1, 1)
    events = []
    by_week: dict[tuple[int, int], list[float]] = {}
    for status, value, offset in rows:
        day = start + dt.timedelta(days=offset)
        events.append(
            {
                "candidate": "C1",
                "cost_model": "primary",
                "status": status,
                "decision_date": day.isoformat(),
                "net_return": value if status == "matured" else None,
                "excess_return": value / 2 if status == "matured" else None,
            }
        )
        if status == "matured":
            week = (day.isocalendar().year, day.isocalendar().week)
            by_week.setdefault(week, []).append(value)
    clusters = build_event_clusters(events, "C1", "primary")
    all_weeks = {
        (
            dt.date.fromisoformat(event["decision_date"]).isocalendar().year,
            dt.date.fromisoformat(event["decision_date"]).isocalendar().week,
        )
        for event in events
    }
    assert {tuple(cluster["week"]) for cluster in clusters} == all_weeks
    for cluster in clusters:
        values = by_week.get(tuple(cluster["week"]))
        if not values:
            assert cluster["net"] is None
        else:
            assert cluster["net"] == pytest.approx(sum(values) / len(values))
            assert min(values) - 1e-15 <= cluster["net"] <= max(values) + 1e-15
            assert cluster["n_matured"] == len(values)
