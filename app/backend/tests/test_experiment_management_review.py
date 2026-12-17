"""Independent-review counterexample regressions for experiment management."""

from __future__ import annotations

import hashlib
import json
import os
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
from qp.research.freeze import ExperimentStore, build_frozen_dataset  # noqa: E402

CODE_VERSION = {"vcs": "test", "revision": "rev-1", "dirty": False}
GOOD_SCRIPT = """
import json
import pathlib
import sys

dataset = pathlib.Path(sys.argv[1])
out = pathlib.Path(sys.argv[2])
out.write_text(json.dumps({"dataset": dataset.name}, sort_keys=True) + "\\n", encoding="utf-8")
"""


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _dataset(tmp_path: Path, subdir: str = "review") -> Path:
    source = build_source(tmp_path, subdir=subdir)
    return build_frozen_dataset(**build_args(source, tmp_path / f"{subdir}-frozen")).path


def _script(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _register_and_run(tmp_path: Path, root: Path, dataset: Path, *, exp_id: str = "exp-review"):
    manager = ExperimentManager(root)
    script = _script(tmp_path, "good-review.py", GOOD_SCRIPT)
    manager.register_plan(
        plan_id="plan-review",
        name="review-plan",
        dataset=dataset,
        command=[sys.executable, str(script), "{dataset}", "{output_dir}/result.txt"],
        outputs={"result.txt": "result.txt"},
        parameters={"lookback": 20},
        code_version=dict(CODE_VERSION),
        working_dir=tmp_path,
    )
    recorded = manager.run_plan("plan-review", experiment_id=exp_id, code_version=dict(CODE_VERSION))
    assert recorded["status"] == "succeeded"
    return manager, recorded


def _unlock_experiment(recorded: dict) -> Path:
    exp_dir = Path(recorded["path"])
    os.chmod(exp_dir, 0o755)
    os.chmod(exp_dir / "artifacts", 0o755)
    os.chmod(exp_dir / "experiment.json", 0o644)
    for name in recorded["artifacts"]:
        path = exp_dir / "artifacts" / name
        if path.exists():
            os.chmod(path, 0o644)
    return exp_dir


def test_symlinked_output_directory_and_file_are_rejected(tmp_path):
    dataset = _dataset(tmp_path)
    external = tmp_path / "outside"
    external.mkdir()
    (external / "result.txt").write_text("OUTSIDE-SECRET\n", encoding="utf-8")
    attack_dir = _script(
        tmp_path,
        "attack_dir.py",
        "import os, pathlib, shutil, sys\n"
        "out = pathlib.Path(sys.argv[1]); ext = pathlib.Path(sys.argv[2])\n"
        "shutil.rmtree(out); os.symlink(ext, out)\n",
    )
    manager = ExperimentManager(tmp_path / "experiments")
    manager.register_plan(
        plan_id="plan-attack-dir",
        name="attack-dir",
        dataset=dataset,
        command=[sys.executable, str(attack_dir), "{output_dir}", str(external)],
        outputs={"result.txt": "result.txt"},
        parameters={},
        code_version=dict(CODE_VERSION),
        working_dir=tmp_path,
    )
    recorded = manager.run_plan("plan-attack-dir", experiment_id="exp-attack-dir", code_version=dict(CODE_VERSION))
    assert recorded["status"] == "failed"
    assert recorded["parameters"]["failure_stage"] == "output_invalid"
    assert "result.txt" not in recorded["artifacts"]
    assert "OUTSIDE-SECRET" not in (Path(recorded["path"]) / "artifacts" / "failure.json").read_text(encoding="utf-8")
    assert manager.verify_experiment("exp-attack-dir")["ok"] is True

    attack_file = _script(
        tmp_path,
        "attack_file.py",
        "import os, pathlib, shutil, sys\n"
        "out = pathlib.Path(sys.argv[1]); ext = pathlib.Path(sys.argv[2])\n"
        "os.symlink(ext / 'result.txt', out / 'result.txt')\n",
    )
    manager.register_plan(
        plan_id="plan-attack-file",
        name="attack-file",
        dataset=dataset,
        command=[sys.executable, str(attack_file), "{output_dir}", str(external)],
        outputs={"result.txt": "result.txt"},
        parameters={},
        code_version=dict(CODE_VERSION),
        working_dir=tmp_path,
    )
    file_failed = manager.run_plan("plan-attack-file", experiment_id="exp-attack-file", code_version=dict(CODE_VERSION))
    assert file_failed["status"] == "failed"
    assert file_failed["parameters"]["failure_stage"] == "output_invalid"
    assert "result.txt" not in file_failed["artifacts"]


def test_symlinked_experiment_metadata_and_directory_are_rejected(tmp_path):
    dataset = _dataset(tmp_path)
    manager, recorded = _register_and_run(tmp_path, tmp_path / "experiments", dataset)
    exp_dir = _unlock_experiment(recorded)
    external_metadata = tmp_path / "outside-experiment.json"
    os.chmod(exp_dir / "experiment.json", 0o444)
    exp_dir.chmod(0o755)
    (exp_dir / "experiment.json").rename(external_metadata)
    os.symlink(external_metadata, exp_dir / "experiment.json")
    store_report = manager.store.verify_experiment("exp-review")
    assert store_report["ok"] is False
    assert any(item["code"] in {"experiment_file_symlink", "experiment_invalid"} for item in store_report["errors"])
    manager_report = manager.verify_experiment("exp-review")
    assert manager_report["ok"] is False
    assert manager.verify_inventory()["ok"] is False

    # Directory symlink at the experiment slot.
    manager2, recorded2 = _register_and_run(tmp_path, tmp_path / "experiments2", dataset, exp_id="exp-dir")
    exp_dir2 = _unlock_experiment(recorded2)
    moved = tmp_path / "moved-exp-dir"
    exp_dir2.rename(moved)
    os.symlink(moved, exp_dir2)
    assert manager2.store.verify_experiment("exp-dir")["ok"] is False
    assert manager2.verify_experiment("exp-dir")["ok"] is False
    assert manager2.verify_inventory()["ok"] is False


def test_stripping_managed_markers_with_stale_registry_event_is_detected(tmp_path):
    dataset = _dataset(tmp_path)
    manager, recorded = _register_and_run(tmp_path, tmp_path / "experiments", dataset)
    exp_dir = _unlock_experiment(recorded)
    result_path = exp_dir / "artifacts" / "result.txt"
    result_path.write_text("changed content\n", encoding="utf-8")
    metadata_path = exp_dir / "experiment.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["artifacts"]["result.txt"]["sha256"] = _sha(result_path)
    metadata["artifacts"]["result.txt"]["bytes"] = result_path.stat().st_size
    metadata["parameters"] = {"lookback": 20}
    raw = (json.dumps(metadata, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    metadata_path.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    audit_path = manager.store.audit_path
    audit_lines = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for entry in audit_lines:
        if entry.get("experiment_id") == "exp-review":
            entry["record_sha256"] = digest
    audit_path.write_text("".join(json.dumps(entry, sort_keys=True) + "\n" for entry in audit_lines), encoding="utf-8")
    assert manager.store.verify_experiment("exp-review")["ok"] is True
    report = manager.verify_experiment("exp-review")
    assert report["ok"] is False
    codes = {item["code"] for item in report["errors"]}
    assert "managed_metadata_invalid" in codes
    assert "registry_record_hash_mismatch" in codes
    assert manager.verify_inventory()["ok"] is False


def test_malformed_audit_and_bogus_registry_events_are_detected_and_cli_is_json(tmp_path, capsys):
    dataset = _dataset(tmp_path)
    root = tmp_path / "legacy"
    store = ExperimentStore(root)
    store.record(
        experiment_id="exp-legacy",
        name="legacy",
        dataset=dataset,
        status="failed",
        command=["false"],
        parameters={},
        code_version={"commit": "legacy"},
        error="legacy failure",
    )
    manager = ExperimentManager(root)
    with manager.store.audit_path.open("a", encoding="utf-8") as handle:
        handle.write("{}\nnull\n")
    assert manager.store.verify_experiment("exp-legacy")["ok"] is False
    assert manager.verify_experiment("exp-legacy")["ok"] is False
    assert manager.verify_inventory()["ok"] is False
    with pytest.raises(ExperimentError):
        manager.list_experiments()
    assert experiments_cli.main(["failures", "--root", str(root)]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False

    root2 = tmp_path / "legacy-registry"
    store2 = ExperimentStore(root2)
    store2.record(
        experiment_id="exp-legacy2",
        name="legacy2",
        dataset=dataset,
        status="failed",
        command=["false"],
        parameters={},
        code_version={"commit": "legacy"},
        error="legacy failure",
    )
    bogus = {
        "event": "experiment_recorded",
        "experiment_id": "exp-legacy2",
        "plan_id": "bogus-plan",
        "plan_sha256": "0" * 64,
        "status": "succeeded",
        "record_sha256": "f" * 64,
        "dataset_id": "wrong",
        "dataset_manifest_sha256": "0" * 64,
        "kind": "experiment",
        "created_at": "2020-01-01T00:00:00+00:00",
        "error": None,
        "matched": None,
        "source_experiment_id": None,
        "format": "qp-research-experiment-registry",
        "schema_version": "1.0",
    }
    (root2 / "registry.jsonl").write_text(
        json.dumps(bogus, sort_keys=True) + "\n" + json.dumps(bogus, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    manager2 = ExperimentManager(root2)
    assert manager2.verify_experiment("exp-legacy2")["ok"] is False
    assert manager2.verify_inventory()["ok"] is False


def test_root_boundary_symlinks_are_rejected(tmp_path):
    dataset = _dataset(tmp_path)
    root = tmp_path / "experiments"
    root.mkdir()
    outside = tmp_path / "outside-plans"
    outside.mkdir()
    os.symlink(outside, root / "plans")
    manager = ExperimentManager(root)
    script = _script(tmp_path, "root-symlink.py", GOOD_SCRIPT)
    with pytest.raises(ExperimentError):
        manager.register_plan(
            plan_id="plan-escape",
            name="escape",
            dataset=dataset,
            command=[sys.executable, str(script), "{dataset}", "{output_dir}/result.txt"],
            outputs={"result.txt": "result.txt"},
            parameters={},
            code_version=dict(CODE_VERSION),
            working_dir=tmp_path,
        )
    assert not (outside / "plan-escape.json").exists()

    manager2, recorded = _register_and_run(tmp_path, tmp_path / "experiments-ok", dataset)
    registry = manager2.registry_path
    external_registry = tmp_path / "external-registry.jsonl"
    external_registry.write_bytes(registry.read_bytes())
    before_size = external_registry.stat().st_size
    registry.unlink()
    os.symlink(external_registry, registry)
    assert manager2.verify_experiment("exp-review")["ok"] is False
    with pytest.raises(ExperimentError):
        manager2.reproduce("exp-review", new_experiment_id="exp-nope", code_version=dict(CODE_VERSION))
    assert external_registry.stat().st_size == before_size


def test_control_characters_and_large_timeout_rejected_before_writes(tmp_path):
    dataset = _dataset(tmp_path)
    manager = ExperimentManager(tmp_path / "experiments")
    script = _script(tmp_path, "reject.py", GOOD_SCRIPT)
    common = dict(
        name="bad",
        command=[sys.executable, str(script), "{dataset}", "{output_dir}/result.txt"],
        outputs={"result.txt": "result.txt"},
        parameters={},
        code_version=dict(CODE_VERSION),
        working_dir=tmp_path,
    )
    with pytest.raises(ExperimentError):
        manager.register_plan(plan_id="plan-ctrl", dataset=dataset, hypothesis="bad\x00hypothesis", **common)
    with pytest.raises(ExperimentError):
        manager.register_plan(plan_id="plan-timeout", dataset=dataset, timeout_seconds=1e308, **common)
    with pytest.raises(ExperimentInputError):
        manager.register_plan(plan_id="plan-dataset-none", dataset=None, **common)
    assert not manager.plans_dir.exists() or not list(manager.plans_dir.iterdir())
    assert not manager.registry_path.exists() or not manager.registry_path.read_text(encoding="utf-8").strip()


def test_reproduce_requires_full_manager_source_verification(tmp_path):
    dataset = _dataset(tmp_path)
    manager, recorded = _register_and_run(tmp_path, tmp_path / "experiments", dataset)
    plan_file = manager.plans_dir / "plan-review.json"
    os.chmod(plan_file, 0o644)
    plan_file.write_text(plan_file.read_text(encoding="utf-8") + " ", encoding="utf-8")
    assert manager.verify_experiment("exp-review")["ok"] is False
    with pytest.raises(ExperimentReproductionError):
        manager.reproduce("exp-review", new_experiment_id="exp-review2", code_version=dict(CODE_VERSION))
    assert not (manager.store.experiments_dir / "exp-review2").exists()


def test_legacy_nonfinite_metadata_does_not_crash_cli(tmp_path, capsys):
    dataset = _dataset(tmp_path)
    root = tmp_path / "legacy-nan"
    store = ExperimentStore(root)
    store.record(
        experiment_id="exp-nan",
        name="legacy-nan",
        dataset=dataset,
        status="failed",
        command=["false"],
        parameters={"metric": float("nan")},
        code_version={"commit": "legacy"},
        error="legacy failure",
    )
    manager = ExperimentManager(root)
    assert manager.verify_experiment("exp-nan")["ok"] is False
    assert manager.verify_inventory()["ok"] is False
    assert experiments_cli.main(["show", "--root", str(root), "--experiment-id", "exp-nan"]) == 1
    shown = json.loads(capsys.readouterr().out)
    assert shown["ok"] is False
    assert experiments_cli.main(["list", "--root", str(root)]) == 1
    listed = json.loads(capsys.readouterr().out)
    assert listed["ok"] is False


def test_missing_root_inventory_and_symlinked_registry_read_are_errors(tmp_path):
    manager = ExperimentManager(tmp_path / "does-not-exist")
    report = manager.verify_inventory()
    assert report["ok"] is False
    assert any(item["code"] == "root_missing" for item in report["errors"])


def test_root_symlink_and_registry_format_tampering_are_rejected(tmp_path):
    dataset = _dataset(tmp_path)
    real_root = tmp_path / "real-root"
    real_root.mkdir()
    root_link = tmp_path / "root-link"
    os.symlink(real_root, root_link)
    linked = ExperimentManager(root_link)
    assert linked.verify_inventory()["ok"] is False
    assert any(item["code"] == "root_symlink" for item in linked.verify_inventory()["errors"])
    script = _script(tmp_path, "root-link.py", GOOD_SCRIPT)
    with pytest.raises(ExperimentError):
        linked.register_plan(
            plan_id="plan-link",
            name="link",
            dataset=dataset,
            command=[sys.executable, str(script), "{dataset}", "{output_dir}/result.txt"],
            outputs={"result.txt": "result.txt"},
            parameters={},
            code_version=dict(CODE_VERSION),
            working_dir=tmp_path,
        )
    assert not (real_root / "plans").exists()

    manager, recorded = _register_and_run(tmp_path, tmp_path / "experiments-format", dataset)
    registry_lines = manager.registry_path.read_text(encoding="utf-8").splitlines()
    first = json.loads(registry_lines[0])
    first["format"] = "forged-format"
    registry_lines[0] = json.dumps(first, sort_keys=True)
    os.chmod(manager.registry_path, 0o644)
    manager.registry_path.write_text("\n".join(registry_lines) + "\n", encoding="utf-8")
    assert manager.verify_plan("plan-review")["ok"] is False
    assert manager.verify_experiment("exp-review")["ok"] is False
    assert manager.verify_inventory()["ok"] is False


def test_plan_symlink_swap_during_run_never_copies_external_content(tmp_path):
    dataset = _dataset(tmp_path)
    root = tmp_path / "experiments-swap"
    manager = ExperimentManager(root)
    secret = tmp_path / "external-secret.txt"
    secret.write_text("TOP-SECRET-DO-NOT-ARCHIVE\n", encoding="utf-8")
    attack = _script(
        tmp_path,
        "swap-plan.py",
        "import os, pathlib, sys\n"
        "plan = pathlib.Path(sys.argv[1]); secret = pathlib.Path(sys.argv[2]); out = pathlib.Path(sys.argv[3])\n"
        "out.write_text('computed', encoding='utf-8')\n"
        "plan.unlink(); os.symlink(secret, plan)\n",
    )
    plan_path = root / "plans" / "plan-swap.json"
    manager.register_plan(
        plan_id="plan-swap",
        name="swap",
        dataset=dataset,
        command=[sys.executable, str(attack), str(plan_path), str(secret), "{output_dir}/result.txt"],
        outputs={"result.txt": "result.txt"},
        parameters={},
        code_version=dict(CODE_VERSION),
        working_dir=tmp_path,
    )
    with pytest.raises(ExperimentError):
        manager.run_plan("plan-swap", experiment_id="exp-swap", code_version=dict(CODE_VERSION))
    assert not (root / "experiments" / "exp-swap").exists()
    assert not any(path.name.startswith(".exp-") for path in root.iterdir())


def test_corrupted_plan_registration_event_blocks_run_before_execution(tmp_path):
    dataset = _dataset(tmp_path)
    root = tmp_path / "experiments-event"
    manager = ExperimentManager(root)
    marker = tmp_path / "executed-marker.txt"
    script = _script(
        tmp_path,
        "marker.py",
        "import pathlib, sys\npathlib.Path(sys.argv[1]).write_text('executed\n', encoding='utf-8')\n",
    )
    manager.register_plan(
        plan_id="plan-event",
        name="event",
        dataset=dataset,
        command=[sys.executable, str(script), str(marker)],
        outputs={"result.txt": "result.txt"},
        parameters={},
        hypothesis="original hypothesis",
        code_version=dict(CODE_VERSION),
        working_dir=tmp_path,
    )
    lines = [
        json.loads(line) for line in manager.registry_path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    plan_event = next(item for item in lines if item.get("event") == "plan_registered")
    plan_event.pop("name", None)
    plan_event["hypothesis"] = "changed"
    plan_event["created_at"] = "not-a-timestamp"
    os.chmod(manager.registry_path, 0o644)
    manager.registry_path.write_text(
        "".join(json.dumps(item, sort_keys=True) + "\n" for item in lines),
        encoding="utf-8",
    )
    assert manager.verify_plan("plan-event")["ok"] is False
    with pytest.raises(ExperimentError):
        manager.load_plan("plan-event")
    with pytest.raises(ExperimentError):
        manager.run_plan("plan-event", experiment_id="exp-event", code_version=dict(CODE_VERSION))
    assert not marker.exists()
    assert not (manager.store.experiments_dir / "exp-event").exists()


def test_malformed_utf8_and_unhashable_fields_return_structured_errors(tmp_path, capsys):
    dataset = _dataset(tmp_path)
    manager, recorded = _register_and_run(tmp_path, tmp_path / "experiments-utf8", dataset)
    os.chmod(manager.registry_path, 0o644)
    manager.registry_path.write_bytes(b"\xff\xfe\x00\n")
    assert manager.verify_plan("plan-review")["ok"] is False
    assert manager.verify_experiment("exp-review")["ok"] is False
    assert manager.verify_inventory()["ok"] is False

    legacy_utf8 = ExperimentManager(tmp_path / "legacy-utf8")
    legacy_utf8.store.record(
        experiment_id="exp-utf8",
        name="legacy",
        dataset=dataset,
        status="failed",
        command=["false"],
        parameters={},
        code_version={"commit": "legacy"},
        error="legacy failure",
    )
    os.chmod(legacy_utf8.store.audit_path, 0o644)
    legacy_utf8.store.audit_path.write_bytes(b"\xff\xfe\x00\n")
    assert legacy_utf8.verify_experiment("exp-utf8")["ok"] is False
    assert legacy_utf8.verify_inventory()["ok"] is False
    with pytest.raises(ExperimentError):
        legacy_utf8.list_experiments()
    assert experiments_cli.main(["failures", "--root", str(legacy_utf8.root)]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False

    manager_unhashable, _ = _register_and_run(
        tmp_path, tmp_path / "experiments-unhashable", dataset, exp_id="exp-unhashable"
    )
    lines = [
        json.loads(line)
        for line in manager_unhashable.registry_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    experiment_event = next(item for item in lines if item.get("event") == "experiment_recorded")
    experiment_event["kind"] = []
    experiment_event["status"] = {}
    os.chmod(manager_unhashable.registry_path, 0o644)
    manager_unhashable.registry_path.write_text(
        "".join(json.dumps(item, sort_keys=True) + "\n" for item in lines),
        encoding="utf-8",
    )
    report = manager_unhashable.verify_experiment("exp-unhashable")
    assert report["ok"] is False
    assert any(item["code"] == "registry_event_invalid" for item in report["errors"])
    assert manager_unhashable.verify_inventory()["ok"] is False

    root_meta = tmp_path / "legacy-meta-unhashable"
    store = ExperimentStore(root_meta)
    recorded_meta = store.record(
        experiment_id="exp-meta-bad",
        name="legacy-meta",
        dataset=dataset,
        status="failed",
        command=["false"],
        parameters={},
        code_version={"commit": "legacy"},
        error="legacy failure",
    )
    exp_dir = Path(recorded_meta["path"])
    os.chmod(exp_dir, 0o755)
    os.chmod(exp_dir / "experiment.json", 0o644)
    metadata = json.loads((exp_dir / "experiment.json").read_text(encoding="utf-8"))
    metadata["status"] = []
    raw = (json.dumps(metadata, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    (exp_dir / "experiment.json").write_bytes(raw)
    audit_path = store.audit_path
    os.chmod(audit_path, 0o644)
    audit_lines = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for entry in audit_lines:
        if entry.get("experiment_id") == "exp-meta-bad":
            entry["record_sha256"] = hashlib.sha256(raw).hexdigest()
    audit_path.write_text("".join(json.dumps(entry, sort_keys=True) + "\n" for entry in audit_lines), encoding="utf-8")
    manager_meta = ExperimentManager(root_meta)
    assert manager_meta.verify_experiment("exp-meta-bad")["ok"] is False
    assert manager_meta.verify_inventory()["ok"] is False
