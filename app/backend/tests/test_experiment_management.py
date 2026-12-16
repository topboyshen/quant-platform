"""Unified experiment registration, failure archive and reproduction workflow."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _research_freeze_support import build_args, build_source  # noqa: E402

from qp.research.experiments import (  # noqa: E402
    ExperimentError,
    ExperimentInputError,
    ExperimentManager,
    ExperimentReproductionError,
)
from qp.research.experiments import cli as experiments_cli  # noqa: E402
from qp.research.freeze import (
    ExperimentStore,  # noqa: E402
    build_frozen_dataset,  # noqa: E402
)

CODE_VERSION = {"vcs": "test", "revision": "rev-1", "dirty": False}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _dataset(tmp_path: Path, subdir: str = "em") -> Path:
    source = build_source(tmp_path, subdir=subdir)
    return build_frozen_dataset(**build_args(source, tmp_path / f"{subdir}-frozen")).path


def _script(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


GOOD_SCRIPT = """
import json
import pathlib
import sys

dataset = pathlib.Path(sys.argv[1])
out = pathlib.Path(sys.argv[2])
mode = sys.argv[3]
out.write_text(json.dumps({"mode": mode, "dataset": dataset.name}, sort_keys=True) + "\\n", encoding="utf-8")
"""


def _register_good(
    manager: ExperimentManager,
    tmp_path: Path,
    dataset: Path,
    *,
    plan_id: str = "plan-good",
    payload=GOOD_SCRIPT,
    extra_command=None,
    outputs=None,
    timeout_seconds=30,
):
    script = _script(tmp_path, f"{plan_id}.py", payload)
    command = [sys.executable, str(script), "{dataset}", "{output_dir}/result.txt", "hello"]
    if extra_command:
        command.extend(extra_command)
    return manager.register_plan(
        plan_id=plan_id,
        name="synthetic-experiment",
        dataset=dataset,
        command=command,
        outputs=outputs or {"result.txt": "result.txt"},
        parameters={"lookback": 20, "cost_model": "primary"},
        hypothesis="managed synthetic hypothesis",
        protocol="test-protocol-v1",
        tags=["synthetic", "repro"],
        code_version=dict(CODE_VERSION),
        timeout_seconds=timeout_seconds,
        working_dir=tmp_path,
    )


def test_register_plan_is_immutable_and_rejects_unsafe_specs(tmp_path):
    dataset = _dataset(tmp_path)
    manager = ExperimentManager(tmp_path / "experiments")
    registered = _register_good(manager, tmp_path, dataset)
    assert registered["plan_id"] == "plan-good"
    assert len(registered["plan_sha256"]) == 64
    assert registered["format"] == "qp-research-experiment-plan"
    plan_file = Path(registered["path"])
    assert plan_file.is_file()
    assert stat.S_IMODE(plan_file.stat().st_mode) == 0o444
    assert registered["dataset"]["dataset_id"] and registered["dataset"]["content_sha256"]
    assert manager.verify_plan("plan-good")["ok"] is True

    with pytest.raises(ExperimentError):
        _register_good(manager, tmp_path, dataset)

    script = _script(tmp_path, "bad.py", GOOD_SCRIPT)
    common = dict(
        name="bad",
        dataset=dataset,
        parameters={},
        code_version=dict(CODE_VERSION),
        working_dir=tmp_path,
    )
    bad_specs = [
        dict(
            plan_id="../escape",
            command=[sys.executable, str(script), "{dataset}", "{output_dir}/result.txt", "x"],
            outputs={"result.txt": "result.txt"},
        ),
        dict(
            plan_id="bad-output",
            command=[sys.executable, str(script), "{dataset}", "{output_dir}/result.txt", "x"],
            outputs={"result.txt": "../escape.txt"},
        ),
        dict(
            plan_id="bad-abs",
            command=[sys.executable, str(script), "{dataset}", "{output_dir}/result.txt", "x"],
            outputs={"result.txt": "/tmp/escape.txt"},
        ),
        dict(
            plan_id="bad-reserved",
            command=[sys.executable, str(script), "{dataset}", "{output_dir}/result.txt", "x"],
            outputs={"stdout.log": "result.txt"},
        ),
        dict(
            plan_id="bad-placeholder",
            command=[sys.executable, str(script), "{dataset}", "{unknown}/result.txt", "x"],
            outputs={"result.txt": "result.txt"},
        ),
        dict(
            plan_id="bad-format",
            command=[sys.executable, str(script), "{dataset!r}", "{output_dir}/result.txt", "x"],
            outputs={"result.txt": "result.txt"},
        ),
        dict(plan_id="bad-empty-command", command=[], outputs={"result.txt": "result.txt"}),
        dict(
            plan_id="bad-no-outputs",
            command=[sys.executable, str(script), "{dataset}", "{output_dir}/result.txt", "x"],
            outputs={},
        ),
        dict(
            plan_id="bad-timeout",
            command=[sys.executable, str(script), "{dataset}", "{output_dir}/result.txt", "x"],
            outputs={"result.txt": "result.txt"},
            timeout_seconds=0,
        ),
    ]
    for spec in bad_specs:
        plan_id = spec.pop("plan_id")
        with pytest.raises(ExperimentError):
            manager.register_plan(plan_id=plan_id, **common, **spec)
        assert not (manager.plans_dir / f"{plan_id}.json").exists()


def test_run_plan_records_success_artifacts_inventory_and_filters(tmp_path):
    dataset = _dataset(tmp_path)
    manager = ExperimentManager(tmp_path / "experiments")
    _register_good(manager, tmp_path, dataset)
    recorded = manager.run_plan("plan-good", experiment_id="exp-ok", code_version=dict(CODE_VERSION))
    assert recorded["status"] == "succeeded"
    assert recorded["error"] is None
    assert recorded["dataset_id"] == registered_dataset_id(manager, "plan-good")
    assert recorded["parameters"]["plan_id"] == "plan-good"
    assert recorded["parameters"]["tags"] == ["repro", "synthetic"]
    assert recorded["parameters"]["hypothesis"] == "managed synthetic hypothesis"
    exp_dir = Path(recorded["path"])
    for name in ("plan.json", "stdout.log", "stderr.log", "result.txt"):
        assert (exp_dir / "artifacts" / name).is_file()
    result_text = json.loads((exp_dir / "artifacts" / "result.txt").read_text(encoding="utf-8"))
    assert result_text["mode"] == "hello"
    assert result_text["dataset"] == dataset.name
    assert recorded["artifacts"]["result.txt"]["sha256"] == _sha(exp_dir / "artifacts" / "result.txt")
    assert recorded["artifacts"]["plan.json"]["sha256"] == manager.load_plan("plan-good")[1]
    assert manager.verify_experiment("exp-ok")["ok"] is True
    inventory = manager.verify_inventory()
    assert inventory["ok"] is True
    assert inventory["experiments"]["exp-ok"]["ok"] is True
    assert inventory["plans"] == ["plan-good"]
    filtered = manager.list_experiments(status="succeeded", plan_id="plan-good", tag="synthetic")
    assert [item["experiment_id"] for item in filtered] == ["exp-ok"]
    assert manager.list_experiments(status="failed") == []
    assert manager.list_experiments(tag="other") == []
    with pytest.raises(ExperimentError):
        manager.run_plan("plan-good", experiment_id="exp-ok", code_version=dict(CODE_VERSION))


def registered_dataset_id(manager: ExperimentManager, plan_id: str) -> str:
    return manager.load_plan(plan_id)[0]["dataset"]["dataset_id"]


def test_failure_archive_logs_failure_json_and_timeouts(tmp_path):
    dataset = _dataset(tmp_path)
    manager = ExperimentManager(tmp_path / "experiments")
    fail_script = _script(
        tmp_path,
        "fail.py",
        "import sys\nprint('stdout before failure')\nprint('stderr detail', file=sys.stderr)\nsys.exit(7)\n",
    )
    manager.register_plan(
        plan_id="plan-fail",
        name="failing-experiment",
        dataset=dataset,
        command=[sys.executable, str(fail_script), "{dataset}", "{output_dir}/result.txt"],
        outputs={"result.txt": "result.txt"},
        parameters={"reason": "intentional"},
        tags=["failure"],
        code_version=dict(CODE_VERSION),
        working_dir=tmp_path,
    )
    failed = manager.run_plan("plan-fail", experiment_id="exp-fail", code_version=dict(CODE_VERSION))
    assert failed["status"] == "failed"
    assert "exit" in (failed["error"] or "").lower()
    exp_dir = Path(failed["path"])
    detail = json.loads((exp_dir / "artifacts" / "failure.json").read_text(encoding="utf-8"))
    assert detail["failure_stage"] == "command_failed"
    assert detail["exit_code"] == 7
    assert detail["missing_outputs"] == ["result.txt"]
    assert "stdout before failure" in (exp_dir / "artifacts" / "stdout.log").read_text(encoding="utf-8")
    assert "stderr detail" in (exp_dir / "artifacts" / "stderr.log").read_text(encoding="utf-8")
    assert failed["parameters"]["failure_stage"] == "command_failed"
    assert manager.verify_experiment("exp-fail")["ok"] is True
    assert [item["experiment_id"] for item in manager.list_failures()] == ["exp-fail"]

    missing_script = _script(tmp_path, "missing.py", "print('ran but wrote nothing')\n")
    manager.register_plan(
        plan_id="plan-missing-output",
        name="missing-output",
        dataset=dataset,
        command=[sys.executable, str(missing_script), "{dataset}", "{output_dir}/result.txt"],
        outputs={"result.txt": "result.txt"},
        parameters={},
        code_version=dict(CODE_VERSION),
        working_dir=tmp_path,
    )
    missing = manager.run_plan(
        "plan-missing-output", experiment_id="exp-missing-output", code_version=dict(CODE_VERSION)
    )
    assert missing["status"] == "failed"
    missing_detail = json.loads((Path(missing["path"]) / "artifacts" / "failure.json").read_text(encoding="utf-8"))
    assert missing_detail["failure_stage"] == "output_missing"
    assert missing_detail["exit_code"] == 0

    sleep_script = _script(tmp_path, "sleep.py", "import time\ntime.sleep(3)\n")
    manager.register_plan(
        plan_id="plan-timeout",
        name="timeout-experiment",
        dataset=dataset,
        command=[sys.executable, str(sleep_script), "{dataset}", "{output_dir}/result.txt"],
        outputs={"result.txt": "result.txt"},
        parameters={},
        code_version=dict(CODE_VERSION),
        timeout_seconds=0.1,
        working_dir=tmp_path,
    )
    timed_out = manager.run_plan("plan-timeout", experiment_id="exp-timeout", code_version=dict(CODE_VERSION))
    assert timed_out["status"] == "failed"
    timeout_detail = json.loads((Path(timed_out["path"]) / "artifacts" / "failure.json").read_text(encoding="utf-8"))
    assert timeout_detail["failure_stage"] == "timeout"
    assert timeout_detail["timed_out"] is True
    missing_repro = manager.reproduce(
        "exp-missing-output",
        new_experiment_id="exp-missing-repro",
        code_version=dict(CODE_VERSION),
    )
    assert missing_repro["status"] == "failed"
    assert missing_repro["parameters"]["matched"] is True
    assert missing_repro["error"] == "declared outputs missing: result.txt"
    assert manager.verify_experiment("exp-missing-repro")["ok"] is True
    assert manager.verify_inventory()["ok"] is True
    assert {item["experiment_id"] for item in manager.list_failures()} == {
        "exp-fail",
        "exp-missing-output",
        "exp-missing-repro",
        "exp-timeout",
    }


def test_reproduce_matches_outputs_and_detects_mismatches(tmp_path):
    dataset = _dataset(tmp_path)
    manager = ExperimentManager(tmp_path / "experiments")
    _register_good(manager, tmp_path, dataset)
    original = manager.run_plan("plan-good", experiment_id="exp-origin", code_version=dict(CODE_VERSION))
    reproduced = manager.reproduce("exp-origin", new_experiment_id="exp-repro", code_version=dict(CODE_VERSION))
    assert reproduced["status"] == "succeeded"
    assert reproduced["parameters"]["matched"] is True
    assert reproduced["parameters"]["source_experiment_id"] == "exp-origin"
    receipt = json.loads((Path(reproduced["path"]) / "artifacts" / "reproduction.json").read_text(encoding="utf-8"))
    assert receipt["matched"] is True
    assert receipt["expected_outputs"]["result.txt"] == original["artifacts"]["result.txt"]["sha256"]
    assert receipt["actual_outputs"]["result.txt"] == receipt["expected_outputs"]["result.txt"]
    assert receipt["code_version_match"] is True
    assert manager.verify_experiment("exp-repro")["ok"] is True

    id_script = _script(
        tmp_path,
        "id.py",
        "import pathlib, sys\nout = pathlib.Path(sys.argv[2])\nout.write_text(sys.argv[3], encoding='utf-8')\n",
    )
    manager.register_plan(
        plan_id="plan-id-dependent",
        name="id-dependent",
        dataset=dataset,
        command=[sys.executable, str(id_script), "{dataset}", "{output_dir}/result.txt", "{experiment_id}"],
        outputs={"result.txt": "result.txt"},
        parameters={},
        code_version=dict(CODE_VERSION),
        working_dir=tmp_path,
    )
    manager.run_plan("plan-id-dependent", experiment_id="exp-a", code_version=dict(CODE_VERSION))
    mismatch = manager.reproduce("exp-a", new_experiment_id="exp-b", code_version=dict(CODE_VERSION))
    assert mismatch["status"] == "failed"
    assert mismatch["parameters"]["matched"] is False
    assert mismatch["parameters"]["failure_stage"] == "reproduction_mismatch"
    assert "reproduction_mismatch" in (mismatch["error"] or "")
    mismatch_dir = Path(mismatch["path"])
    assert (mismatch_dir / "artifacts" / "failure.json").is_file()
    mismatch_receipt = json.loads((mismatch_dir / "artifacts" / "reproduction.json").read_text(encoding="utf-8"))
    assert mismatch_receipt["matched"] is False
    assert mismatch_receipt["mismatches"][0]["field"] == "output.result.txt"
    assert manager.verify_experiment("exp-b")["ok"] is True

    with pytest.raises(ExperimentReproductionError):
        manager.reproduce(
            "exp-origin",
            new_experiment_id="exp-repro-2",
            code_version={"vcs": "test", "revision": "rev-2", "dirty": False},
        )
    version_mismatch = manager.reproduce(
        "exp-origin",
        new_experiment_id="exp-repro-3",
        code_version={"vcs": "test", "revision": "rev-2", "dirty": False},
        allow_code_version_mismatch=True,
    )
    assert version_mismatch["status"] == "failed"
    assert version_mismatch["parameters"]["matched"] is False
    assert version_mismatch["parameters"]["code_version_match"] is False
    assert "reproduction_mismatch" in (version_mismatch["error"] or "")
    assert manager.verify_experiment("exp-repro-3")["ok"] is True
    other_dataset = _dataset(tmp_path, subdir="other")
    with pytest.raises(ExperimentInputError):
        manager.reproduce(
            "exp-origin", new_experiment_id="exp-repro-4", dataset=other_dataset, code_version=dict(CODE_VERSION)
        )
    assert not (manager.store.experiments_dir / "exp-repro-4").exists()

    result_path = Path(original["path"]) / "artifacts" / "result.txt"
    os.chmod(result_path, 0o644)
    result_path.write_text("tampered\n", encoding="utf-8")
    with pytest.raises(ExperimentReproductionError):
        manager.reproduce("exp-origin", new_experiment_id="exp-repro-5", code_version=dict(CODE_VERSION))
    assert not (manager.store.experiments_dir / "exp-repro-5").exists()


def test_verify_inventory_and_experiment_store_detect_tampering(tmp_path):
    dataset = _dataset(tmp_path)
    manager = ExperimentManager(tmp_path / "experiments")
    _register_good(manager, tmp_path, dataset)
    recorded = manager.run_plan("plan-good", experiment_id="exp-ok", code_version=dict(CODE_VERSION))
    assert manager.verify_inventory()["ok"] is True

    exp_dir = Path(recorded["path"])
    os.chmod(exp_dir, 0o755)
    extra = exp_dir / "unexpected.txt"
    extra.write_text("not in manifest", encoding="utf-8")
    report = manager.verify_experiment("exp-ok")
    assert report["ok"] is False
    assert any(item["code"] == "experiment_unexpected_file" for item in report["errors"])
    extra.unlink()
    os.chmod(exp_dir, 0o555)
    assert manager.verify_experiment("exp-ok")["ok"] is True

    plan_file = manager.plans_dir / "plan-good.json"
    old_mode = stat.S_IMODE(plan_file.stat().st_mode)
    os.chmod(plan_file, 0o644)
    plan_file.write_text(plan_file.read_text(encoding="utf-8") + " ", encoding="utf-8")
    os.chmod(plan_file, old_mode)
    assert manager.verify_plan("plan-good")["ok"] is False
    inventory = manager.verify_inventory()
    assert inventory["ok"] is False
    assert any(item["code"].startswith("plan_") for item in inventory["errors"])

    # A snapshot directory that is absent from the audit is an inventory orphan.
    orphan = ExperimentStore(tmp_path / "orphan-root")
    _register_good(ExperimentManager(tmp_path / "orphan-root"), tmp_path, dataset)
    orphan.experiments_dir.mkdir(parents=True, exist_ok=True)
    (orphan.experiments_dir / "orphan-exp").mkdir()
    orphan_report = ExperimentManager(tmp_path / "orphan-root").verify_inventory()
    assert orphan_report["ok"] is False
    assert any(item["code"] == "experiment_orphan_directory" for item in orphan_report["errors"])


def test_cli_register_run_failures_show_verify_and_reproduce(tmp_path, capsys):
    dataset = _dataset(tmp_path)
    root = tmp_path / "experiments"
    script = _script(tmp_path, "cli_run.py", GOOD_SCRIPT)
    spec_path = tmp_path / "plan.json"
    spec_path.write_text(
        json.dumps(
            {
                "plan_id": "plan-cli",
                "name": "cli-experiment",
                "hypothesis": "cli hypothesis",
                "protocol": "cli-protocol",
                "tags": ["cli"],
                "dataset": str(dataset),
                "command": [sys.executable, str(script), "{dataset}", "{output_dir}/result.txt", "cli"],
                "outputs": {"result.txt": "result.txt"},
                "parameters": {"k": 1},
                "working_dir": str(tmp_path),
                "code_version": CODE_VERSION,
            }
        ),
        encoding="utf-8",
    )
    assert experiments_cli.main(["register", "--root", str(root), "--spec", str(spec_path)]) == 0
    registered = json.loads(capsys.readouterr().out)
    assert registered["ok"] is True and registered["plan"]["plan_id"] == "plan-cli"

    assert (
        experiments_cli.main(
            [
                "run",
                "--root",
                str(root),
                "--plan-id",
                "plan-cli",
                "--experiment-id",
                "exp-cli",
                "--code-version-json",
                json.dumps(CODE_VERSION),
            ]
        )
        == 0
    )
    run_out = json.loads(capsys.readouterr().out)
    assert run_out["ok"] is True and run_out["experiment"]["status"] == "succeeded"

    assert experiments_cli.main(["list", "--root", str(root), "--tag", "cli"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [item["experiment_id"] for item in listed["experiments"]] == ["exp-cli"]
    assert experiments_cli.main(["show", "--root", str(root), "--experiment-id", "exp-cli"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["experiment"]["experiment_id"] == "exp-cli"
    assert experiments_cli.main(["verify", "--root", str(root)]) == 0
    verified = json.loads(capsys.readouterr().out)
    assert verified["ok"] is True

    assert (
        experiments_cli.main(
            [
                "reproduce",
                "--root",
                str(root),
                "--experiment-id",
                "exp-cli",
                "--new-experiment-id",
                "exp-cli-repro",
                "--code-version-json",
                json.dumps(CODE_VERSION),
            ]
        )
        == 0
    )
    repro = json.loads(capsys.readouterr().out)
    assert repro["ok"] is True and repro["experiment"]["parameters"]["matched"] is True

    fail_script = _script(tmp_path, "cli_fail.py", "import sys\nsys.exit(4)\n")
    fail_spec = tmp_path / "fail-plan.json"
    fail_spec.write_text(
        json.dumps(
            {
                "plan_id": "plan-cli-fail",
                "name": "cli-failing",
                "dataset": str(dataset),
                "command": [sys.executable, str(fail_script)],
                "outputs": {"none.txt": "none.txt"},
                "parameters": {},
                "working_dir": str(tmp_path),
                "code_version": CODE_VERSION,
            }
        ),
        encoding="utf-8",
    )
    assert experiments_cli.main(["register", "--root", str(root), "--spec", str(fail_spec)]) == 0
    capsys.readouterr()
    assert (
        experiments_cli.main(
            [
                "run",
                "--root",
                str(root),
                "--plan-id",
                "plan-cli-fail",
                "--experiment-id",
                "exp-cli-fail",
                "--code-version-json",
                json.dumps(CODE_VERSION),
            ]
        )
        == 1
    )
    failed = json.loads(capsys.readouterr().out)
    assert failed["ok"] is False and failed["experiment"]["status"] == "failed"
    assert experiments_cli.main(["failures", "--root", str(root)]) == 0
    failures = json.loads(capsys.readouterr().out)
    assert [item["experiment_id"] for item in failures["failures"]] == ["exp-cli-fail"]


def test_registry_metadata_tampering_and_unexpected_entries_are_detected(tmp_path):
    dataset = _dataset(tmp_path)
    manager = ExperimentManager(tmp_path / "registry-tamper")
    _register_good(manager, tmp_path, dataset)
    recorded = manager.run_plan("plan-good", experiment_id="exp-registry", code_version=dict(CODE_VERSION))
    assert manager.verify_inventory()["ok"] is True

    registry_path = manager.registry_path
    lines = [json.loads(line) for line in registry_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for entry in lines:
        if entry.get("event") == "experiment_recorded":
            entry["dataset_id"] = "tampered-dataset-id"
    registry_path.write_text(
        "".join(json.dumps(entry, sort_keys=True) + "\n" for entry in lines),
        encoding="utf-8",
    )
    report = manager.verify_experiment("exp-registry")
    assert report["ok"] is False
    assert any(item["code"] == "registry_dataset_mismatch" for item in report["errors"])
    assert manager.verify_inventory()["ok"] is False

    rogue = manager.plans_dir / "rogue.txt"
    rogue.write_text("unexpected\n", encoding="utf-8")
    inventory = manager.verify_inventory()
    assert any(item["code"] == "plan_unexpected_file" for item in inventory["errors"])
    rogue.unlink()

    os.chmod(Path(recorded["path"]) / "artifacts", 0o755)
    unexpected_dir = Path(recorded["path"]) / "artifacts" / "extra-dir"
    unexpected_dir.mkdir()
    os.chmod(Path(recorded["path"]) / "artifacts", 0o555)
    extra_dir_report = manager.verify_experiment("exp-registry")
    assert any(item["code"] == "experiment_unexpected_file" for item in extra_dir_report["errors"])


def test_unmanaged_legacy_snapshot_is_listed_and_verified_without_plan(tmp_path):
    dataset = _dataset(tmp_path)
    root = tmp_path / "legacy-root"
    store = ExperimentStore(root)
    store.record(
        experiment_id="exp-legacy",
        name="legacy-snapshot",
        dataset=dataset,
        status="failed",
        command=["python", "-c", "raise SystemExit(1)"],
        parameters={"legacy": True},
        code_version={"commit": "legacy"},
        error="legacy failure",
    )
    manager = ExperimentManager(root)
    assert [item["experiment_id"] for item in manager.list_experiments()] == ["exp-legacy"]
    assert [item["experiment_id"] for item in manager.list_failures()] == ["exp-legacy"]
    assert manager.verify_experiment("exp-legacy")["ok"] is True
    inventory = manager.verify_inventory()
    assert inventory["ok"] is True
    assert inventory["experiments"]["exp-legacy"]["status"] == "failed"
