"""Property tests for the research freeze layer using Hypothesis."""

from __future__ import annotations

import datetime as dt
import os
import shutil
import stat
import sys
import uuid
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _research_freeze_support import (  # noqa: E402
    build_args,
    build_source,
    default_weekly_events,
    write_snapshot,
)

from qp.research.freeze import (  # noqa: E402
    FreezeImmutabilityError,
    FreezeIntegrityError,
    build_frozen_dataset,
    open_frozen_dataset,
    verify_frozen_dataset,
)

UTC = dt.UTC
TABLES = (
    "instruments",
    "calendar",
    "corporate_actions",
    "universe",
    "quality",
    "bars_raw",
    "adjust_factors",
    "bars_adjusted",
    "events",
    "decisions",
)
HYPOTHESIS_SETTINGS = settings(
    max_examples=12,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)


@pytest.fixture
def built_dataset(tmp_path):
    source = build_source(tmp_path, subdir="base")
    return build_frozen_dataset(**build_args(source, tmp_path / "frozen"))


@HYPOTHESIS_SETTINGS
@given(
    cutoff_day=st.integers(min_value=1, max_value=31),
    cutoff_hour=st.sampled_from([6, 7, 8, 12, 15, 23]),
)
def test_as_of_filter_matches_duckdb_views_and_is_monotonic(built_dataset, cutoff_day, cutoff_hour):
    cutoff = dt.datetime(2020, 1, cutoff_day, cutoff_hour, 0, tzinfo=UTC)
    with built_dataset.connect(as_of=cutoff) as connection:
        for table in TABLES:
            arrow_count = built_dataset.read_table(table, as_of=cutoff).num_rows
            sql_count = connection.execute(f'select count(*) from "{table}"').fetchone()[0]
            assert arrow_count == sql_count
    earlier = cutoff - dt.timedelta(hours=1)
    for table in TABLES:
        assert (
            built_dataset.read_table(table, as_of=earlier).num_rows
            <= built_dataset.read_table(table, as_of=cutoff).num_rows
        )


@HYPOTHESIS_SETTINGS
@given(
    order=st.lists(st.integers(min_value=0, max_value=2), min_size=3, max_size=3, unique=True),
)
def test_content_hash_is_independent_of_row_insertion_order(tmp_path, order):
    days_in_order = order
    from _research_freeze_support import default_adjust, default_bars, default_calendar

    days = default_calendar()
    bars = default_bars(days)
    adjust = default_adjust(bars)
    # Permute the per-code blocks passed to insertion while preserving each bar/adjust pair.
    by_code = {}
    for bar, adj in zip(bars, adjust, strict=True):
        by_code.setdefault(bar["code"], []).append((bar, adj))
    codes_in_order = [sorted(by_code)[i] for i in days_in_order]
    ordered_bars = [pair[0] for code in codes_in_order for pair in by_code[code]]
    ordered_adjust = [pair[1] for code in codes_in_order for pair in by_code[code]]

    paths = []
    token = uuid.uuid4().hex
    for copy_index, (bars_rows, adjust_rows) in enumerate([(bars, adjust), (ordered_bars, ordered_adjust)]):
        root = tmp_path / f"order-{token}-{copy_index}"
        root.mkdir()
        snapshot = write_snapshot(root / "etf_master.sqlite", bars=bars_rows, adjust=adjust_rows)
        events = root / "events.csv"
        from _research_freeze_support import DAILY_COLUMNS, WEEKLY_COLUMNS, default_daily_events

        write_events_csv_local = __import__("_research_freeze_support").write_events_csv
        weekly = write_events_csv_local(events, default_weekly_events(), WEEKLY_COLUMNS)
        daily = write_events_csv_local(root / "daily.csv", default_daily_events(), DAILY_COLUMNS)
        out = tmp_path / f"frozen-{token}-{copy_index}"
        ds = build_frozen_dataset(
            snapshot=snapshot,
            weekly_events=weekly,
            daily_events=daily,
            calendar_file=None,
            out_dir=out,
            research_start=dt.date(2020, 1, 2),
            research_end=dt.date(2020, 3, 31),
            dataset_name="synthetic",
        )
        paths.append(ds)
    assert paths[0].manifest["content_sha256"] == paths[1].manifest["content_sha256"]
    assert {k: v["sha256"] for k, v in paths[0].manifest["tables"].items()} == {
        k: v["sha256"] for k, v in paths[1].manifest["tables"].items()
    }


@HYPOTHESIS_SETTINGS
@given(table=st.sampled_from(TABLES), byte_index=st.integers(min_value=0, max_value=255))
def test_any_single_byte_tamper_is_detected(built_dataset, tmp_path, table, byte_index):
    target_dir = tmp_path / f"tamper-{uuid.uuid4().hex}"
    shutil.copytree(built_dataset.path, target_dir)
    for item in [target_dir, *target_dir.rglob("*")]:
        os.chmod(item, stat.S_IRWXU)
    table_file = target_dir / built_dataset.manifest["tables"][table]["file"]
    data = bytearray(table_file.read_bytes())
    index = byte_index % len(data)
    data[index] ^= 0x5A
    table_file.write_bytes(bytes(data))
    report = verify_frozen_dataset(target_dir)
    assert report["ok"] is False
    assert any(item["code"] == "table_hash_mismatch" for item in report["errors"])
    with pytest.raises(FreezeIntegrityError):
        open_frozen_dataset(target_dir)


@HYPOTHESIS_SETTINGS
@given(
    event_code=st.sampled_from(["AAA", "BBB", "510300"]),
    decision_day=st.sampled_from(["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07"]),
)
def test_random_duplicate_event_always_blocks_freeze(tmp_path, event_code, decision_day):
    rows = default_weekly_events()
    duplicate = dict(
        rows[1],
        code=event_code,
        data_date="2019-12-27",
        first_decision_date=decision_day,
        last_decision_date=decision_day,
    )
    token = uuid.uuid4().hex
    source = build_source(tmp_path, subdir=f"dup-random-{token}", weekly_rows=[*rows, duplicate, duplicate])
    out = tmp_path / f"dup-random-frozen-{token}"
    with pytest.raises(FreezeIntegrityError) as excinfo:
        build_frozen_dataset(**build_args(source, out))
    assert any(issue.code == "duplicate_event" for issue in excinfo.value.issues)
    assert not out.exists()


@HYPOTHESIS_SETTINGS
@given(extra_rows=st.integers(min_value=1, max_value=4))
def test_future_append_never_changes_frozen_tables(tmp_path, extra_rows):
    token = uuid.uuid4().hex
    source = build_source(tmp_path, subdir=f"append-{token}", include_future_bars=extra_rows)
    out = tmp_path / f"append-frozen-{token}"
    dataset = build_frozen_dataset(**build_args(source, out))
    assert max(row["date"] for row in dataset.read_table("bars_raw").to_pylist()) <= dt.date(2020, 3, 31)
    excluded = [issue for issue in dataset.manifest["checks"]["warnings"] if issue["code"] == "future_rows_excluded"]
    assert excluded[0]["details"]["bars"] == extra_rows * 3
    with pytest.raises(FreezeImmutabilityError):
        build_frozen_dataset(**build_args(source, out))
