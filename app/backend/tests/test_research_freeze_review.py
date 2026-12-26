"""Independent-review counterexamples for the research freeze layer."""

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

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _research_freeze_support import (  # noqa: E402
    build_args,
    build_source,
    default_weekly_events,
)

from qp.research.freeze import (  # noqa: E402
    ExperimentStore,
    FreezeError,
    FreezeImmutabilityError,
    FreezeIntegrityError,
    build_frozen_dataset,
    open_frozen_dataset,
    verify_frozen_dataset,
)
from qp.research.freeze import schema as freeze_schema  # noqa: E402
from qp.research.freeze.manifest import content_hash  # noqa: E402


def _writable(root: Path) -> None:
    for item in [root, *root.rglob("*")]:
        try:
            os.chmod(item, stat.S_IRWXU)
        except OSError:
            pass


def _rewrite_manifest(root: Path, manifest: dict) -> None:
    manifest["content_sha256"] = content_hash(manifest)
    data = (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    (root / "manifest.json").write_bytes(data)
    (root / "manifest.sha256").write_text(f"{hashlib.sha256(data).hexdigest()}  manifest.json\n", encoding="utf-8")


def test_unknown_table_entry_and_field_definitions_are_rejected(tmp_path):
    source = build_source(tmp_path, subdir="review-manifest")
    out = tmp_path / "frozen"
    dataset = build_frozen_dataset(**build_args(source, out))
    outside = tmp_path / "outside.parquet"
    pq.write_table(pa.table({"secret": [1, 2, 3]}), outside)

    forged = tmp_path / "forged-unknown"
    shutil.copytree(out, forged)
    _writable(forged)
    manifest = json.loads((forged / "manifest.json").read_text())
    manifest["tables"]["evil"] = {
        "file": "../outside.parquet",
        "sha256": hashlib.sha256(outside.read_bytes()).hexdigest(),
        "bytes": outside.stat().st_size,
        "rows": 3,
        "primary_key": ["secret"],
    }
    _rewrite_manifest(forged, manifest)
    report = verify_frozen_dataset(forged)
    assert report["ok"] is False
    codes = {item["code"] for item in report["errors"]}
    assert "unknown_table_entry" in codes
    assert "invalid_table_path" in codes
    with pytest.raises(FreezeIntegrityError):
        open_frozen_dataset(forged)

    # Coherently editing field_definitions must not disable visibility semantics or crash.
    malformed = tmp_path / "malformed-defs"
    shutil.copytree(out, malformed)
    _writable(malformed)
    manifest = json.loads((malformed / "manifest.json").read_text())
    del manifest["field_definitions"]["bars_raw"]["columns"]["visible_at"]
    _rewrite_manifest(malformed, manifest)
    report = verify_frozen_dataset(malformed)
    assert report["ok"] is False
    assert "manifest_field_definitions_mismatch" in {item["code"] for item in report["errors"]}
    with pytest.raises(FreezeIntegrityError):
        open_frozen_dataset(malformed)

    for bad_defs in (None, {}, []):
        broken = tmp_path / f"bad-defs-{type(bad_defs).__name__}-{id(bad_defs)}"
        shutil.copytree(out, broken)
        _writable(broken)
        manifest = json.loads((broken / "manifest.json").read_text())
        manifest["field_definitions"] = bad_defs
        _rewrite_manifest(broken, manifest)
        report = verify_frozen_dataset(broken)
        assert report["ok"] is False
        with pytest.raises(FreezeIntegrityError):
            open_frozen_dataset(broken)

    # Non-object manifest and wrong format/schema version are rejected without assertions.
    non_object = tmp_path / "non-object"
    shutil.copytree(out, non_object)
    _writable(non_object)
    raw = b"[]\n"
    (non_object / "manifest.json").write_bytes(raw)
    (non_object / "manifest.sha256").write_text(f"{hashlib.sha256(raw).hexdigest()}  manifest.json\n", encoding="utf-8")
    report = verify_frozen_dataset(non_object)
    assert report["ok"] is False
    assert "manifest_invalid" in {item["code"] for item in report["errors"]}
    with pytest.raises(FreezeIntegrityError):
        open_frozen_dataset(non_object)

    wrong_version = tmp_path / "wrong-version"
    shutil.copytree(out, wrong_version)
    _writable(wrong_version)
    manifest = json.loads((wrong_version / "manifest.json").read_text())
    manifest["format"] = "not-a-freeze"
    manifest["schema_version"] = "99"
    _rewrite_manifest(wrong_version, manifest)
    report = verify_frozen_dataset(wrong_version)
    assert report["ok"] is False
    codes = {item["code"] for item in report["errors"]}
    assert "manifest_format_mismatch" in codes
    assert "manifest_schema_version_mismatch" in codes
    assert dataset.manifest["format"] == "qp-research-freeze"


def test_future_last_decision_duplicate_allowed_dates_and_invalid_numbers_rejected(tmp_path):
    rows = default_weekly_events()
    rows[0] = dict(
        rows[0],
        allowed_any="True",
        allowed_first="True",
        allowed_dates="2020-01-02|2020-01-02",
        last_decision_date="2020-01-02",
    )
    source = build_source(tmp_path, subdir="dup-allowed", weekly_rows=rows)
    with pytest.raises(FreezeIntegrityError) as excinfo:
        build_frozen_dataset(**build_args(source, tmp_path / "dup-allowed-frozen"))
    assert "duplicate_allowed_date" in {issue.code for issue in excinfo.value.issues}

    rows = default_weekly_events()
    rows[0] = dict(rows[0], last_decision_date="2020-04-15")
    source = build_source(tmp_path, subdir="future-last", weekly_rows=rows)
    with pytest.raises(FreezeIntegrityError) as excinfo:
        build_frozen_dataset(**build_args(source, tmp_path / "future-last-frozen"))
    assert "event_after_research_window" in {issue.code for issue in excinfo.value.issues}

    rows = default_weekly_events()
    rows[0] = dict(rows[0], data_date="2020-01-02GARBAGE")
    source = build_source(tmp_path, subdir="bad-date", weekly_rows=rows)
    with pytest.raises(FreezeIntegrityError) as excinfo:
        build_frozen_dataset(**build_args(source, tmp_path / "bad-date-frozen"))
    assert "invalid_date" in {issue.code for issue in excinfo.value.issues}

    rows = default_weekly_events()
    rows[0] = dict(rows[0], dif="nan", dea="inf")
    source = build_source(tmp_path, subdir="nonfinite-event", weekly_rows=rows)
    with pytest.raises(FreezeIntegrityError) as excinfo:
        build_frozen_dataset(**build_args(source, tmp_path / "nonfinite-event-frozen"))
    assert "non_finite_number" in {issue.code for issue in excinfo.value.issues}

    source = build_source(tmp_path, subdir="bad-quality")
    connection = sqlite3.connect(source["snapshot"])
    try:
        connection.execute("update quality set dividends=3.7 where code='AAA'")
        connection.execute("update quality set bars=? where code='BBB'", (float("inf"),))
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(FreezeIntegrityError) as excinfo:
        build_frozen_dataset(**build_args(source, tmp_path / "bad-quality-frozen"))
    codes = {issue.code for issue in excinfo.value.issues}
    assert "invalid_number" in codes


def test_bar_on_non_open_day_and_universe_unknown_or_future_rejected(tmp_path):
    source = build_source(tmp_path, subdir="non-open-bar")
    connection = sqlite3.connect(source["snapshot"])
    try:
        # Saturday inside the calendar coverage is not an open day.
        connection.execute("insert into bar values ('AAA','2020-01-04',1,1,1,1,1000,1000,'synthetic')")
        connection.execute("insert into adjust_factor values ('AAA','2020-01-04',1,1,1,1,1,1,'synthetic')")
        connection.execute("update instrument set bars=bars+1 where code='AAA'")
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(FreezeIntegrityError) as excinfo:
        build_frozen_dataset(**build_args(source, tmp_path / "non-open-bar-frozen"))
    assert "bar_on_non_open_day" in {issue.code for issue in excinfo.value.issues}

    source = build_source(tmp_path, subdir="bad-universe")
    connection = sqlite3.connect(source["snapshot"])
    try:
        connection.execute("insert into universe values ('2020-03-31','ZZZ',1,'2020-01-02','2020-03-31','2020-01-02')")
        connection.execute("update universe set as_of='2020-04-15' where code='BBB'")
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(FreezeIntegrityError) as excinfo:
        build_frozen_dataset(**build_args(source, tmp_path / "bad-universe-frozen"))
    codes = {issue.code for issue in excinfo.value.issues}
    assert "universe_unknown_code" in codes
    assert "universe_as_of_after_research_window" in codes


def test_duckdb_read_path_blocks_file_operations_and_survives_post_open_tamper(tmp_path):
    import duckdb

    source = build_source(tmp_path, subdir="readonly")
    out = tmp_path / "frozen"
    dataset = build_frozen_dataset(**build_args(source, out))
    original = dataset.read_table("bars_raw")
    with dataset.connect() as connection:
        assert connection.execute("select count(*) from bars_raw").fetchone()[0] == original.num_rows
        with pytest.raises(duckdb.Error):
            connection.execute("drop view bars_raw")
        with pytest.raises(duckdb.Error):
            connection.execute("create or replace view bars_raw as select 1 as x")
        with pytest.raises(duckdb.Error):
            connection.execute(f"copy (select 1 as x) to '{out / 'injected.parquet'}' (format parquet)")
        assert connection.execute("select count(*) from bars_raw").fetchone()[0] == original.num_rows
    assert not (out / "injected.parquet").exists()

    # Post-open tamper is detected by verify; cached verified reads and views stay immutable.
    _writable(out)
    target = out / "tables" / "bars_raw.parquet"
    target.write_bytes(target.read_bytes() + b"tamper")
    assert dataset.read_table("bars_raw").equals(original)
    assert verify_frozen_dataset(out)["ok"] is False
    with dataset.connect() as connection:
        assert connection.execute("select count(*) from bars_raw").fetchone()[0] == original.num_rows
    fresh = tmp_path / "fresh-reopen"
    shutil.copytree(out, fresh)
    _writable(fresh)
    with pytest.raises(FreezeIntegrityError):
        open_frozen_dataset(fresh)


def test_experiment_atomic_failure_cleanup_and_identifier_validation(tmp_path):
    source = build_source(tmp_path, subdir="exp-review")
    dataset = build_frozen_dataset(**build_args(source, tmp_path / "frozen"))
    store = ExperimentStore(tmp_path / "experiments")
    artifact = tmp_path / "report.txt"
    artifact.write_text("ok\n", encoding="utf-8")
    with pytest.raises(FreezeError):
        store.record(
            experiment_id="exp-atomic",
            name="failed-record",
            dataset=dataset,
            status="succeeded",
            command=["true"],
            parameters={},
            code_version={},
            artifacts={"missing.txt": tmp_path / "missing.txt"},
        )
    assert not (store.experiments_dir / "exp-atomic").exists()
    assert not store.audit_path.exists()
    recorded = store.record(
        experiment_id="exp-atomic",
        name="retry-after-failure",
        dataset=dataset,
        status="succeeded",
        command=["true"],
        parameters={},
        code_version={},
        artifacts={"report.txt": artifact},
    )
    assert Path(recorded["path"]).is_dir()
    assert store.verify_experiment("../escape")["ok"] is False
    assert store.verify_experiment("/abs/path")["ok"] is False
    assert store.verify_experiment("../escape")["errors"][0]["code"] == "invalid_experiment_id"
    with pytest.raises(FreezeError):
        store._load_metadata("../escape")

    with pytest.raises(FreezeError):
        store.record(
            experiment_id="exp-fill-no-visible",
            name="fill-visibility",
            dataset=dataset,
            status="succeeded",
            command=["true"],
            parameters={},
            code_version={},
            results=[{"record_type": "fill", "code": "AAA"}],
        )
    assert not (store.experiments_dir / "exp-fill-no-visible").exists()

    with pytest.raises(FreezeImmutabilityError):
        store.record(
            experiment_id="exp-atomic",
            name="overwrite",
            dataset=dataset,
            status="succeeded",
            command=["true"],
            parameters={},
            code_version={},
        )


def test_experiment_rejects_blank_cutoff_without_recording_a_snapshot(tmp_path):
    source = build_source(tmp_path, subdir="empty-cutoff")
    dataset = build_frozen_dataset(**build_args(source, tmp_path / "frozen"))
    store = ExperimentStore(tmp_path / "experiments")
    with pytest.raises(FreezeError, match="as_of must not be blank"):
        store.record(
            experiment_id="empty-cutoff",
            name="check-cutoff",
            dataset=dataset,
            status="succeeded",
            command=["true"],
            parameters={},
            code_version={},
            as_of="  ",
        )
    assert not store.audit_path.exists()
    assert not list(store.experiments_dir.iterdir())


def test_basic_date_string_normalization_uses_market_close_visibility():
    expected = freeze_schema.date_visible_at(dt.date(2020, 1, 2))
    assert freeze_schema.normalize_as_of("20200102") == expected
    assert freeze_schema.normalize_as_of("2020-01-02") == expected
    assert expected == dt.datetime(2020, 1, 2, 7, 0, tzinfo=dt.UTC)
