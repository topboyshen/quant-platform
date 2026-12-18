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

from _dual_engine_provenance_support import make_provenance  # noqa: E402
from _research_validation_support import build_c13_dataset  # noqa: E402

from qp.research.dualengine import (  # noqa: E402
    DualEngineInputError,
    ExplicitCalendar,
    ObservationConflictError,
    ObservationStore,
    evaluate_window,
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


def test_root_swap_cannot_hide_previous_failed_window(tmp_path):
    original = tmp_path / "dual-engine"
    archived = tmp_path / "dual-engine-incident-archive"
    store = ObservationStore(original)
    store.claim_natural_day(DAY, claimed_at=POST_CLOSE)
    original.rename(archived)
    # A fresh root at the same path must not silently detach from the archived
    # failed day and look pending/clean.
    fresh = tmp_path / "dual-engine"
    result = evaluate_window(
        fresh,
        calendar=ExplicitCalendar({DAY: True}),
        start=DAY,
        as_of=DAY,
    )
    assert result["status"] == "failed"
    codes = {item.get("code") for item in result["errors"]} | {
        code for day in result.get("failed_days", []) for code in day.get("errors", [])
    }
    assert codes & {
        "observation_root_changed",
        "observation_anchor_missing",
        "observation_root_identity_missing",
    }
    assert "observation_root_changed" in codes or "observation_anchor_missing" in codes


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


def test_runner_records_verified_provenance_and_blocks_retry_and_wrong_day(tmp_path):
    fixture = _fixture(tmp_path, "runner-record-provenance")
    root = tmp_path / "dual-engine-record"
    cal = ExplicitCalendar({DAY: True})
    now = dt.datetime.combine(DAY, dt.time(18, 30, 30), tzinfo=CST)
    wrong_day = make_provenance(DAY - dt.timedelta(days=1))
    with pytest.raises(DualEngineInputError):
        run_observation(
            fixture["out_dir"],
            root=root,
            trigger="natural",
            calendar=cal,
            now=now,
            schedule_provenance=wrong_day,
        )
    assert not (root / "natural_claims").exists()

    provenance = make_provenance(DAY)
    recorded = run_observation(
        fixture["out_dir"],
        root=root,
        trigger="natural",
        calendar=cal,
        now=now,
        schedule_provenance=provenance,
    )
    assert recorded["parameters"]["schedule_provenance"] == provenance
    claim = json.loads((root / "natural_claims" / f"{DAY.isoformat()}.json").read_text(encoding="utf-8"))
    assert claim["schema_version"] == "1.1"
    assert claim["schedule_provenance"] == provenance
    verified = verify_observations(root)
    assert verified["ok"] is True and verified["count"] == 1
    assert verified["records"][0]["trigger"] == "natural"

    # Restart / second attempt after the claim cannot replace or retry the day.
    with pytest.raises(ObservationConflictError):
        run_observation(
            fixture["out_dir"],
            root=root,
            trigger="natural",
            calendar=cal,
            now=now,
            schedule_provenance=provenance,
        )
    assert len(list((root / "experiments").iterdir())) == 1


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
    result = evaluate_window(
        original,
        calendar=ExplicitCalendar({DAY: True}),
        start=DAY,
        as_of=DAY,
    )
    assert result["status"] == "failed"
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


def test_legacy_20261217_record_is_warning_and_excluded_from_strict_window(tmp_path):
    fixture_legacy = _natural_fixture(tmp_path, LEGACY_DAY, "legacy-day")
    root = tmp_path / "dual-engine-legacy"
    calendar = ExplicitCalendar({LEGACY_DAY: True, STRICT_DAY: True})
    now_legacy = dt.datetime.combine(LEGACY_DAY, dt.time(18, 30, 30), tzinfo=CST)
    recorded_legacy = run_observation(
        fixture_legacy["out_dir"],
        root=root,
        trigger="natural",
        calendar=calendar,
        now=now_legacy,
        schedule_provenance=make_provenance(LEGACY_DAY),
    )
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
    now_strict = dt.datetime.combine(STRICT_DAY, dt.time(18, 30, 30), tzinfo=CST)
    run_observation(
        fixture_strict["out_dir"],
        root=root,
        trigger="natural",
        calendar=calendar,
        now=now_strict,
        schedule_provenance=make_provenance(STRICT_DAY),
    )
    report = verify_observations(root)
    assert report["ok"] is True and report["count"] == 2
    by_day = {item["observed_on"]: item for item in report["records"]}
    assert by_day[LEGACY_DAY.isoformat()]["legacy_unverified"] is True
    assert by_day[STRICT_DAY.isoformat()]["legacy_unverified"] is False
    assert by_day[STRICT_DAY.isoformat()]["warnings"] == []

    window = evaluate_window(root, calendar=calendar, as_of=STRICT_DAY)
    assert window["status"] == "pending" and window["complete"] is False
    assert window["window_start"] == STRICT_DAY.isoformat()
    assert window["inferred_start"] is True
    assert window["observed_days"] == 1 and window["missing_days"] == []
    assert window["failed_days"] == [] and window["errors"] == []
    assert window["legacy_days_ignored"] == [LEGACY_DAY.isoformat()]


def test_missing_provenance_after_legacy_day_still_fails(tmp_path):
    fixture_strict = _natural_fixture(tmp_path, STRICT_DAY, "future-missing-provenance")
    root = tmp_path / "dual-engine-future-missing"
    calendar = ExplicitCalendar({STRICT_DAY: True})
    now_strict = dt.datetime.combine(STRICT_DAY, dt.time(18, 30, 30), tzinfo=CST)
    recorded = run_observation(
        fixture_strict["out_dir"],
        root=root,
        trigger="natural",
        calendar=calendar,
        now=now_strict,
        schedule_provenance=make_provenance(STRICT_DAY),
    )
    _convert_to_legacy_pre_provenance(root, recorded, STRICT_DAY)
    report = verify_observations(root)
    assert report["ok"] is False and report["count"] == 1
    codes = {item["code"] for item in report["errors"]}
    assert {"natural_schedule_provenance_missing", "natural_claim_provenance_missing"} <= codes
    assert report["legacy_unverified_records"] == []
    window = evaluate_window(root, calendar=calendar, start=STRICT_DAY, as_of=STRICT_DAY)
    assert window["status"] == "failed"
    assert window["legacy_days_ignored"] == []
    assert window["failed_days"][0]["date"] == STRICT_DAY.isoformat()
    assert {"natural_schedule_provenance_missing", "natural_claim_provenance_missing"} <= set(
        window["failed_days"][0]["errors"]
    )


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
