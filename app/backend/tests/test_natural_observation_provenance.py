"""Regression tests for verifiable natural-observation scheduling provenance.

The 2026-12-17 production observation proved that `systemctl start` of the generic
`qp-job@` template inherits `QP_TRIGGER=timer`, so the service recorded itself as
`natural` even though the timer's LastTriggerUSec was empty. Natural acceptance
must be bound to verifiable scheduler (systemd timer) evidence, not environment
variables, CLI arguments, or wall-clock time. These tests are written before the
fix and each documents one confirmed failure mode.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dual_engine_archive_support import observation_writer, write_claim  # noqa: E402,F401
from _dual_engine_provenance_support import make_provenance  # noqa: E402
from _research_validation_support import build_c13_dataset  # noqa: E402

from qp.research.dualengine import (  # noqa: E402
    DualEngineInputError,
    ExplicitCalendar,
    run_observation,
    verify_observations,
)
from qp.research.dualengine.cli import main as dual_cli  # noqa: E402

CST = ZoneInfo("Asia/Shanghai")
DAY = dt.date(2020, 3, 31)
POST_CLOSE = dt.datetime.combine(DAY, dt.time(18, 30), tzinfo=CST)


def _fixture(tmp_path: Path, name: str = "provenance") -> dict:
    return build_c13_dataset(tmp_path, subdir=name, start=dt.date(2020, 1, 2), end=DAY)


def test_cli_natural_reconcile_is_rejected_without_systemd_scheduler(tmp_path, capsys, monkeypatch):
    fixture = _fixture(tmp_path, "cli-natural-bypass")
    root = tmp_path / "dual-engine-cli"
    monkeypatch.setattr("qp.research.dualengine.runner.now_cst", lambda: POST_CLOSE)
    rc = dual_cli(
        [
            "reconcile",
            "--dataset",
            str(fixture["out_dir"]),
            "--root",
            str(root),
            "--trigger",
            "natural",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert payload["ok"] is False
    assert not (root / "natural_claims").exists()
    assert not (root / "experiments").exists()


def test_run_observation_natural_requires_verified_schedule_provenance(tmp_path):
    fixture = _fixture(tmp_path, "runner-provenance")
    root = tmp_path / "dual-engine-runner"
    cal = ExplicitCalendar({DAY: True})
    with pytest.raises(DualEngineInputError):
        run_observation(
            fixture["out_dir"],
            root=root,
            trigger="natural",
            calendar=cal,
            now=POST_CLOSE,
        )
    assert not (root / "natural_claims").exists()
    assert not (root / "experiments").exists()


def test_root_swap_cannot_hide_an_archived_claim(tmp_path):
    original = tmp_path / "dual-engine"
    write_claim(original, DAY, claimed_at=POST_CLOSE)
    original.rename(tmp_path / "archived")
    result = verify_observations(original)
    assert not result["ok"]
    assert "observation_root_changed" in {item["code"] for item in result["errors"]}


def test_systemd_verifier_rejects_manual_service_start_with_timer_env():
    from qp.research.dualengine import provenance

    timer = "qp-research-dual-engine.timer"
    service = "qp-job@research.dual_engine.service"
    properties = {
        timer: {
            "Id": timer,
            "Unit": service,
            "ActiveState": "active",
            "Result": "success",
            "LastTriggerUSec": "",
            "LastTriggerUSecMonotonic": "0",
        },
        service: {
            "Id": service,
            "ActiveState": "active",
            "Result": "success",
            "InvocationID": "a" * 32,
            "ExecMainStartTimestamp": "Thu 2026-12-17 22:57:49 CST",
            "Environment": "QP_TRIGGER=timer",
        },
    }
    evidence = provenance.verify_systemd_schedule(
        "dual",
        now=dt.datetime(2026, 12, 17, 22, 57, 50, tzinfo=CST),
        env={"INVOCATION_ID": "a" * 32, "QP_TRIGGER": "timer"},
        properties_reader=properties.__getitem__,
    )
    assert evidence["verified"] is False
    assert "timer_never_triggered" in {item["code"] for item in evidence["errors"]}


def test_systemd_verifier_accepts_matching_timer_trigger_only():
    from qp.research.dualengine import provenance

    trigger = dt.datetime(2026, 12, 18, 18, 30, 1, tzinfo=CST)
    started = dt.datetime(2026, 12, 18, 18, 30, 1, 200000, tzinfo=CST)
    checked = dt.datetime(2026, 12, 18, 18, 30, 2, tzinfo=CST)
    timer = "qp-research-dual-engine.timer"
    service = "qp-job@research.dual_engine.service"
    properties = {
        timer: {
            "Id": timer,
            "Unit": service,
            "ActiveState": "active",
            "Result": "success",
            "LastTriggerUSec": trigger.isoformat(),
            "LastTriggerUSecMonotonic": "123456",
        },
        service: {
            "Id": service,
            "ActiveState": "active",
            "Result": "success",
            "InvocationID": "b" * 32,
            "ExecMainStartTimestamp": started.isoformat(),
            "Environment": "QP_TRIGGER=timer",
        },
    }
    evidence = provenance.verify_systemd_schedule(
        "dual",
        now=checked,
        env={"INVOCATION_ID": "b" * 32, "QP_TRIGGER": "timer"},
        properties_reader=properties.__getitem__,
    )
    assert evidence["verified"] is True
    assert evidence["timer_last_trigger"] == trigger.isoformat()

    # A manual start at 22:57 after the timer last fired at 18:30 is rejected.
    late_checked = dt.datetime(2026, 12, 18, 22, 57, 50, tzinfo=CST)
    late_service = dict(properties[service], ExecMainStartTimestamp=late_checked.isoformat())
    late = provenance.verify_systemd_schedule(
        "dual",
        now=late_checked,
        env={"INVOCATION_ID": "b" * 32, "QP_TRIGGER": "timer"},
        properties_reader=lambda unit: properties[timer] if unit == timer else late_service,
    )
    assert late["verified"] is False
    assert "timer_service_start_mismatch" in {item["code"] for item in late["errors"]}


def test_even_a_valid_old_schedule_cannot_create_a_new_natural_record(tmp_path):
    fixture = _fixture(tmp_path, "retired-provenance")
    root = tmp_path / "dual-engine-record"
    with pytest.raises(DualEngineInputError):
        run_observation(
            fixture["out_dir"],
            root=root,
            trigger="natural",
            calendar=ExplicitCalendar({DAY: True}),
            now=POST_CLOSE,
            schedule_provenance=make_provenance(DAY),
        )
    assert not root.exists()


def test_archived_root_remains_verifiable_with_original_anchor(tmp_path):
    fixture = _fixture(tmp_path, "archive-anchor")
    original = tmp_path / "dual-engine"
    archived = tmp_path / "dual-engine-archived"
    anchor = Path(f"{original}.anchor.json")
    now = dt.datetime.combine(DAY, dt.time(16, 0), tzinfo=CST)
    recorded = run_observation(
        fixture["out_dir"],
        root=original,
        trigger="manual",
        calendar=ExplicitCalendar({DAY: True}),
        now=now,
    )
    assert recorded["parameters"]["status"] == "accepted"
    original.rename(archived)
    # Active path swapped to a fresh root: fails closed with root change.
    result = verify_observations(original)
    assert not result["ok"]
    assert any(item["code"] == "observation_root_changed" for item in result["errors"])
    # Archived evidence remains verifiable when given its original anchor.
    archived_report = verify_observations(archived, anchor_path=anchor)
    assert archived_report["ok"] is True and archived_report["count"] == 1


LEGACY_DAY = dt.date(2026, 12, 17)
STRICT_DAY = dt.date(2026, 12, 18)


def _natural_fixture(tmp_path: Path, end: dt.date, name: str) -> dict:
    return build_c13_dataset(
        tmp_path,
        subdir=name,
        start=dt.date(2026, 9, 1),
        end=end,
        prehistory_start=dt.date(2025, 1, 2),
    )


def _convert_to_legacy_pre_provenance(root: Path, recorded: dict, day: dt.date) -> None:
    """Rewrite a test snapshot to the immutable 0.3.157 schema-1.0 record shape."""

    experiment_path = root / "experiments" / recorded["experiment_id"] / "experiment.json"
    metadata = json.loads(experiment_path.read_text(encoding="utf-8"))
    metadata["parameters"]["schedule_provenance"] = None
    metadata["reproduce"]["parameters"]["schedule_provenance"] = None
    raw = (json.dumps(metadata, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    experiment_path.chmod(0o644)
    experiment_path.write_bytes(raw)
    audit_path = root / "audit.jsonl"
    lines = []
    for line in audit_path.read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        if entry.get("experiment_id") == recorded["experiment_id"]:
            entry["record_sha256"] = hashlib.sha256(raw).hexdigest()
        lines.append(json.dumps(entry, ensure_ascii=False, sort_keys=True))
    audit_path.chmod(0o644)
    audit_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    claim_path = root / "natural_claims" / f"{day.isoformat()}.json"
    claim = json.loads(claim_path.read_text(encoding="utf-8"))
    claim["schema_version"] = "1.0"
    claim.pop("schedule_provenance", None)
    claim_path.chmod(0o644)
    claim_path.write_text(json.dumps(claim, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def test_legacy_20261217_record_keeps_its_original_warning(tmp_path, write_observation):
    fixture_legacy = _natural_fixture(tmp_path, LEGACY_DAY, "legacy-day")
    root = tmp_path / "dual-engine-legacy"
    recorded_legacy = write_observation(root, LEGACY_DAY, frozen=fixture_legacy["dataset"])
    _convert_to_legacy_pre_provenance(root, recorded_legacy, LEGACY_DAY)
    report = verify_observations(root)
    assert report["ok"] is True and report["strict_ok"] is True and report["count"] == 1
    assert report["errors"] == []
    record = report["records"][0]
    assert record["ok"] is True and record["legacy_unverified"] is True
    assert {item["code"] for item in record["warnings"]} == {
        "natural_schedule_provenance_missing",
        "natural_claim_provenance_missing",
    }
    assert len(report["legacy_unverified_records"]) == 1
    assert report["legacy_unverified_records"][0]["observed_on"] == LEGACY_DAY.isoformat()

    fixture_strict = _natural_fixture(tmp_path, STRICT_DAY, "strict-day")
    write_observation(root, STRICT_DAY, frozen=fixture_strict["dataset"])
    report = verify_observations(root)
    assert report["ok"] is True and report["count"] == 2
    by_day = {item["observed_on"]: item for item in report["records"]}
    assert by_day[LEGACY_DAY.isoformat()]["legacy_unverified"] is True
    assert by_day[STRICT_DAY.isoformat()]["legacy_unverified"] is False
    assert by_day[STRICT_DAY.isoformat()]["warnings"] == []


def test_missing_provenance_after_legacy_day_still_fails(tmp_path, write_observation):
    fixture_strict = _natural_fixture(tmp_path, STRICT_DAY, "future-missing-provenance")
    root = tmp_path / "dual-engine-future-missing"
    recorded = write_observation(root, STRICT_DAY, frozen=fixture_strict["dataset"])
    _convert_to_legacy_pre_provenance(root, recorded, STRICT_DAY)
    report = verify_observations(root)
    assert report["ok"] is False and report["count"] == 1
    codes = {item["code"] for item in report["errors"]}
    assert {"natural_schedule_provenance_missing", "natural_claim_provenance_missing"} <= codes
    assert report["legacy_unverified_records"] == []


def test_systemd_verifier_accepts_oneshot_activating_service_state():
    from qp.research.dualengine import provenance

    trigger = dt.datetime(2026, 12, 18, 18, 15, 1, tzinfo=CST)
    checked = dt.datetime(2026, 12, 18, 18, 15, 3, tzinfo=CST)
    timer = "qp-research-freeze-daily.timer"
    service = "qp-job@research.freeze_daily.service"
    properties = {
        timer: {
            "Id": timer,
            "Unit": service,
            "ActiveState": "active",
            "Result": "success",
            "LastTriggerUSec": trigger.isoformat(),
            "LastTriggerUSecMonotonic": "123456",
        },
        service: {
            "Id": service,
            "ActiveState": "activating",
            "Result": "success",
            "InvocationID": "d" * 32,
            "ExecMainStartTimestamp": trigger.isoformat(),
            "Environment": "QP_TRIGGER=timer",
        },
    }
    env = {"INVOCATION_ID": "d" * 32, "QP_TRIGGER": "timer"}
    evidence = provenance.verify_systemd_schedule(
        "freeze",
        now=checked,
        env=env,
        properties_reader=properties.__getitem__,
    )
    assert evidence["verified"] is True
    assert evidence["errors"] == []

    inactive = dict(properties[service], ActiveState="inactive")
    bad = provenance.verify_systemd_schedule(
        "freeze",
        now=checked,
        env=env,
        properties_reader=lambda unit: properties[timer] if unit == timer else inactive,
    )
    assert bad["verified"] is False
    assert "service_not_active" in {item["code"] for item in bad["errors"]}
