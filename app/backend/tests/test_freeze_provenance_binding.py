"""B1 regression tests: freeze source binding, retry idempotency and receipts."""

from __future__ import annotations

import concurrent.futures
import copy
import datetime as dt
import json
from pathlib import Path

import pytest
from _dual_engine_provenance_support import make_provenance
from sqlalchemy import delete
from sqlalchemy.orm import Session

from qp.jobs.registry import JobContext, run_job
from qp.models.market import TradingDay
from qp.models.ops import JobRun
from qp.research.dualengine.provenance import (
    freeze_receipt_problems,
    verify_natural_dataset_provenance,
    verify_systemd_schedule,
)
from qp.research.freeze import open_frozen_dataset
from qp.research.natural import NaturalBuildError
from qp.research.natural import builder as b
from qp.research.natural import builder as builder_module
from qp.signals.universe import TARGETS

DAY = dt.date(2020, 3, 31)
CST = dt.timezone(dt.timedelta(hours=8))


def _freeze_args(tmp_path: Path, name: str) -> tuple[Path, dict]:
    from test_natural_freeze import _small_natural_fixture

    _days, root, args = _small_natural_fixture(tmp_path, name)
    return root, args


def _source_binding(root: Path, as_of: dt.date) -> dict:
    path = root / "sources" / as_of.isoformat() / builder_module.SOURCE_BINDING_FILE
    return json.loads(path.read_text(encoding="utf-8"))


def _safe_cleanup_dataset(result: dict) -> None:
    builder_module._cleanup(Path(result["path"]))


def test_source_retry_with_same_trigger_is_idempotent_and_reports_events(tmp_path):
    _root, args = _freeze_args(tmp_path, "b1-retry")
    proof = make_provenance(args["as_of"], role="freeze")
    code_version = {"natural_build": b.NATURAL_BUILD_VERSION, "schedule_provenance": proof}
    first = b.run_daily_freeze(**(args | {"code_version": code_version}))
    assert first["events"] == first["tables"]["events"] > 0
    _safe_cleanup_dataset(first)

    # Rebuild from the existing source bundle after an interrupted first attempt.
    retry = b.run_daily_freeze(**(args | {"code_version": code_version}))
    assert retry["ok"] is True and retry["reused"] is False
    assert retry["events"] == retry["tables"]["events"] == first["events"]
    handle = open_frozen_dataset(Path(retry["path"]))
    assert handle.manifest["code_version"]["schedule_provenance"] == proof
    assert verify_natural_dataset_provenance(handle, business_day=args["as_of"], freeze_evidence=proof)["ok"] is True
    # The successful rebuild is then reused unchanged.
    again = b.run_daily_freeze(**(args | {"code_version": code_version}))
    assert again["reused"] is True and again["dataset_id"] == retry["dataset_id"]
    assert again["events"] == first["events"]
    assert again["as_of"] == args["as_of"].isoformat()
    reuse_receipt = {
        "job_name": "research.freeze_daily",
        "trigger": "timer",
        "status": "succeeded",
        "result": {**again, "date": args["as_of"].isoformat(), "schedule_provenance": proof},
    }
    assert (
        freeze_receipt_problems(
            reuse_receipt,
            business_day=args["as_of"],
            freeze_evidence=proof,
            manifest=handle.manifest,
            manifest_sha256=handle.manifest_sha256,
        )
        == []
    )


def test_source_binding_rejects_changed_source_content_on_both_reuse_paths(tmp_path):
    root, args = _freeze_args(tmp_path, "b1-content")
    proof = make_provenance(args["as_of"], role="freeze")
    code_version = {"natural_build": b.NATURAL_BUILD_VERSION, "schedule_provenance": proof}
    first = b.run_daily_freeze(**(args | {"code_version": code_version}))

    changed_bars = copy.deepcopy(args["bars_by_code"])
    first_code = args["targets"][0].code
    day = max(changed_bars[first_code][0])
    raw, qfq = changed_bars[first_code]
    changed_bar = b.BarValues(2.0, 2.0, 2.0, 2.0, 1000.0)
    changed_bars[first_code] = ({**raw, day: changed_bar}, {**qfq, day: changed_bar})

    # Existing dataset path rejects a changed source fingerprint.
    with pytest.raises(NaturalBuildError, match="parameters mismatch"):
        b.run_daily_freeze(**(args | {"code_version": code_version, "bars_by_code": changed_bars}))

    _safe_cleanup_dataset(first)
    # Source-only path rejects changed freshly fetched inputs.
    with pytest.raises(NaturalBuildError, match="parameters mismatch"):
        b.run_daily_freeze(**(args | {"code_version": code_version, "bars_by_code": changed_bars}))

    # Tampering with an immutable source file is also detected against binding.json.
    macro_file = root / "sources" / args["as_of"].isoformat() / "macro" / "vix.csv"
    macro_file.chmod(0o644)
    macro_file.write_text(macro_file.read_text(encoding="utf-8") + " ", encoding="utf-8")
    with pytest.raises(NaturalBuildError, match="digest mismatch"):
        b.run_daily_freeze(**(args | {"code_version": code_version, "bars_by_code": {}, "macro": {}}))
    assert not (root / "datasets" / args["as_of"].isoformat()).exists()


@pytest.mark.parametrize("mode", ["same_count", "reduced_pool"])
def test_source_and_dataset_reuse_reject_changed_target_pool(tmp_path, mode):
    _root, args = _freeze_args(tmp_path, f"b1-pool-{mode}")
    first = b.run_daily_freeze(**args)
    targets = args["targets"]
    if mode == "same_count":
        replacement = next(target for target in TARGETS if target.code not in {t.code for t in targets})
        changed_targets = (targets[0], targets[1], replacement)
    else:
        changed_targets = targets[:-1]

    with pytest.raises(NaturalBuildError, match="targets"):
        b.run_daily_freeze(**(args | {"targets": changed_targets}))

    _safe_cleanup_dataset(first)
    with pytest.raises(NaturalBuildError, match="targets"):
        b.run_daily_freeze(**(args | {"targets": changed_targets}))
    assert not (Path(first["path"])).exists()


def test_source_reuse_rejects_changed_window_and_trigger_instance(tmp_path):
    _root, args = _freeze_args(tmp_path, "b1-trigger")
    p1 = make_provenance(args["as_of"], role="freeze", invocation_id="1" * 32)
    code_version = {"natural_build": b.NATURAL_BUILD_VERSION, "schedule_provenance": p1}
    first = b.run_daily_freeze(**(args | {"code_version": code_version}))
    _safe_cleanup_dataset(first)

    with pytest.raises(NaturalBuildError, match="parameters mismatch"):
        b.run_daily_freeze(**(args | {"code_version": code_version, "window_start": dt.date(2021, 2, 1)}))

    p2 = make_provenance(args["as_of"], role="freeze", invocation_id="2" * 32)
    with pytest.raises(NaturalBuildError, match="trigger"):
        b.run_daily_freeze(
            **(args | {"code_version": {"natural_build": b.NATURAL_BUILD_VERSION, "schedule_provenance": p2}})
        )
    with pytest.raises(NaturalBuildError, match="trigger"):
        b.run_daily_freeze(**args)

    # Same invocation identity with a later check timestamp is still the same trigger.
    same_trigger = copy.deepcopy(p1)
    same_trigger["checked_at"] = (dt.datetime.fromisoformat(p1["checked_at"]) + dt.timedelta(seconds=30)).isoformat()
    retry = b.run_daily_freeze(
        **(args | {"code_version": {"natural_build": b.NATURAL_BUILD_VERSION, "schedule_provenance": same_trigger}})
    )
    assert retry["ok"] is True and retry["reused"] is False
    assert retry["events"] == retry["tables"]["events"]


def test_credentialless_source_bundle_cannot_gain_timer_identity_on_retry(tmp_path):
    _root, args = _freeze_args(tmp_path, "b1-no-proof")
    first = b.run_daily_freeze(**args)
    _safe_cleanup_dataset(first)
    proof = make_provenance(args["as_of"], role="freeze")
    with pytest.raises(NaturalBuildError, match="trigger"):
        b.run_daily_freeze(
            **(args | {"code_version": {"natural_build": b.NATURAL_BUILD_VERSION, "schedule_provenance": proof}})
        )
    assert not (Path(first["path"])).exists()

    retry = b.run_daily_freeze(**args)
    handle = open_frozen_dataset(Path(retry["path"]))
    assert "schedule_provenance" not in handle.manifest["code_version"]
    assert verify_natural_dataset_provenance(handle, business_day=args["as_of"], freeze_evidence=proof)["ok"] is False


def test_concurrent_freeze_calls_share_one_immutable_dataset(tmp_path):
    _root, args = _freeze_args(tmp_path, "b1-concurrent")
    proof = make_provenance(args["as_of"], role="freeze")
    call_args = args | {"code_version": {"natural_build": b.NATURAL_BUILD_VERSION, "schedule_provenance": proof}}

    def invoke():
        return b.run_daily_freeze(**call_args)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = [future.result() for future in [pool.submit(invoke), pool.submit(invoke)]]
    assert all(result["ok"] is True for result in results)
    assert len({result["dataset_id"] for result in results}) == 1
    assert sorted(result["reused"] for result in results) == [False, True]
    assert results[0]["events"] == results[1]["events"] == results[0]["tables"]["events"]
    assert len(list((_root / "sources").iterdir())) == 1
    assert len(list((_root / "datasets").iterdir())) == 1


def _systemd_props(proof: dict, *, active_state: str = "inactive", result: str = "success", exit_status: str = "0"):
    timer = proof["timer_unit"]
    service = proof["service_unit"]
    return {
        timer: {
            "Id": timer,
            "Unit": service,
            "ActiveState": "active",
            "Result": "success",
            "LastTriggerUSec": proof["timer_last_trigger"],
            "LastTriggerUSecMonotonic": "123456",
        },
        service: {
            "Id": service,
            "ActiveState": active_state,
            "Result": result,
            "ExecMainStatus": exit_status,
            "InvocationID": proof["service_invocation_id"],
            "ExecMainStartTimestamp": proof["service_exec_start"],
            "Environment": "QP_TRIGGER=timer",
        },
    }


def test_completed_freeze_service_requires_successful_exit_status():
    proof = make_provenance(DAY, role="freeze")
    checked = dt.datetime.fromisoformat(proof["checked_at"]) + dt.timedelta(minutes=15)
    ok_props = _systemd_props(proof)
    ok = verify_systemd_schedule(
        "freeze",
        now=checked,
        env={"QP_TRIGGER": "timer"},
        properties_reader=ok_props.__getitem__,
        require_recent=False,
        require_process_invocation=False,
        require_service_active=False,
    )
    assert ok["verified"] is True
    assert ok["service_exec_main_status"] == "0"

    bad_exit = verify_systemd_schedule(
        "freeze",
        now=checked,
        env={"QP_TRIGGER": "timer"},
        properties_reader=_systemd_props(proof, exit_status="1").__getitem__,
        require_recent=False,
        require_process_invocation=False,
        require_service_active=False,
    )
    assert bad_exit["verified"] is False
    assert "service_exit_status_not_zero" in {item["code"] for item in bad_exit["errors"]}

    bad_result = verify_systemd_schedule(
        "freeze",
        now=checked,
        env={"QP_TRIGGER": "timer"},
        properties_reader=_systemd_props(proof, result="exit-code").__getitem__,
        require_recent=False,
        require_process_invocation=False,
        require_service_active=False,
    )
    assert bad_result["verified"] is False
    assert "service_result_not_success" in {item["code"] for item in bad_result["errors"]}

    still_running = verify_systemd_schedule(
        "freeze",
        now=checked,
        env={"QP_TRIGGER": "timer"},
        properties_reader=_systemd_props(proof, active_state="activating").__getitem__,
        require_recent=False,
        require_process_invocation=False,
        require_service_active=False,
    )
    assert still_running["verified"] is False
    assert "service_not_finished" in {item["code"] for item in still_running["errors"]}

    self_check = verify_systemd_schedule(
        "freeze",
        now=dt.datetime.fromisoformat(proof["checked_at"]),
        env={"INVOCATION_ID": proof["service_invocation_id"], "QP_TRIGGER": "timer"},
        properties_reader=_systemd_props(proof, active_state="activating", exit_status="").__getitem__,
        require_recent=False,
    )
    assert self_check["verified"] is True


def test_freeze_receipt_validation_rejects_bad_status_identity_and_content(tmp_path):
    proof = make_provenance(DAY, role="freeze")
    manifest = {
        "dataset_id": "natural-abc",
        "content_sha256": "a" * 64,
        "code_version": {"natural_build": b.NATURAL_BUILD_VERSION, "schedule_provenance": proof},
        "parameters": {"research_window": {"start": "2020-01-02", "end": DAY.isoformat()}},
    }

    class _Handle:
        manifest_sha256 = "b" * 64

        def __init__(self, payload):
            self.manifest = payload

    handle = _Handle(manifest)
    base_result = {
        "ok": True,
        "date": DAY.isoformat(),
        "as_of": DAY.isoformat(),
        "dataset_id": manifest["dataset_id"],
        "content_sha256": manifest["content_sha256"],
        "manifest_sha256": "b" * 64,
        "schedule_provenance": proof,
    }
    good = {
        "job_name": "research.freeze_daily",
        "trigger": "timer",
        "status": "succeeded",
        "result": base_result,
    }
    assert freeze_receipt_problems(good, business_day=DAY, freeze_evidence=proof, manifest=manifest) == []
    assert (
        verify_natural_dataset_provenance(
            handle, business_day=DAY, freeze_evidence=proof, freeze_receipt=good, require_freeze_receipt=True
        )["ok"]
        is True
    )

    for status in ("failed", "blocked", "skipped_dup", "skipped_locked"):
        bad = {
            "job_name": "research.freeze_daily",
            "trigger": "timer",
            "status": status,
            "result": base_result,
        }
        codes = {item["code"] for item in freeze_receipt_problems(bad, business_day=DAY, freeze_evidence=proof)}
        assert "freeze_receipt_status" in codes
        assert (
            verify_natural_dataset_provenance(
                handle, business_day=DAY, freeze_evidence=proof, freeze_receipt=bad, require_freeze_receipt=True
            )["ok"]
            is False
        )

    bad_ok = copy.deepcopy(good)
    bad_ok["result"]["ok"] = False
    assert "freeze_receipt_result_not_ok" in {
        item["code"] for item in freeze_receipt_problems(bad_ok, business_day=DAY, freeze_evidence=proof)
    }
    bad_ok["result"].pop("ok")
    assert "freeze_receipt_result_not_ok" in {
        item["code"] for item in freeze_receipt_problems(bad_ok, business_day=DAY, freeze_evidence=proof)
    }

    bad_identity = copy.deepcopy(good)
    bad_identity["result"]["dataset_id"] = "natural-other"
    assert "freeze_receipt_dataset_mismatch" in {
        item["code"]
        for item in freeze_receipt_problems(bad_identity, business_day=DAY, freeze_evidence=proof, manifest=manifest)
    }

    bad_invocation = copy.deepcopy(good)
    bad_invocation["result"]["schedule_provenance"]["service_invocation_id"] = "f" * 32
    assert "freeze_receipt_invocation_mismatch" in {
        item["code"] for item in freeze_receipt_problems(bad_invocation, business_day=DAY, freeze_evidence=proof)
    }

    # A run that failed after writing the dataset still has a failed receipt.
    failed_after_write = {
        "job_name": "research.freeze_daily",
        "trigger": "timer",
        "status": "failed",
        "result": base_result,
    }
    assert (
        verify_natural_dataset_provenance(
            handle,
            business_day=DAY,
            freeze_evidence=proof,
            freeze_receipt=failed_after_write,
            require_freeze_receipt=True,
        )["ok"]
        is False
    )

    missing = verify_natural_dataset_provenance(
        handle, business_day=DAY, freeze_evidence=proof, freeze_receipt=None, require_freeze_receipt=True
    )
    assert missing["ok"] is False
    assert any("freeze_receipt_missing" in item["message"] for item in missing["errors"])


def _seed_day(engine, day: dt.date) -> None:
    with Session(engine) as session:
        session.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.date == day))
        session.add(TradingDay(origin="qp", date=day, is_open=True, source="freeze_binding_test"))
        session.commit()


def _cleanup_research_rows(engine) -> None:
    with Session(engine) as session:
        session.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.source == "freeze_binding_test"))
        session.execute(delete(JobRun).where(JobRun.job_name.in_(("research.freeze_daily", "research.dual_engine"))))
        session.commit()


def test_freeze_job_receipt_feeds_dual_engine_observation_record(tmp_path, engine, monkeypatch):
    from _research_validation_support import build_c13_dataset

    from qp.research.dualengine import provenance as provenance_module
    from qp.research.dualengine import verify_observations

    _cleanup_research_rows(engine)
    proof = make_provenance(DAY, role="freeze")
    fixture = build_c13_dataset(
        tmp_path,
        subdir="freeze-receipt-job",
        code_version={"natural_build": "natural-daily-freeze.v1", "schedule_provenance": proof},
    )
    manifest = fixture["dataset"].manifest
    monkeypatch.setattr(
        provenance_module, "verify_systemd_schedule", lambda role, **kwargs: make_provenance(DAY, role=role)
    )
    monkeypatch.setattr("qp.jobs.research.now_cst", lambda: dt.datetime.combine(DAY, dt.time(18, 30), tzinfo=CST))
    monkeypatch.setenv("QP_NATURAL_FREEZE_ROOT", str(tmp_path / "natural-freeze"))
    monkeypatch.setenv("QP_DUAL_ENGINE_DATASET", str(fixture["out_dir"]))
    root = tmp_path / "dual-engine"
    monkeypatch.setenv("QP_DUAL_ENGINE_ROOT", str(root))
    monkeypatch.setenv("QP_DUAL_ENGINE_WINDOW_START", DAY.isoformat())

    def fake_build(**_kwargs):
        return {
            "ok": True,
            "reused": False,
            "path": str(fixture["out_dir"]),
            "dataset_id": manifest["dataset_id"],
            "content_sha256": manifest["content_sha256"],
            "manifest_sha256": fixture["dataset"].manifest_sha256,
            "as_of": DAY.isoformat(),
            "window_start": manifest["parameters"]["research_window"]["start"],
            "tables": {},
            "events": 0,
            "warnings": [],
        }

    monkeypatch.setattr("qp.research.natural.build_daily_natural_dataset", fake_build)
    _seed_day(engine, DAY)
    try:
        freeze_run = run_job(engine, "research.freeze_daily", trigger="timer")
        assert freeze_run.status == "succeeded"
        assert freeze_run.result["ok"] is True
        dual_run = run_job(engine, "research.dual_engine", trigger="timer")
        assert dual_run.status == "succeeded"
        assert dual_run.result["ok"] is True
        assert dual_run.result["observation"]["status"] == "accepted"
        assert verify_observations(root)["ok"] is True
        assert verify_observations(root)["count"] == 1
    finally:
        _cleanup_research_rows(engine)


@pytest.mark.parametrize(
    "bad_receipt",
    [
        "missing",
        "skipped_dup",
        "failed_after_write",
        "wrong_invocation",
        "wrong_dataset",
        "manual_trigger",
        "wrong_date",
    ],
)
def test_dual_engine_records_no_observation_without_valid_freeze_receipt(tmp_path, engine, monkeypatch, bad_receipt):
    from _research_validation_support import build_c13_dataset

    from qp.jobs.research import dual_engine_job
    from qp.research.dualengine import provenance as provenance_module

    _cleanup_research_rows(engine)
    proof = make_provenance(DAY, role="freeze")
    fixture = build_c13_dataset(
        tmp_path,
        subdir=f"freeze-bad-receipt-{bad_receipt}",
        code_version={"natural_build": "natural-daily-freeze.v1", "schedule_provenance": proof},
    )
    manifest = fixture["dataset"].manifest
    monkeypatch.setattr(
        provenance_module, "verify_systemd_schedule", lambda role, **kwargs: make_provenance(DAY, role=role)
    )
    monkeypatch.setattr("qp.jobs.research.now_cst", lambda: dt.datetime.combine(DAY, dt.time(18, 30), tzinfo=CST))
    root = tmp_path / "dual-engine"
    monkeypatch.setenv("QP_DUAL_ENGINE_DATASET", str(fixture["out_dir"]))
    monkeypatch.setenv("QP_DUAL_ENGINE_ROOT", str(root))
    monkeypatch.setenv("QP_DUAL_ENGINE_WINDOW_START", DAY.isoformat())
    _seed_day(engine, DAY)
    result_payload = {
        "ok": True,
        "date": DAY.isoformat(),
        "as_of": DAY.isoformat(),
        "dataset_id": manifest["dataset_id"],
        "content_sha256": manifest["content_sha256"],
        "manifest_sha256": fixture["dataset"].manifest_sha256,
        "schedule_provenance": proof,
    }
    try:
        if bad_receipt != "missing":
            status = {
                "skipped_dup": "skipped_dup",
                "failed_after_write": "failed",
                "wrong_invocation": "succeeded",
                "wrong_dataset": "succeeded",
                "manual_trigger": "succeeded",
                "wrong_date": "succeeded",
            }[bad_receipt]
            trigger = "manual" if bad_receipt == "manual_trigger" else "timer"
            result = copy.deepcopy(result_payload)
            if bad_receipt == "wrong_invocation":
                result["schedule_provenance"]["service_invocation_id"] = "e" * 32
            elif bad_receipt == "wrong_dataset":
                result["dataset_id"] = "natural-other"
            elif bad_receipt == "wrong_date":
                result["date"] = "1999-01-01"
            with Session(engine) as session:
                session.add(
                    JobRun(
                        job_name="research.freeze_daily",
                        status=status,
                        trigger=trigger,
                        result=result,
                    )
                )
                session.commit()
        outcome = dual_engine_job(JobContext(engine, 1, "research.dual_engine", trigger="timer"))
        assert outcome["ok"] is False
        assert outcome["error"] == "dataset_provenance_failed"
        assert not (root / "natural_claims").exists()
        assert not (root / "experiments").exists()
    finally:
        _cleanup_research_rows(engine)


def test_service_reuse_checks_current_calendar(tmp_path):
    from unittest.mock import Mock

    from test_natural_freeze import _small_natural_fixture

    from qp.research.natural import service

    days, root, args = _small_natural_fixture(tmp_path, "b1-calendar-reuse")
    proof = make_provenance(args["as_of"], role="freeze")
    args["code_version"] = {"natural_build": b.NATURAL_BUILD_VERSION, "schedule_provenance": proof}
    b.run_daily_freeze(**args)

    session = Mock()
    session.scalars.return_value = days[1:]
    with pytest.raises(NaturalBuildError):
        service.build_daily_natural_dataset(
            session=session,
            root=root,
            as_of=args["as_of"],
            schedule_provenance=proof,
            window_start=args["window_start"],
            calendar_start=args["calendar_start"],
            targets=args["targets"],
        )
    assert session.scalars.call_count >= 1


@pytest.mark.parametrize("source_only", [False, True])
def test_missing_binding_entry_and_truncated_events_rejected(tmp_path, source_only):
    from test_natural_freeze import _small_natural_fixture

    _days, root, args = _small_natural_fixture(tmp_path, "b1-binding-tamper")
    proof = make_provenance(args["as_of"], role="freeze")
    args["code_version"] = {"natural_build": b.NATURAL_BUILD_VERSION, "schedule_provenance": proof}
    first = b.run_daily_freeze(**args)
    if source_only:
        b._cleanup(Path(first["path"]))
    src = root / "sources" / args["as_of"].isoformat()
    events = src / "weekly_macd_events.csv"
    binding = src / "binding.json"
    data = json.loads(binding.read_text())
    del data["files"][events.name]
    binding.chmod(0o600)
    binding.write_text(json.dumps(data))
    events.chmod(0o600)
    events.write_text("\n".join(events.read_text().splitlines()[:-1]) + "\n")
    with pytest.raises(NaturalBuildError):
        b.run_daily_freeze(**args)


@pytest.mark.parametrize("mutation", ["manual", "date", "unverified", "skip", "missing_digest"])
def test_inconsistent_receipt_fields_rejected(tmp_path, mutation):
    _root, args = _freeze_args(tmp_path, f"b1-receipt-{mutation}")
    proof = make_provenance(args["as_of"], role="freeze")
    args["code_version"] = {"natural_build": b.NATURAL_BUILD_VERSION, "schedule_provenance": proof}
    first = b.run_daily_freeze(**args)
    handle = open_frozen_dataset(first["path"])
    receipt = {
        "id": 1,
        "job_name": "research.freeze_daily",
        "trigger": "timer",
        "status": "succeeded",
        "result": dict(first, date=args["as_of"].isoformat(), schedule_provenance=copy.deepcopy(proof)),
    }
    finished = dict(proof, service_active_state="inactive", service_result="success", service_exec_main_status="0")

    def verify():
        return verify_natural_dataset_provenance(
            handle,
            business_day=args["as_of"],
            freeze_evidence=finished,
            freeze_receipt=receipt,
            require_freeze_receipt=True,
        )["ok"]

    assert verify() is True
    if mutation == "manual":
        receipt["trigger"] = "manual"
    elif mutation == "date":
        receipt["result"]["date"] = "1999-01-01"
    elif mutation == "unverified":
        receipt["result"]["schedule_provenance"]["verified"] = False
    elif mutation == "skip":
        receipt["result"]["skipped"] = "market_closed"
    else:
        del receipt["result"]["manifest_sha256"]
    assert verify() is False
