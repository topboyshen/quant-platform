"""Continuous Python-vs-DuckDB dual-engine natural reconciliation tests."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dual_engine_provenance_support import make_provenance  # noqa: E402
from _research_validation_support import build_c13_dataset  # noqa: E402

from qp.research.dualengine import (  # noqa: E402
    OBSERVATION_FORMAT,
    OBSERVATION_SCHEMA_VERSION,
    REQUIRED_NATURAL_DAYS,
    DualEngineInputError,
    ExplicitCalendar,
    ObservationConflictError,
    ObservationStore,
    calendar_from_dataset,
    engine_fingerprint,
    evaluate_window,
    run_observation,
    verify_observations,
)
from qp.research.freeze import ExperimentStore, open_frozen_dataset  # noqa: E402
from qp.research.validation.common import ValidationError  # noqa: E402

CST = ZoneInfo("Asia/Shanghai")
DAY = dt.date(2020, 3, 31)


class FakeDataset:
    def __init__(self, day: dt.date, *, start: dt.date = dt.date(2020, 1, 2)) -> None:
        payload = f"dataset:{start}:{day}".encode()
        digest = hashlib.sha256(payload).hexdigest()
        self.manifest = {
            "dataset_id": f"synthetic-{day.isoformat()}-{digest[:12]}",
            "content_sha256": digest,
            "tables": {},
            "parameters": {"research_window": {"start": start.isoformat(), "end": day.isoformat()}},
        }
        self.manifest_sha256 = hashlib.sha256(b"manifest:" + payload).hexdigest()
        self.path = Path(f"/virtual/frozen/{day.isoformat()}")


def _summary(accepted: bool = True, *, n_unexplained: int | None = None) -> dict:
    unexplained = 0 if accepted else (1 if n_unexplained is None else n_unexplained)
    return {
        "n_keys": 0,
        "n_matched_keys": 0,
        "n_diff_keys": 0,
        "difference_count": 0 if accepted else 1,
        "n_explained": 0,
        "n_unexplained": unexplained,
        "field_diff_counts": {},
        "diff_type_counts": {} if accepted else {"status": 0},
        "integrity_errors": [],
        "accepted": accepted,
    }


def _report(case: str, dataset: FakeDataset, day: dt.date, accepted: bool = True) -> dict:
    return {
        "case": case,
        "report_schema_version": "1.0",
        "dataset": {
            "dataset_id": dataset.manifest["dataset_id"],
            "content_sha256": dataset.manifest["content_sha256"],
            "manifest_sha256": dataset.manifest_sha256,
            "path": str(dataset.path),
            "research_window": dataset.manifest["parameters"]["research_window"],
            "tables": {},
        },
        "parameters": {},
        "engines": {},
        "events": [],
        "differences": [],
        "explained_differences": [],
        "summary": _summary(accepted),
        "minimal_failure_sample": None,
    }


def write_observation(
    root: Path,
    day: dt.date,
    *,
    trigger: str = "natural",
    record_status: str = "accepted",
    executed_at: dt.datetime | None = None,
    engine: dict | None = None,
    dataset_start: dt.date = dt.date(2020, 1, 2),
    c3_accepted: bool | None = None,
    c13_accepted: bool | None = None,
    missing_c3: bool = False,
    experiment_id: str | None = None,
    tamper_after_report_hash: bool = False,
) -> dict:
    dataset = FakeDataset(day, start=dataset_start)
    accepted = record_status == "accepted"
    c3_ok = accepted if c3_accepted is None else c3_accepted
    c13_ok = accepted if c13_accepted is None else c13_accepted
    engine = engine or engine_fingerprint()
    executed = executed_at or dt.datetime.combine(day, dt.time(18, 30, 30), tzinfo=CST)
    provenance = make_provenance(day) if trigger == "natural" else None
    if trigger == "natural":
        try:
            ObservationStore(root).claim_natural_day(
                day,
                claimed_at=executed,
                schedule_provenance=provenance,
            )
        except ObservationConflictError:
            pass
    store = ExperimentStore(root)
    tmp = (
        root.parent
        / f"tmp-reports-{day.isoformat()}-{os.getpid()}-{id(engine)}-{trigger}-{record_status}-{dataset_start}"
    )
    tmp.mkdir(parents=True, exist_ok=True)
    artifacts: dict[str, Path] = {}
    reports: dict[str, dict | None] = {"c3": None, "c13": None}
    for key, case, ok, missing in (
        ("c3", "c3_t20", c3_ok, missing_c3),
        ("c13", "c13_same_pool", c13_ok, False),
    ):
        if missing:
            continue
        report = _report(case, dataset, day, accepted=ok)
        name = f"{key}_report.json"
        path = tmp / name
        path.write_text(json.dumps(report, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        raw = path.read_bytes()
        payload = report["summary"]
        reports[key] = {
            "artifact": name,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "bytes": len(raw),
            "case": case,
            "accepted": ok,
            "summary": payload,
        }
        artifacts[name] = path
        if tamper_after_report_hash and key == "c3":
            reports[key]["sha256"] = "0" * 64
    errors = [] if accepted else ["c3: synthetic unexplained mismatch"]
    parameters = {
        "observation_format": OBSERVATION_FORMAT,
        "observation_schema_version": OBSERVATION_SCHEMA_VERSION,
        "observed_on": day.isoformat(),
        "trigger": trigger,
        "natural": trigger == "natural",
        "executed_at": executed.isoformat(),
        "dataset": {
            "dataset_id": dataset.manifest["dataset_id"],
            "content_sha256": dataset.manifest["content_sha256"],
            "manifest_sha256": dataset.manifest_sha256,
            "path": str(dataset.path),
            "research_window": {"start": dataset_start.isoformat(), "end": day.isoformat()},
        },
        "engine": engine,
        "status": record_status,
        "errors": errors,
        "reports": reports,
        "schedule_provenance": provenance,
    }
    return store.record(
        experiment_id=experiment_id,
        name="dual-engine-c3-c13-reconciliation",
        dataset=dataset,
        status="succeeded" if accepted else "failed",
        command=["test"],
        parameters=parameters,
        code_version=engine,
        artifacts=artifacts,
        error=None if accepted else "reconciliation failed: synthetic",
    )


def _calendar(days: list[dt.date] | None = None, *, closed: list[dt.date] | None = None) -> ExplicitCalendar:
    open_days = days or [dt.date(2020, 3, 16) + dt.timedelta(days=i) for i in range(10)]
    rows = {day: True for day in open_days}
    for day in closed or []:
        rows[day] = False
    return ExplicitCalendar(rows, origin="test")


def _ten_days() -> list[dt.date]:
    return [dt.date(2020, 3, 16) + dt.timedelta(days=i) for i in range(10)]


def test_runner_writes_accepted_observation_with_real_engines(tmp_path):
    fixture = build_c13_dataset(tmp_path, subdir="real")
    dataset = open_frozen_dataset(fixture["out_dir"])
    observed_on = dt.date.fromisoformat(dataset.manifest["parameters"]["research_window"]["end"])
    root = tmp_path / "observations"
    now = dt.datetime.combine(observed_on, dt.time(18, 30, 30), tzinfo=CST)
    recorded = run_observation(
        dataset,
        root=root,
        trigger="natural",
        calendar=calendar_from_dataset(dataset),
        now=now,
        schedule_provenance=make_provenance(observed_on),
    )
    params = recorded["parameters"]
    assert recorded["status"] == "succeeded"
    assert params["observation_format"] == OBSERVATION_FORMAT
    assert params["observation_schema_version"] == OBSERVATION_SCHEMA_VERSION
    assert params["observed_on"] == observed_on.isoformat()
    assert params["trigger"] == "natural" and params["natural"] is True
    assert params["status"] == "accepted"
    assert params["reports"]["c3"]["accepted"] is True
    assert params["reports"]["c13"]["accepted"] is True
    assert params["reports"]["c3"]["summary"]["n_unexplained"] == 0
    assert params["reports"]["c13"]["summary"]["integrity_errors"] == []
    assert params["dataset"]["research_window"]["end"] == observed_on.isoformat()
    assert params["engine"]["fingerprint_sha256"] == params["engine"]["fingerprint_sha256"]
    report_dir = Path(recorded["path"]) / "artifacts"
    assert (report_dir / "c3_report.json").is_file()
    assert (report_dir / "c13_report.json").is_file()
    assert oct((report_dir / "c3_report.json").stat().st_mode & 0o777) == "0o444"
    verified = verify_observations(root)
    assert verified["ok"] is True and verified["count"] == 1
    window = evaluate_window(root, calendar=_calendar([observed_on]), start=observed_on, as_of=observed_on)
    assert window["status"] == "pending"
    assert window["complete"] is False
    assert window["required_days"] == REQUIRED_NATURAL_DAYS == 10
    assert window["observed_days"] == 1
    assert window["trading_days_elapsed"] == 1


def test_runner_natural_gate_rejects_before_close_next_day_unknown_and_duplicate(tmp_path):
    fixture = build_c13_dataset(tmp_path, subdir="real-gate")
    dataset = open_frozen_dataset(fixture["out_dir"])
    observed_on = dt.date.fromisoformat(dataset.manifest["parameters"]["research_window"]["end"])
    root = tmp_path / "observations"
    cal = calendar_from_dataset(dataset)
    for bad_now in (
        dt.datetime.combine(observed_on, dt.time(14, 59, 59), tzinfo=CST),
        dt.datetime.combine(observed_on + dt.timedelta(days=1), dt.time(16, 0), tzinfo=CST),
    ):
        with pytest.raises(DualEngineInputError):
            run_observation(dataset, root=root, trigger="natural", calendar=cal, now=bad_now)
    assert not (root / "experiments").exists()
    assert not (root / "natural_claims").exists()

    # Unknown calendar weekday (explicit rows exist but observed_on row is missing).
    unknown_cal = ExplicitCalendar({observed_on - dt.timedelta(days=1): True}, origin="test")
    with pytest.raises(DualEngineInputError):
        run_observation(
            dataset,
            root=root,
            trigger="manual",
            calendar=unknown_cal,
            now=dt.datetime.combine(observed_on, dt.time(16, 0), tzinfo=CST),
        )
    # Wrong observed day relative to frozen dataset research window.
    with pytest.raises(DualEngineInputError):
        run_observation(
            dataset,
            root=root,
            trigger="manual",
            observed_on=observed_on - dt.timedelta(days=1),
            calendar=cal,
        )
    with pytest.raises(DualEngineInputError):
        run_observation(dataset, root=root, trigger="backfill", calendar=cal)

    ok_now = dt.datetime.combine(observed_on, dt.time(18, 30, 30), tzinfo=CST)
    provenance = make_provenance(observed_on)
    first = run_observation(
        dataset,
        root=root,
        trigger="natural",
        calendar=cal,
        now=ok_now,
        schedule_provenance=provenance,
    )
    assert first["parameters"]["status"] == "accepted"
    with pytest.raises(ObservationConflictError):
        run_observation(
            dataset,
            root=root,
            trigger="natural",
            calendar=cal,
            now=ok_now,
            schedule_provenance=provenance,
        )
    assert verify_observations(root)["count"] == 1
    # Manual observation is allowed on the same day but is not natural evidence.
    manual = run_observation(dataset, root=root, trigger="manual", calendar=cal, now=ok_now)
    assert manual["parameters"]["trigger"] == "manual"
    assert verify_observations(root)["count"] == 2
    window = evaluate_window(root, calendar=_calendar([observed_on]), start=observed_on, as_of=observed_on)
    assert window["status"] == "pending" and window["observed_days"] == 1
    assert window["manual_records_ignored"] == 1


def test_failed_reconciliation_is_archived_and_blocks_window(tmp_path, monkeypatch):
    fixture = build_c13_dataset(tmp_path, subdir="real-fail")
    dataset = open_frozen_dataset(fixture["out_dir"])
    observed_on = dt.date.fromisoformat(dataset.manifest["parameters"]["research_window"]["end"])
    root = tmp_path / "observations"
    cal = calendar_from_dataset(dataset)

    def boom(_dataset):
        raise ValidationError("synthetic engine failure")

    monkeypatch.setattr("qp.research.dualengine.runner.run_c3_reconciliation", boom)
    now = dt.datetime.combine(observed_on, dt.time(18, 30, 30), tzinfo=CST)
    failed = run_observation(
        dataset,
        root=root,
        trigger="natural",
        calendar=cal,
        now=now,
        schedule_provenance=make_provenance(observed_on),
    )
    assert failed["status"] == "failed"
    params = failed["parameters"]
    assert params["status"] == "failed"
    assert params["reports"]["c3"] is None
    assert params["reports"]["c13"]["accepted"] is True
    assert any("synthetic engine failure" in item for item in params["errors"])
    assert "synthetic engine failure" in (failed["error"] or "")
    verified = verify_observations(root)
    assert verified["ok"] is True and verified["count"] == 1
    window = evaluate_window(root, calendar=_calendar([observed_on]), start=observed_on, as_of=observed_on)
    assert window["status"] == "failed"
    assert window["complete"] is False
    assert window["observed_days"] == 0
    assert window["failed_days"][0]["date"] == observed_on.isoformat()
    assert "observation_failed" in window["failed_days"][0]["errors"]


def test_verify_and_window_detect_report_tampering(tmp_path):
    root = tmp_path / "observations"
    day = dt.date(2020, 3, 16)
    recorded = write_observation(root, day)
    assert verify_observations(root)["ok"] is True
    report_path = Path(recorded["path"]) / "artifacts" / "c3_report.json"
    os.chmod(report_path.parent, 0o755)
    os.chmod(report_path, 0o644)
    report_path.write_text(report_path.read_text(encoding="utf-8") + " ", encoding="utf-8")
    verified = verify_observations(root)
    assert verified["ok"] is False
    assert any(
        "hash" in item["message"].lower() or "file" in item["message"].lower()
        for item in verified["records"][0]["errors"]
    )
    window = evaluate_window(root, calendar=_calendar([day]), start=day, as_of=day)
    assert window["status"] == "failed"
    assert "invalid_observation" in window["failed_days"][0]["errors"]


def test_window_complete_requires_ten_consecutive_valid_natural_days(tmp_path):
    days = _ten_days()
    root = tmp_path / "observations"
    for day in days:
        write_observation(root, day)
    verified = verify_observations(root)
    assert verified["ok"] is True and verified["count"] == 10
    cal = _calendar(days)
    window = evaluate_window(root, calendar=cal, start=days[0], as_of=days[-1])
    assert window["status"] == "complete"
    assert window["complete"] is True
    assert window["observed_days"] == 10
    assert window["required_days"] == 10
    assert window["missing_days"] == []
    assert window["failed_days"] == []
    assert window["window_start"] == days[0].isoformat()
    assert window["window_end"] == days[-1].isoformat()
    assert window["as_of"] == days[-1].isoformat()
    assert window["engine_fingerprint_sha256"] == engine_fingerprint()["fingerprint_sha256"]

    early = evaluate_window(root, calendar=cal, start=days[0], as_of=days[2])
    assert early["status"] == "pending" and early["observed_days"] == 3
    assert early["trading_days_elapsed"] == 3


def test_window_reports_missing_manual_and_failed_days(tmp_path):
    days = _ten_days()
    # Missing one natural day -> failed, not complete.
    root = tmp_path / "missing"
    for day in days:
        if day != days[4]:
            write_observation(root, day)
    window = evaluate_window(root, calendar=_calendar(days), start=days[0], as_of=days[-1])
    assert window["status"] == "failed"
    assert window["complete"] is False
    assert window["observed_days"] == 9
    assert window["missing_days"] == [days[4].isoformat()]

    # Manual observation does not substitute for a natural day.
    root_manual = tmp_path / "manual"
    for day in days:
        write_observation(root_manual, day, trigger="manual" if day == days[4] else "natural")
    manual_window = evaluate_window(root_manual, calendar=_calendar(days), start=days[0], as_of=days[-1])
    assert manual_window["status"] == "failed"
    assert manual_window["observed_days"] == 9
    assert manual_window["missing_days"] == [days[4].isoformat()]
    assert manual_window["manual_records_ignored"] == 1

    # Failed/unaccepted natural record fails the day.
    root_failed = tmp_path / "failed"
    for day in days:
        write_observation(root_failed, day, record_status="failed" if day == days[4] else "accepted")
    failed_window = evaluate_window(root_failed, calendar=_calendar(days), start=days[0], as_of=days[-1])
    assert failed_window["status"] == "failed"
    assert failed_window["observed_days"] == 9
    assert failed_window["failed_days"][0]["date"] == days[4].isoformat()
    assert "observation_failed" in failed_window["failed_days"][0]["errors"]


def test_window_rejects_duplicates_engine_drift_dataset_window_clock_and_calendar_holes(tmp_path):
    days = _ten_days()
    # Duplicate natural observation on the same date.
    root = tmp_path / "duplicate"
    for day in days:
        write_observation(root, day)
    write_observation(root, days[4], experiment_id="exp-duplicate-extra")
    window = evaluate_window(root, calendar=_calendar(days), start=days[0], as_of=days[-1])
    assert window["status"] == "failed"
    assert window["observed_days"] == 9
    item = next(row for row in window["failed_days"] if row["date"] == days[4].isoformat())
    assert "duplicate_natural_record" in item["errors"]

    # Mixed engine fingerprints invalidate continuous evidence.
    from qp.research.dualengine.common import canonical_json_bytes

    alt_engine = {"return_convention": "other", "modules": {"engine.py": "f" * 64}, "legacy_engines": {}}
    alt_engine["fingerprint_sha256"] = hashlib.sha256(canonical_json_bytes(alt_engine)).hexdigest()
    root_engine = tmp_path / "engine"
    for day in days:
        write_observation(root_engine, day, engine=engine_fingerprint() if day != days[5] else alt_engine)
    mixed = evaluate_window(root_engine, calendar=_calendar(days), start=days[0], as_of=days[-1])
    assert mixed["status"] == "failed"
    item = next(row for row in mixed["failed_days"] if row["date"] == days[5].isoformat())
    assert "engine_version_changed" in item["errors"]

    # Dataset research-window start drift invalidates comparability.
    root_dataset = tmp_path / "dataset"
    for day in days:
        write_observation(
            root_dataset, day, dataset_start=dt.date(2020, 1, 2) if day != days[5] else dt.date(2020, 1, 3)
        )
    drift = evaluate_window(root_dataset, calendar=_calendar(days), start=days[0], as_of=days[-1])
    assert drift["status"] == "failed"
    item = next(row for row in drift["failed_days"] if row["date"] == days[5].isoformat())
    assert "dataset_window_changed" in item["errors"]

    # Natural record stamped before market close is rejected.
    root_clock = tmp_path / "clock"
    for day in days:
        executed = dt.datetime.combine(day, dt.time(14, 59), tzinfo=CST) if day == days[5] else None
        write_observation(root_clock, day, executed_at=executed)
    clock = evaluate_window(root_clock, calendar=_calendar(days), start=days[0], as_of=days[-1])
    assert clock["status"] == "failed"
    item = next(row for row in clock["failed_days"] if row["date"] == days[5].isoformat())
    assert "natural_after_close_required" in item["errors"]

    # Missing weekday calendar row blocks completion with calendar_unknown.
    hole = ExplicitCalendar({day: True for day in days if day != days[3]}, origin="test")
    hole_window = evaluate_window(root, calendar=hole, start=days[0], as_of=days[-1])
    assert hole_window["status"] == "failed"
    assert hole_window["complete"] is False
    assert any("calendar_unknown" in row["code"] for row in hole_window["errors"])
    assert hole_window["calendar_unknown"][0]["date"] == days[3].isoformat()


def test_natural_claim_without_record_and_verify_is_structural(tmp_path):
    root = tmp_path / "claims"
    days = _ten_days()
    for day in days:
        if day != days[6]:
            write_observation(root, day)
    store = ObservationStore(root)
    store.claim_natural_day(
        days[6],
        claimed_at=dt.datetime.combine(days[6], dt.time(16, 0), tzinfo=CST),
    )
    window = evaluate_window(root, calendar=_calendar(days), start=days[0], as_of=days[-1])
    assert window["status"] == "failed"
    assert window["missing_days"] == []
    item = next(row for row in window["failed_days"] if row["date"] == days[6].isoformat())
    assert "natural_claim_without_record" in item["errors"]
    verified = verify_observations(root)
    assert verified["ok"] is False
    assert any(item["code"] == "natural_claim_without_record" for item in verified["errors"])


def test_missing_natural_claim_is_rejected(tmp_path):
    root = tmp_path / "missing-claim"
    day = dt.date(2020, 3, 16)
    write_observation(root, day)
    claim = root / "natural_claims" / f"{day.isoformat()}.json"
    os.chmod(claim.parent, 0o755)
    os.chmod(claim, 0o644)
    claim.unlink()
    verified = verify_observations(root)
    assert verified["ok"] is False
    assert any(item["code"] == "natural_claim_missing" for item in verified["records"][0]["errors"])
    window = evaluate_window(root, calendar=_calendar([day]), start=day, as_of=day)
    assert window["status"] == "failed"
    item = window["failed_days"][0]
    assert "natural_claim_missing" in item["errors"]


def test_malformed_or_unhashable_observation_fields_fail_closed_without_crashing(tmp_path):
    root = tmp_path / "malformed"
    day = dt.date(2020, 3, 16)
    recorded = write_observation(root, day)
    exp_dir = Path(recorded["path"])
    os.chmod(exp_dir, 0o755)
    meta_path = exp_dir / "experiment.json"
    os.chmod(meta_path, 0o644)
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["parameters"]["trigger"] = []
    meta["parameters"]["status"] = {}
    raw = (json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    meta_path.write_bytes(raw)
    audit_path = root / "audit.jsonl"
    os.chmod(audit_path, 0o644)
    lines = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for entry in lines:
        if entry.get("experiment_id") == recorded["experiment_id"]:
            entry["record_sha256"] = hashlib.sha256(raw).hexdigest()
    audit_path.write_text("".join(json.dumps(entry, sort_keys=True) + "\n" for entry in lines), encoding="utf-8")
    verified = verify_observations(root)
    assert verified["ok"] is False
    assert verified["records"][0]["ok"] is False
    window = evaluate_window(root, calendar=_calendar([day]), start=day, as_of=day)
    assert window["status"] == "failed"

    bad_audit_root = tmp_path / "bad-audit"
    bad_audit_root.mkdir()
    (bad_audit_root / "audit.jsonl").write_bytes(b"\xff\xfe\n")
    assert verify_observations(bad_audit_root)["ok"] is False
    failed = evaluate_window(bad_audit_root, calendar=_calendar([day]), start=day, as_of=day)
    assert failed["status"] == "failed"
    assert any(item["code"] == "audit_invalid" for item in failed["errors"])


def test_orphan_claim_before_inferred_start_prevents_false_complete(tmp_path):
    days = _ten_days()
    root = tmp_path / "orphan-start"
    for day in days:
        write_observation(root, day)
    orphan = dt.date(2020, 3, 13)
    ObservationStore(root).claim_natural_day(
        orphan,
        claimed_at=dt.datetime.combine(orphan, dt.time(16, 0), tzinfo=CST),
    )
    rows = {orphan: True, **{day: True for day in days}}
    window = evaluate_window(root, calendar=ExplicitCalendar(rows, origin="test"), as_of=days[-1])
    assert window["status"] == "failed"
    assert window["complete"] is False
    assert window["window_start"] == orphan.isoformat()
    assert window["inferred_start"] is True
    assert any(item["code"] == "natural_claim_without_record" for item in window["errors"])
    failed = next(row for row in window["failed_days"] if row["date"] == orphan.isoformat())
    assert "natural_claim_without_record" in failed["errors"]


def test_tampered_manual_record_inside_window_fails_evaluation(tmp_path):
    days = _ten_days()
    root = tmp_path / "tampered-manual"
    for day in days:
        write_observation(root, day)
    manual = write_observation(root, days[4], trigger="manual")
    report_path = Path(manual["path"]) / "artifacts" / "c13_report.json"
    os.chmod(report_path.parent, 0o755)
    os.chmod(report_path, 0o644)
    report_path.write_text(report_path.read_text(encoding="utf-8") + " ", encoding="utf-8")
    assert verify_observations(root)["ok"] is False
    window = evaluate_window(root, calendar=_calendar(days), start=days[0], as_of=days[-1])
    assert window["status"] == "failed"
    assert window["complete"] is False
    assert any(item["code"] == "invalid_observation" for item in window["errors"])
    assert window["observed_days"] == 10


def test_runner_rejects_report_with_accepted_flag_but_unexplained_or_bad_types(tmp_path, monkeypatch):
    fixture = build_c13_dataset(tmp_path, subdir="bad-summary")
    dataset = open_frozen_dataset(fixture["out_dir"])
    observed_on = dt.date.fromisoformat(dataset.manifest["parameters"]["research_window"]["end"])
    real_c3 = __import__("qp.research.dualengine.runner", fromlist=["run_c3_reconciliation"]).run_c3_reconciliation
    base_report = real_c3(dataset)

    def inconsistent(_dataset):
        report = json.loads(json.dumps(base_report))
        report["summary"]["accepted"] = True
        report["summary"]["n_unexplained"] = 1
        return report

    monkeypatch.setattr("qp.research.dualengine.runner.run_c3_reconciliation", inconsistent)
    root = tmp_path / "bad-summary-root"
    recorded = run_observation(
        dataset,
        root=root,
        trigger="manual",
        calendar=calendar_from_dataset(dataset),
        now=dt.datetime.combine(observed_on, dt.time(16, 0), tzinfo=CST),
    )
    assert recorded["status"] == "failed"
    assert recorded["parameters"]["status"] == "failed"
    assert recorded["parameters"]["reports"]["c3"] is None
    assert any("n_unexplained" in item for item in recorded["parameters"]["errors"])
    assert verify_observations(root)["ok"] is True


def test_regular_file_root_and_noncanonical_dates_or_claim_names_fail(tmp_path):
    root_file = tmp_path / "not-a-directory"
    root_file.write_text("x", encoding="utf-8")
    verified = verify_observations(root_file)
    assert verified["ok"] is False
    assert any(item["code"] == "observation_root_invalid" for item in verified["errors"])
    day = dt.date(2020, 3, 16)
    window = evaluate_window(root_file, calendar=_calendar([day]), start=day, as_of=day)
    assert window["status"] == "failed"
    assert any(item["code"] == "observation_root_invalid" for item in window["errors"])

    root = tmp_path / "noncanonical"
    root.mkdir()
    noncanonical = root / "natural_claims"
    noncanonical.mkdir()
    (noncanonical / "20200316.json").write_text(
        json.dumps(
            {
                "format": "qp-research-dual-engine-natural-claim",
                "schema_version": "1.0",
                "observed_on": "2020-03-16",
                "claimed_at": "2020-03-16T16:00:00+08:00",
            }
        ),
        encoding="utf-8",
    )
    assert verify_observations(root)["ok"] is False
    claims, errors = ObservationStore(root).natural_claims()
    assert claims == {}
    assert any(item["code"] == "natural_claim_invalid" for item in errors)
    from qp.research.dualengine.common import parse_date_text

    with pytest.raises(DualEngineInputError):
        parse_date_text("20200316")
