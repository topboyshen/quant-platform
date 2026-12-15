"""Research freeze layer regression tests and counterexamples.

The tests are intentionally written against synthetic source snapshots only;
raw market data stays in the approved research environment and is never
committed.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import sys
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _research_freeze_support import (  # noqa: E402
    WEEKLY_COLUMNS,
    build_args,
    build_source,
    default_daily_events,
    default_weekly_events,
    write_events_csv,
)

from qp.research.freeze import (  # noqa: E402
    FORMAT_VERSION,
    SCHEMA_VERSION,
    ExperimentStore,
    FreezeImmutabilityError,
    FreezeIntegrityError,
    build_frozen_dataset,
    open_frozen_dataset,
    verify_frozen_dataset,
)

UTC = dt.UTC
CST = dt.timezone(dt.timedelta(hours=8))


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def issue_codes(error: FreezeIntegrityError) -> set[str]:
    return {issue.code for issue in error.issues}


def _make_writable(path: Path) -> None:
    for item in [path, *path.rglob("*")]:
        os.chmod(item, stat.S_IRWXU)


def _rebuild_table_without_primary_key(path: Path, table: str, columns: str, select_sql: str | None = None) -> None:
    connection = sqlite3.connect(path)
    try:
        old_sql = connection.execute(
            "select sql from sqlite_master where type='table' and name=?", (table,)
        ).fetchone()[0]
        connection.execute(f"alter table {table} rename to {table}_old")
        sql = old_sql
        while True:
            low = sql.lower()
            idx = low.find("primary key")
            if idx < 0:
                break
            start = idx
            cursor = idx - 1
            while cursor >= 0 and sql[cursor].isspace():
                cursor -= 1
            if cursor >= 0 and sql[cursor] == ",":
                start = cursor
            tail = idx + len("primary key")
            while tail < len(sql) and sql[tail].isspace():
                tail += 1
            if tail < len(sql) and sql[tail] == "(":
                end = sql.find(")", tail) + 1
            else:
                end = idx + len("primary key")
            sql = sql[:start] + sql[end:]
        connection.execute(sql)
        cols = select_sql or columns
        connection.execute(f"insert into {table} select {cols} from {table}_old")
        connection.execute(f"drop table {table}_old")
        connection.commit()
    finally:
        connection.close()


def test_build_creates_versioned_manifest_with_hashes_and_field_definitions(tmp_path):
    source = build_source(tmp_path)
    out = tmp_path / "frozen"
    dataset = build_frozen_dataset(**build_args(source, out))

    assert dataset.path == out
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest == dataset.manifest
    assert manifest["format"] == FORMAT_VERSION == "qp-research-freeze"
    assert manifest["schema_version"] == SCHEMA_VERSION == "1.0"
    assert manifest["dataset_id"] == f"synthetic-{manifest['content_sha256'][:12]}"
    assert manifest["source"]["snapshot"]["sha256"] == sha256_file(source["snapshot"])
    assert manifest["source"]["event_sources"]["weekly_macd"]["sha256"] == sha256_file(source["weekly_events"])
    assert manifest["source"]["event_sources"]["daily_macd"]["sha256"] == sha256_file(source["daily_events"])
    assert manifest["source"]["calendar_file"]["sha256"] == sha256_file(source["calendar_file"])
    assert manifest["parameters"]["research_window"] == {"start": "2020-01-02", "end": "2020-03-31"}
    assert manifest["price_basis"]["name"] == "adjusted_total_return_with_raw_fallback"
    assert "adjust_factor" in manifest["price_basis"]["rule"]
    assert manifest["visibility_policy"]["timezone"] == "Asia/Shanghai"
    assert manifest["visibility_policy"]["market_close"] == "15:00"

    expected_tables = {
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
    }
    assert expected_tables <= set(manifest["tables"])
    assert set(manifest["field_definitions"]) == expected_tables
    for table_name in expected_tables:
        entry = manifest["tables"][table_name]
        file_path = out / entry["file"]
        assert file_path.is_file()
        assert sha256_file(file_path) == entry["sha256"]
        assert file_path.stat().st_size == entry["bytes"]
        arrow_table = dataset.read_table(table_name)
        assert arrow_table.num_rows == entry["rows"]
        assert isinstance(arrow_table, pa.Table)
        assert manifest["field_definitions"][table_name]["columns"]
        assert entry["primary_key"]

    report = verify_frozen_dataset(out)
    assert report["ok"] is True
    assert report["errors"] == []
    assert report["manifest_sha256"] == sha256_file(out / "manifest.json")
    # File-level read-only enforcement blocks accidental edits.
    for file_path in out.rglob("*"):
        if file_path.is_file():
            assert stat.S_IMODE(file_path.stat().st_mode) & 0o222 == 0


def test_prices_preserve_raw_adjusted_and_basis_semantics(tmp_path):
    source = build_source(tmp_path)
    connection = sqlite3.connect(source["snapshot"])
    try:
        connection.execute("update adjust_factor set adj_close=NULL where code='AAA' and date='2020-01-03'")
        connection.execute("delete from adjust_factor where code='BBB' and date='2020-01-06'")
        connection.commit()
    finally:
        connection.close()

    out = tmp_path / "frozen"
    dataset = build_frozen_dataset(**build_args(source, out))
    rows = dataset.read_table("bars_adjusted").to_pylist()
    by_key = {(row["code"], row["date"].isoformat()): row for row in rows}

    aaa = by_key[("AAA", "2020-01-03")]
    assert aaa["has_adjust_record"] is True
    assert aaa["raw_close"] != aaa["adj_close"] or aaa["raw_open"] != aaa["open"]
    assert aaa["close"] is None  # adjust record exists: never fall back to raw per field
    assert aaa["open"] == aaa["adj_open"]
    assert aaa["raw_close"] is not None

    bbb = by_key[("BBB", "2020-01-06")]
    assert bbb["has_adjust_record"] is False
    assert bbb["open"] == bbb["raw_open"]
    assert bbb["high"] == bbb["raw_high"]
    assert bbb["low"] == bbb["raw_low"]
    assert bbb["close"] == bbb["raw_close"]
    assert bbb["price_basis"] == "adjusted_total_return_with_raw_fallback"
    assert dataset.manifest["checks"]["warnings"]  # missing adjust record is recorded
    assert any(warning["code"] == "missing_adjust_record" for warning in dataset.manifest["checks"]["warnings"])


def test_events_decisions_and_visibility_filters(tmp_path):
    source = build_source(tmp_path)
    dataset = build_frozen_dataset(**build_args(source, tmp_path / "frozen"))

    events = dataset.read_table("events").to_pylist()
    weekly = {row["event_id"]: row for row in events if row["event_set"] == "weekly_macd"}
    assert len(weekly) == 3
    bbb = weekly["weekly_macd:BBB:2019-12-27"]
    assert bbb["allowed_dates"] == [dt.date(2020, 1, 7), dt.date(2020, 1, 8)]
    assert bbb["first_decision_date"] == dt.date(2020, 1, 2)
    assert bbb["visible_at"] == dt.datetime(2020, 1, 8, 7, 0, tzinfo=UTC)
    assert bbb["first_visible_at"] == dt.datetime(2020, 1, 2, 7, 0, tzinfo=UTC)
    aaa = weekly["weekly_macd:AAA:2019-12-27"]
    assert aaa["allowed_any"] is False
    assert aaa["allowed_first"] is False
    assert aaa["allowed_dates"] == []

    decisions = dataset.read_table("decisions").to_pylist()
    bbb_decisions = sorted(
        (row for row in decisions if row["event_id"] == "weekly_macd:BBB:2019-12-27"),
        key=lambda row: row["decision_date"],
    )
    assert [row["decision_date"] for row in bbb_decisions] == [
        dt.date(2020, 1, 2),
        dt.date(2020, 1, 7),
        dt.date(2020, 1, 8),
    ]
    assert [row["is_first_decision"] for row in bbb_decisions] == [True, False, False]
    assert [row["is_allowed"] for row in bbb_decisions] == [False, True, True]
    assert bbb_decisions[0]["first_level"] == "critical"
    assert [row["decision_seq"] for row in bbb_decisions] == [1, 2, 3]
    assert bbb_decisions[1]["visible_at"] == dt.datetime(2020, 1, 7, 7, 0, tzinfo=UTC)

    cutoff = dt.datetime(2020, 1, 2, 7, 0, tzinfo=UTC)
    visible_events = dataset.read_table("events", as_of=cutoff).to_pylist()
    visible_ids = {row["event_id"] for row in visible_events}
    assert "weekly_macd:AAA:2019-12-27" in visible_ids
    assert "weekly_macd:BBB:2019-12-27" not in visible_ids  # full row includes later allowed dates
    visible_decisions = dataset.read_table("decisions", as_of=cutoff).to_pylist()
    assert not any(
        row["event_id"] == "weekly_macd:BBB:2019-12-27" and row["decision_date"] > dt.date(2020, 1, 2)
        for row in visible_decisions
    )
    assert any(
        row["event_id"] == "weekly_macd:BBB:2019-12-27" and row["decision_date"] == dt.date(2020, 1, 2)
        for row in visible_decisions
    )

    bar_cutoff = dt.datetime(2020, 1, 10, 7, 0, tzinfo=UTC)
    bars_visible = dataset.read_table("bars_raw", as_of=bar_cutoff).to_pylist()
    assert bars_visible
    assert max(row["date"] for row in bars_visible) == dt.date(2020, 1, 10)
    assert all(row["visible_at"] <= bar_cutoff for row in bars_visible)

    with dataset.connect(as_of=cutoff) as connection:
        event_count = connection.execute("select count(*) from events").fetchone()[0]
        decision_count = connection.execute("select count(*) from decisions").fetchone()[0]
        assert event_count == len(visible_events)
        assert decision_count == len(visible_decisions)
        assert connection.execute("select count(*) from bars_raw").fetchone()[0] == len(
            dataset.read_table("bars_raw", as_of=cutoff).to_pylist()
        )


def test_future_rows_after_research_window_are_excluded_and_reported(tmp_path):
    source_plain = build_source(tmp_path, subdir="plain")
    source_future = build_source(tmp_path, subdir="future", include_future_bars=2)
    plain = build_frozen_dataset(**build_args(source_plain, tmp_path / "plain-frozen"))
    future = build_frozen_dataset(**build_args(source_future, tmp_path / "future-frozen"))

    max_bar = max(row["date"] for row in future.read_table("bars_raw").to_pylist())
    max_adj = max(row["date"] for row in future.read_table("adjust_factors").to_pylist())
    assert max_bar <= dt.date(2020, 3, 31)
    assert max_adj <= dt.date(2020, 3, 31)
    excluded = [issue for issue in future.manifest["checks"]["warnings"] if issue["code"] == "future_rows_excluded"]
    assert excluded
    assert excluded[0]["details"]["bars"] == 6
    assert excluded[0]["details"]["adjust_factors"] == 6
    # The frozen scientific content is identical; only the recorded source differs.
    assert {name: info["sha256"] for name, info in plain.manifest["tables"].items()} == {
        name: info["sha256"] for name, info in future.manifest["tables"].items()
    }


def _expect_build_error(tmp_path, source, code: str, **overrides):
    out = tmp_path / f"invalid-{code}"
    with pytest.raises(FreezeIntegrityError) as excinfo:
        build_frozen_dataset(**build_args(source, out, **overrides))
    assert code in issue_codes(excinfo.value), excinfo.value.issues
    assert not out.exists()
    return excinfo.value


def test_counterexample_duplicate_events_are_rejected(tmp_path):
    rows = default_weekly_events()
    source = build_source(tmp_path, subdir="dup-event", weekly_rows=[*rows, dict(rows[0])])
    _expect_build_error(tmp_path, source, "duplicate_event")


def test_counterexample_duplicate_bar_rows_are_rejected(tmp_path):
    source = build_source(tmp_path, subdir="dup-bar")
    connection = sqlite3.connect(source["snapshot"])
    try:
        row = connection.execute("select * from bar where code='AAA' order by date limit 1").fetchone()
        _rebuild_table_without_primary_key(
            source["snapshot"],
            "bar",
            "code,date,open,high,low,close,volume,amount,source",
        )
        connection.execute("insert into bar values (?,?,?,?,?,?,?,?,?)", row)
        connection.commit()
    finally:
        connection.close()
    _expect_build_error(tmp_path, source, "duplicate_bar")


def test_counterexample_duplicate_adjust_and_calendar_rows_are_rejected(tmp_path):
    source = build_source(tmp_path, subdir="dup-adjust")
    connection = sqlite3.connect(source["snapshot"])
    try:
        row = connection.execute("select * from adjust_factor where code='AAA' order by date limit 1").fetchone()
        _rebuild_table_without_primary_key(
            source["snapshot"],
            "adjust_factor",
            "code,date,split_factor,adj_close,adj_open,adj_high,adj_low,total_return_factor,method",
        )
        connection.execute("insert into adjust_factor values (?,?,?,?,?,?,?,?,?)", row)
        connection.commit()
    finally:
        connection.close()
    _expect_build_error(tmp_path, source, "duplicate_adjust_factor")

    source2 = build_source(tmp_path, subdir="dup-calendar")
    _rebuild_table_without_primary_key(source2["snapshot"], "calendar", "date,is_open,source")
    connection = sqlite3.connect(source2["snapshot"])
    try:
        connection.execute("insert into calendar values ('2020-01-02',1,'synthetic')")
        connection.commit()
    finally:
        connection.close()
    _expect_build_error(tmp_path, source2, "duplicate_calendar_date")


def test_counterexample_missing_time_misaligned_and_nonfinite_rows_are_rejected(tmp_path):
    # Orphan adjust record (time misalignment with raw bars).
    source = build_source(tmp_path, subdir="orphan")
    connection = sqlite3.connect(source["snapshot"])
    try:
        connection.execute("insert into adjust_factor values ('AAA','2020-02-01',1,1,1,1,1,1,'synthetic')")
        connection.commit()
    finally:
        connection.close()
    _expect_build_error(tmp_path, source, "orphan_adjust_factor")

    # Decision day must be an open calendar day.
    rows = default_weekly_events()
    rows[1] = dict(rows[1], first_decision_date="2020-01-04", last_decision_date="2020-01-04")
    source = build_source(tmp_path, subdir="non-open", weekly_rows=rows)
    _expect_build_error(tmp_path, source, "decision_date_not_open")

    # allowed_any must agree with allowed_dates.
    rows = default_weekly_events()
    rows[2] = dict(rows[2], allowed_any="True", allowed_dates="")
    source = build_source(tmp_path, subdir="inconsistent", weekly_rows=rows)
    _expect_build_error(tmp_path, source, "event_allowed_inconsistent")

    # allowed_date before first_decision_date.
    rows = default_weekly_events()
    rows[2] = dict(rows[2], allowed_dates="2019-12-31|2020-01-08", last_decision_date="2020-01-08")
    source = build_source(tmp_path, subdir="allowed-order", weekly_rows=rows)
    _expect_build_error(tmp_path, source, "allowed_date_before_first_decision")

    # Missing required value in event CSV.
    rows = default_weekly_events()
    rows[0] = dict(rows[0], first_decision_date="")
    source = build_source(tmp_path, subdir="missing-field", weekly_rows=rows)
    _expect_build_error(tmp_path, source, "missing_required_field")

    # Non-finite price in raw bars.
    source = build_source(tmp_path, subdir="nonfinite")
    connection = sqlite3.connect(source["snapshot"])
    try:
        connection.execute("update bar set close=? where code='AAA' and date='2020-01-03'", (float("inf"),))
        connection.commit()
    finally:
        connection.close()
    _expect_build_error(tmp_path, source, "non_finite_price")

    # Universe eligibility before listing is rejected.
    source = build_source(tmp_path, subdir="universe")
    connection = sqlite3.connect(source["snapshot"])
    try:
        connection.execute("update universe set eligible_from='2019-12-01' where code='BBB'")
        connection.commit()
    finally:
        connection.close()
    _expect_build_error(tmp_path, source, "universe_eligible_before_first_bar")


def test_counterexample_calendar_file_mismatch_is_rejected(tmp_path):
    source = build_source(tmp_path, subdir="cal-mismatch")
    with source["calendar_file"].open("a", encoding="utf-8") as handle:
        handle.write("2020-04-01\n")
    _expect_build_error(tmp_path, source, "calendar_file_mismatch")


def test_immutability_refuses_overwrite_and_detects_tampering(tmp_path):
    source = build_source(tmp_path, subdir="immutable")
    out = tmp_path / "frozen"
    dataset = build_frozen_dataset(**build_args(source, out))
    with pytest.raises(FreezeImmutabilityError):
        build_frozen_dataset(**build_args(source, out))

    # Copy and tamper one table byte.
    tampered = tmp_path / "tampered"
    shutil.copytree(out, tampered)
    _make_writable(tampered)
    target = tampered / dataset.manifest["tables"]["bars_raw"]["file"]
    data = bytearray(target.read_bytes())
    data[-1] ^= 0x01
    target.write_bytes(bytes(data))
    report = verify_frozen_dataset(tampered)
    assert report["ok"] is False
    assert any(item["code"] == "table_hash_mismatch" for item in report["errors"])
    with pytest.raises(FreezeIntegrityError):
        open_frozen_dataset(tampered)

    # Tamper manifest bytes.
    forged = tmp_path / "forged"
    shutil.copytree(out, forged)
    _make_writable(forged)
    manifest_path = forged / "manifest.json"
    manifest_path.write_text(manifest_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    report = verify_frozen_dataset(forged)
    assert report["ok"] is False
    assert any(item["code"] == "manifest_hash_mismatch" for item in report["errors"])
    with pytest.raises(FreezeIntegrityError):
        open_frozen_dataset(forged)

    # Missing table file.
    missing = tmp_path / "missing"
    shutil.copytree(out, missing)
    _make_writable(missing)
    (missing / dataset.manifest["tables"]["events"]["file"]).unlink()
    report = verify_frozen_dataset(missing)
    assert report["ok"] is False
    assert any(item["code"] == "missing_table_file" for item in report["errors"])


def test_duckdb_connection_is_readonly_over_frozen_views(tmp_path):
    source = build_source(tmp_path, subdir="duckdb")
    dataset = build_frozen_dataset(**build_args(source, tmp_path / "frozen"))
    before = {name: item["sha256"] for name, item in dataset.manifest["tables"].items()}
    with dataset.connect() as connection:
        count = connection.execute("select count(*) from bars_raw").fetchone()[0]
        assert count == dataset.read_table("bars_raw").num_rows
        with pytest.raises(duckdb.Error):
            connection.execute("insert into bars_raw values ('X','2020-01-02',1,1,1,1,1,1,'x',now())")
        with pytest.raises(duckdb.Error):
            connection.execute("delete from events")
    after = {name: sha256_file(dataset.path / item["file"]) for name, item in dataset.manifest["tables"].items()}
    assert before == after


def test_experiment_snapshot_and_failure_audit_are_immutable(tmp_path):
    source = build_source(tmp_path, subdir="experiment")
    dataset = build_frozen_dataset(**build_args(source, tmp_path / "frozen"))
    store = ExperimentStore(tmp_path / "experiments")
    artifact = tmp_path / "report.txt"
    artifact.write_text("synthetic reconciliation report\n", encoding="utf-8")
    results = [
        {
            "record_type": "fill",
            "code": "AAA",
            "trade_date": dt.date(2020, 1, 3),
            "shares": 100,
            "net": 0.01,
            "visible_at": dt.datetime(2020, 1, 3, 7, 0, tzinfo=UTC),
        },
        {
            "record_type": "return",
            "code": "AAA",
            "trade_date": dt.date(2020, 1, 30),
            "net": 0.012,
            "visible_at": dt.datetime(2020, 1, 30, 7, 0, tzinfo=UTC),
        },
    ]
    success = store.record(
        experiment_id="exp-success",
        name="c3-reconciliation",
        dataset=dataset,
        status="succeeded",
        command=["python", "-m", "qp.research.validation", "--case", "c3"],
        parameters={"horizon": 20},
        code_version={"commit": "deadbeef", "lock": "synthetic"},
        results=results,
        artifacts={"report.txt": artifact},
        as_of="2020-03-31T07:00:00Z",
    )
    assert success["experiment_id"] == "exp-success"
    assert success["dataset_id"] == dataset.manifest["dataset_id"]
    assert success["dataset_manifest_sha256"] == dataset.manifest_sha256
    assert success["results_rows"] == 2
    assert success["results"]["sha256"] == sha256_file(Path(success["path"]) / "results.parquet")
    copied_artifact = Path(success["path"]) / "artifacts" / "report.txt"
    assert copied_artifact.read_text(encoding="utf-8") == artifact.read_text(encoding="utf-8")
    stored_results = pq.read_table(Path(success["path"]) / "results.parquet").to_pylist()
    assert [row["record_type"] for row in stored_results] == ["fill", "return"]

    with pytest.raises(FreezeImmutabilityError):
        store.record(
            experiment_id="exp-success",
            name="overwrite-attempt",
            dataset=dataset,
            status="succeeded",
            command=["true"],
            parameters={},
            code_version={},
        )

    failed = store.record(
        experiment_id="exp-failed",
        name="c13-reconciliation",
        dataset=dataset,
        status="failed",
        command=["python", "-m", "qp.research.validation", "--case", "c13"],
        parameters={"rebalance": 20},
        code_version={"commit": "deadbeef"},
        error="field mismatch: top_minus_broad",
    )
    assert failed["status"] == "failed"
    assert failed["error"] == "field mismatch: top_minus_broad"

    experiments = store.list_experiments()
    assert [item["experiment_id"] for item in experiments] == ["exp-success", "exp-failed"]
    failures = store.list_failures()
    assert [item["experiment_id"] for item in failures] == ["exp-failed"]
    assert failures[0]["status"] == "failed"
    assert failures[0]["input_hashes"]["bars_raw"] == dataset.manifest["tables"]["bars_raw"]["sha256"]
    assert store.verify_experiment("exp-success")["ok"] is True
    assert store.verify_experiment("exp-failed")["ok"] is True
    audit_lines = [
        json.loads(line)
        for line in (store.root / "audit.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert [line["status"] for line in audit_lines] == ["succeeded", "failed"]
    assert all(line["experiment_id"] for line in audit_lines)

    # Tampered experiment results are detected.
    exp_dir = Path(success["path"])
    _make_writable(exp_dir)
    results_path = exp_dir / "results.parquet"
    results_path.write_bytes(results_path.read_bytes() + b"tamper")
    report = store.verify_experiment("exp-success")
    assert report["ok"] is False
    assert any(item["code"] == "experiment_file_hash_mismatch" for item in report["errors"])


def test_missing_event_source_columns_are_rejected(tmp_path):
    source = build_source(tmp_path, subdir="bad-columns")
    write_events_csv(
        source["weekly_events"],
        [{"code": "AAA"}],
        [column for column in WEEKLY_COLUMNS if column != "first_decision_date"],
    )
    out = tmp_path / "bad-columns-frozen"
    with pytest.raises(Exception) as excinfo:
        build_frozen_dataset(**build_args(source, out))
    assert not out.exists()
    assert "first_decision_date" in str(excinfo.value) or excinfo.value.issues

    # Daily file keeps its own schema and is accepted on its own.
    source2 = build_source(tmp_path, subdir="daily-only")
    dataset = build_frozen_dataset(**build_args(source2, tmp_path / "daily-only-frozen", weekly_events=None))
    events = dataset.read_table("events").to_pylist()
    assert {row["event_set"] for row in events} == {"daily_macd"}
    daily = {row["event_id"]: row for row in events}
    assert daily["daily_macd:510300:2020-01-02"]["allowed_any"] is True
    assert daily["daily_macd:AAA:2020-01-03"]["allowed_first"] is False
    decisions = dataset.read_table("decisions").to_pylist()
    assert any(row["event_id"] == "daily_macd:510300:2020-01-02" and row["is_allowed"] is True for row in decisions)
    assert any(row["event_id"] == "daily_macd:AAA:2020-01-03" and row["is_allowed"] is False for row in decisions)
    assert len(daily) == len(default_daily_events())
