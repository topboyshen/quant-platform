"""One-shot Python/DuckDB reconciliation and historical archive integrity."""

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

from _dual_engine_archive_support import observation_writer, write_claim  # noqa: E402,F401
from _dual_engine_provenance_support import make_provenance  # noqa: E402
from _research_validation_support import build_c13_dataset  # noqa: E402

from qp.research.dualengine import (  # noqa: E402
    OBSERVATION_FORMAT,
    OBSERVATION_SCHEMA_VERSION,
    DualEngineInputError,
    ExplicitCalendar,
    ObservationStore,
    calendar_from_dataset,
    engine_fingerprint,
    run_observation,
    verify_observations,
)
from qp.research.dualengine.cli import main as dual_cli  # noqa: E402
from qp.research.freeze import open_frozen_dataset  # noqa: E402
from qp.research.validation.common import ValidationError  # noqa: E402

CST = ZoneInfo("Asia/Shanghai")
DAY = dt.date(2020, 3, 31)


def test_runner_writes_accepted_observation_with_real_engines(tmp_path):
    fixture = build_c13_dataset(tmp_path, subdir="real")
    dataset = open_frozen_dataset(fixture["out_dir"])
    observed_on = dt.date.fromisoformat(dataset.manifest["parameters"]["research_window"]["end"])
    root = tmp_path / "observations"
    now = dt.datetime.combine(observed_on, dt.time(9, 0), tzinfo=CST)
    recorded = run_observation(
        dataset,
        root=root,
        trigger="manual",
        calendar=calendar_from_dataset(dataset),
        now=now,
    )
    params = recorded["parameters"]
    assert recorded["status"] == "succeeded"
    assert params["observation_format"] == OBSERVATION_FORMAT
    assert params["observation_schema_version"] == OBSERVATION_SCHEMA_VERSION
    assert params["observed_on"] == observed_on.isoformat()
    assert params["trigger"] == "manual" and params["natural"] is False
    assert params["status"] == "accepted"
    assert params["reports"]["c3"]["accepted"] is True
    assert params["reports"]["c13"]["accepted"] is True
    assert params["reports"]["c3"]["summary"]["n_unexplained"] == 0
    assert params["reports"]["c13"]["summary"]["integrity_errors"] == []
    assert params["dataset"]["research_window"]["end"] == observed_on.isoformat()
    assert params["engine"] == engine_fingerprint()
    report_dir = Path(recorded["path"]) / "artifacts"
    assert (report_dir / "c3_report.json").is_file()
    assert (report_dir / "c13_report.json").is_file()
    assert oct((report_dir / "c3_report.json").stat().st_mode & 0o777) == "0o444"
    verified = verify_observations(root)
    assert verified["ok"] is True and verified["count"] == 1
    assert not (root / "natural_claims").exists()
    assert params["schedule_provenance"] is None
    assert not {"observed_days", "required_days", "window", "pending"}.intersection(verified)
    assert not {"observed_days", "required_days", "window", "pending"}.intersection(params)


def test_scheduled_writer_cannot_be_reactivated_by_env_cli_or_provenance(tmp_path, monkeypatch, capsys):
    from qp.research import dualengine

    assert not hasattr(dualengine, "REQUIRED_NATURAL_DAYS")
    assert not hasattr(dualengine, "evaluate_window")
    assert not hasattr(ObservationStore, "claim_natural_day")
    monkeypatch.setenv("QP_TRIGGER", "timer")
    monkeypatch.setenv("QP_DUAL_ENGINE_ROOT", str(tmp_path / "from-env"))
    monkeypatch.setenv("QP_DUAL_ENGINE_WINDOW_START", DAY.isoformat())
    root = tmp_path / "rejected"
    for trigger, provenance in (("natural", None), ("natural", make_provenance(DAY)), ("manual", make_provenance(DAY))):
        with pytest.raises(DualEngineInputError, match="only manual"):
            run_observation(tmp_path / "missing", root=root, trigger=trigger, schedule_provenance=provenance)
    assert (
        dual_cli(["reconcile", "--root", str(root), "--dataset", str(tmp_path / "missing"), "--trigger", "natural"])
        == 1
    )
    failure = json.loads(capsys.readouterr().out)
    assert failure["ok"] is False and "only manual" in failure["error"]
    with pytest.raises(SystemExit) as exc:
        dual_cli(["window", "--root", str(root), "--dataset", str(tmp_path / "missing")])
    assert exc.value.code == 2 and "invalid choice" in capsys.readouterr().err
    assert not root.exists() and not (tmp_path / "from-env").exists()


def test_cli_returns_current_reports_immediately_and_verify_is_read_only(tmp_path, monkeypatch, capsys):
    fixture = build_c13_dataset(tmp_path, subdir="manual-cli")
    root = tmp_path / "manual"
    monkeypatch.setenv("QP_TRIGGER", "timer")
    monkeypatch.setenv("QP_DUAL_ENGINE_WINDOW_START", DAY.isoformat())
    args = ["reconcile", "--root", str(root), "--dataset", str(fixture["out_dir"])]
    for extra in ([], ["--trigger", "manual"]):
        assert dual_cli(args + extra) == 0
        report = json.loads(capsys.readouterr().out)
        assert report["ok"] and report["status"] == "accepted" and report["trigger"] == "manual"
        assert "window" not in report
        assert all(report["reports"][key]["accepted"] for key in ("c3", "c13"))
    assert not (root / "natural_claims").exists()
    before = (root / "audit.jsonl").read_bytes()
    assert dual_cli(["verify", "--root", str(root)]) == 0
    verified = json.loads(capsys.readouterr().out)
    assert verified["ok"] and verified["count"] == 2
    assert (root / "audit.jsonl").read_bytes() == before


def test_manual_reconciliation_keeps_dataset_and_calendar_checks(tmp_path):
    fixture = build_c13_dataset(tmp_path, subdir="real-gate")
    dataset = open_frozen_dataset(fixture["out_dir"])
    observed_on = dt.date.fromisoformat(dataset.manifest["parameters"]["research_window"]["end"])
    root = tmp_path / "observations"
    cal = calendar_from_dataset(dataset)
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

    with pytest.raises(DualEngineInputError, match="not an explicit open session"):
        run_observation(dataset, root=root, calendar=ExplicitCalendar({observed_on: False}))
    assert not root.exists()


def test_failed_reconciliation_remains_a_failed_report(tmp_path, monkeypatch):
    fixture = build_c13_dataset(tmp_path, subdir="real-fail")
    dataset = open_frozen_dataset(fixture["out_dir"])
    observed_on = dt.date.fromisoformat(dataset.manifest["parameters"]["research_window"]["end"])
    root = tmp_path / "observations"
    cal = calendar_from_dataset(dataset)

    def boom(_dataset):
        raise ValidationError("synthetic engine failure")

    monkeypatch.setattr("qp.research.validation.run_c3_reconciliation", boom)
    now = dt.datetime.combine(observed_on, dt.time(18, 30, 30), tzinfo=CST)
    failed = run_observation(
        dataset,
        root=root,
        trigger="manual",
        calendar=cal,
        now=now,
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
    assert verified["records"][0]["status"] == "failed"


def test_archive_check_detects_report_tampering(tmp_path, write_observation):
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


def test_existing_natural_archive_is_read_only_and_does_not_require_future_records(tmp_path, write_observation):
    root = tmp_path / "archived"
    first = write_observation(root, dt.date(2020, 3, 16))
    write_observation(root, dt.date(2020, 3, 31))

    def snapshot():
        return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in tmp_path.rglob("*") if p.is_file()}

    before = snapshot()
    verified = verify_observations(root)
    assert verified["ok"] and verified["count"] == 2
    with pytest.raises(DualEngineInputError, match="read-only"):
        run_observation(first["dataset_path"], root=root)
    assert before == snapshot()


def test_claim_cannot_authenticate_two_historical_records(tmp_path, write_observation):
    day = dt.date(2020, 3, 16)
    root = tmp_path / "duplicate"
    write_observation(root, day)
    write_observation(root, day, experiment_id="exp-duplicate-extra")
    verified = verify_observations(root)
    assert not verified["ok"]
    assert "duplicate_natural_record" in {item["code"] for item in verified["errors"]}


@pytest.mark.parametrize("shift, hour, error", [(0, 14, "natural_after_close_required"), (1, 18, "natural_wrong_day")])
def test_invalid_historical_timestamp_is_detected(tmp_path, write_observation, shift, hour, error):
    root = tmp_path / "clock"
    day = dt.date(2020, 3, 16)
    executed = dt.datetime.combine(day + dt.timedelta(days=shift), dt.time(hour, 30), tzinfo=CST)
    write_observation(root, day, executed_at=executed)
    verified = verify_observations(root)
    assert not verified["ok"]
    assert error in {item["code"] for item in verified["errors"]}


def test_orphaned_claim_is_rejected(tmp_path, write_observation):
    root = tmp_path / "claims"
    write_observation(root, dt.date(2020, 3, 16))
    orphan = dt.date(2020, 3, 13)
    write_claim(root, orphan, claimed_at=dt.datetime.combine(orphan, dt.time(16, 0), tzinfo=CST))
    verified = verify_observations(root)
    assert not verified["ok"]
    assert any(item["code"] == "natural_claim_without_record" for item in verified["errors"])


def test_missing_natural_claim_is_rejected(tmp_path, write_observation):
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


def test_malformed_or_unhashable_observation_fields_fail_closed_without_crashing(tmp_path, write_observation):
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

    bad_audit_root = tmp_path / "bad-audit"
    bad_audit_root.mkdir()
    (bad_audit_root / "audit.jsonl").write_bytes(b"\xff\xfe\n")
    assert verify_observations(bad_audit_root)["ok"] is False
    assert any(item["code"] == "audit_invalid" for item in verify_observations(bad_audit_root)["errors"])


def test_tampered_manual_record_fails_archive_verification(tmp_path, write_observation):
    root = tmp_path / "tampered-manual"
    manual = write_observation(root, DAY, trigger="manual")
    report_path = Path(manual["path"]) / "artifacts" / "c13_report.json"
    os.chmod(report_path.parent, 0o755)
    os.chmod(report_path, 0o644)
    report_path.write_text(report_path.read_text(encoding="utf-8") + " ", encoding="utf-8")
    assert verify_observations(root)["ok"] is False


def test_runner_rejects_report_with_accepted_flag_but_unexplained_or_bad_types(tmp_path, monkeypatch):
    fixture = build_c13_dataset(tmp_path, subdir="bad-summary")
    dataset = open_frozen_dataset(fixture["out_dir"])
    observed_on = dt.date.fromisoformat(dataset.manifest["parameters"]["research_window"]["end"])
    real_c3 = __import__("qp.research.validation", fromlist=["run_c3_reconciliation"]).run_c3_reconciliation
    base_report = real_c3(dataset)

    def inconsistent(_dataset):
        report = json.loads(json.dumps(base_report))
        report["summary"]["accepted"] = True
        report["summary"]["n_unexplained"] = 1
        return report

    monkeypatch.setattr("qp.research.validation.run_c3_reconciliation", inconsistent)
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
