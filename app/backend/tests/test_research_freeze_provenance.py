"""Universe source provenance survives SQLite → Parquet → statistical checks."""

from __future__ import annotations

import datetime as dt
import sqlite3

import pytest
from _dual_engine_archive_support import observation_writer  # noqa: F401
from _dual_engine_provenance_support import make_provenance
from _research_freeze_support import CODES, build_args, build_source
from _research_validation_support import build_c13_dataset

from qp.research.dualengine import ExplicitCalendar, evaluate_window, run_observation, verify_observations
from qp.research.dualengine.common import canonical_json_bytes, engine_fingerprint, sha256_bytes
from qp.research.freeze import build_frozen_dataset, builder, open_frozen_dataset, schema, source
from qp.research.statistics.runner import _survivorship_audit

DAYS = ("2020-01-02", "2020-01-03", "2020-01-07", "2020-01-08", "2020-02-28", "2020-03-31")


def _history(tmp_path):
    files = build_source(tmp_path)
    with sqlite3.connect(files["snapshot"]) as db:
        for name in ("source", "source_version", "published_at", "available_at", "collected_at", "visible_at"):
            db.execute(f"ALTER TABLE universe ADD COLUMN {name} text")
        db.execute("DELETE FROM universe")
        for day in DAYS:
            for code in CODES:
                db.execute(
                    "INSERT INTO universe VALUES (?,?,1,?,?,?, ?,?,?,?,?,?)",
                    (
                        day,
                        code,
                        DAYS[0],
                        day,
                        DAYS[0],
                        "provider",
                        f"release-{day}",
                        f"{day}T05:00:00Z",
                        f"{day}T13:15:00+08:00",
                        f"{day}T13:30:00+08:00",
                        f"{day}T14:00:00+08:00",
                    ),
                )
    return files


def test_universe_provenance_matches_all_source_rows_and_content_hash(tmp_path):
    files = _history(tmp_path)
    dataset = build_frozen_dataset(**build_args(files, tmp_path / "frozen"))
    handle = open_frozen_dataset(dataset.path)
    archived = handle.read_table("universe").to_pylist()
    with sqlite3.connect(files["snapshot"]) as db:
        db.row_factory = sqlite3.Row
        originals = db.execute("SELECT * FROM universe ORDER BY as_of, code").fetchall()
        db.execute("UPDATE universe SET source_version='new-v' WHERE code='AAA' AND as_of=?", (DAYS[-1],))
    assert len(archived) == len(originals) == 18
    for row, upstream in zip(archived, originals, strict=True):
        assert row["as_of"].isoformat() == upstream["as_of"] and row["code"] == upstream["code"]
        for field in ("source", "source_version", "published_at", "available_at", "collected_at"):
            assert row[field] == upstream[field]
        assert row["source_visible_at"] == upstream["visible_at"]
        assert row["visible_at"] == dt.datetime.fromisoformat(upstream["visible_at"])
    audit = _survivorship_audit(handle)
    assert audit["provenance_complete_rows"] == 18
    assert audit["source_provenance_ok"] and audit["point_in_time_universe_history_available"]
    updated = build_frozen_dataset(**build_args(files, tmp_path / "updated"))
    assert updated.manifest["content_sha256"] != dataset.manifest["content_sha256"]


@pytest.mark.parametrize(
    "field,value,metric",
    [
        ("source", "unknown", "provenance_complete_rows"),
        ("source_version", None, "provenance_complete_rows"),
        ("published_at", "2020-03-31", "provenance_date_only_rows"),
        ("available_at", "2020-03-31T15:01:00+08:00", "provenance_after_close_rows"),
        ("collected_at", "2020-03-31T07:01:00Z", "provenance_after_close_rows"),
        ("visible_at", "2020-03-31T15:04:00+08:00", "visibility_after_close_codes"),
        ("visible_at", "2020-03-31T14:58:00", "missing_visible_at_rows"),
    ],
)
def test_incomplete_or_late_evidence_is_not_promoted(tmp_path, field, value, metric):
    files = _history(tmp_path)
    with sqlite3.connect(files["snapshot"]) as db:
        db.execute(f"UPDATE universe SET {field}=? WHERE code='AAA' AND as_of=?", (value, DAYS[-1]))
    handle = build_frozen_dataset(**build_args(files, tmp_path / "frozen"))
    audit = _survivorship_audit(handle)
    assert audit[metric] == (17 if metric == "provenance_complete_rows" else 1)
    assert not audit["point_in_time_universe_history_available"] and not audit["passed"]
    if field.endswith("_at"):
        assert handle.read_table("universe", as_of=DAYS[-1]).num_rows == 17
        with handle.connect(as_of=DAYS[-1]) as connection:
            assert connection.execute('SELECT count(*) FROM "universe"').fetchone()[0] == 17
        assert handle.read_table("universe").num_rows == 18


def test_legacy_freeze_and_current_freeze_in_one_verified_window(tmp_path, monkeypatch, write_observation):
    days = [dt.date(2020, 3, 30), dt.date(2020, 3, 31)]
    root = tmp_path / "observations"
    calendar = ExplicitCalendar({day: True for day in days})
    # Use the original 1.0 writer contract for the first date only.
    with monkeypatch.context() as old:
        old.setattr(builder, "SCHEMA_VERSION", "1.0")
        old.setattr(builder, "TABLE_SCHEMAS", schema.LEGACY_TABLE_SCHEMAS)
        old.setattr(builder, "field_definitions", lambda: schema.field_definitions(schema.LEGACY_TABLE_SCHEMAS))
        old.setattr(
            builder, "VISIBILITY_POLICY", {k: v for k, v in schema.VISIBILITY_POLICY.items() if k != "universe"}
        )
        old.setattr(source, "_universe_provenance", lambda row, day: {"visible_at": schema.date_visible_at(day)})
        legacy = build_c13_dataset(tmp_path, subdir="legacy", end=days[0])["dataset"]
    current = build_c13_dataset(tmp_path, subdir="current", end=days[1])["dataset"]
    assert legacy.manifest["schema_version"] == "1.0" and current.manifest["schema_version"] == "1.1"
    assert "source" not in legacy.read_table("universe").column_names
    assert all(
        row["source"] is None and row["visible_at"] is None for row in current.read_table("universe").to_pylist()
    )
    for day, dataset in zip(days, [legacy, current], strict=True):
        handle = open_frozen_dataset(dataset.path)
        audit = _survivorship_audit(handle)
        assert not audit["source_provenance_ok"] and audit["provenance_complete_rows"] == 0
        assert not audit["passed"]
        record = run_observation(
            handle,
            root=root,
            calendar=calendar,
            trigger="natural",
            now=dt.datetime.combine(day, dt.time(18, 30, 30), tzinfo=schema.CST),
            schedule_provenance=make_provenance(day),
        )
        assert record["status"] == "succeeded"
    assert verify_observations(root)["ok"]
    window = evaluate_window(root, calendar=calendar, start=days[0], as_of=days[-1])
    assert window["observed_days"] == 2 and window["status"] == "pending" and not window["failed_days"]
    assert open_frozen_dataset(legacy.path).manifest_sha256 == legacy.manifest_sha256

    # Older reports lack five coverage fields. Accept only that exact shape
    # from an identified historical compare.py, in its own observation root.
    old_engine = engine_fingerprint()
    old_engine["modules"]["qp/research/validation/compare.py"] = (
        "b557dc8c672217625269537d519b1a08402dfbfe08a1cfdbe7c261d50df6e3a2"
    )
    old_engine.pop("fingerprint_sha256")
    old_engine["fingerprint_sha256"] = sha256_bytes(canonical_json_bytes(old_engine))
    for issue in ("valid", "wrong-writer", "incomplete-format", "missing", "coordinated-edit"):

        def old_format(key, report, issue=issue):
            for field in (
                "n_expected_keys",
                "n_missing_expected_keys",
                "n_unexpected_keys",
                "coverage_complete",
                "no_events",
            ):
                report["summary"].pop(field)
            if issue == "incomplete-format":
                report["summary"]["coverage_complete"] = True
            elif issue == "missing":
                report["events"].pop()
            elif issue == "coordinated-edit" and key == "c3":
                for side in ("python", "sql"):
                    report["events"][0][side]["code"] = "edited"

        archive = tmp_path / issue
        write_observation(
            archive,
            days[0],
            frozen=legacy,
            mutate=old_format,
            engine=old_engine if issue != "wrong-writer" else engine_fingerprint(),
        )
        window = evaluate_window(archive, calendar=calendar, start=days[0], as_of=days[0])
        if issue == "valid":
            assert window["observed_days"] == 1 and window["status"] == "pending"
        else:
            assert window["observed_days"] == 0 and window["status"] == "failed"
