"""Manual reports and their verification require the installed engine sources."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path

import pytest
from _dual_engine_archive_support import observation_writer  # noqa: F401
from _research_validation_support import build_c13_dataset

from qp.research import dualengine, validation
from qp.research.dualengine import common
from qp.research.freeze import open_frozen_dataset
from qp.signals.return_convention import RETURN_CONVENTION_VERSION

BACKEND = Path(__file__).resolve().parents[1]
CURRENT = BACKEND / "qp/research/validation"
DAY = dt.date(2026, 12, 30)


def independent_identity(directory):
    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    legacy = {
        "quality_analysis": "phase3-quality-20261210",
        "net_income_compare": "phase4-profit-candidates-20261210",
        "run_phase4_comparison": "phase4-profit-candidates-20261210",
        "c13_evaluation": "phase5-rotation-20261210",
    }
    scripts = BACKEND.parents[1] / "research"
    modules = {f"qp/research/validation/{p.name}": digest(p) for p in directory.glob("*.py")}
    modules["qp/signals/return_convention.py"] = digest(BACKEND / "qp/signals/return_convention.py")
    material = {
        "return_convention": RETURN_CONVENTION_VERSION,
        "modules": modules,
        "legacy_engines": {k: digest(scripts / subdir / f"{k}.py") for k, subdir in legacy.items()},
    }
    raw = json.dumps(material, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    return dict(material, fingerprint_sha256=hashlib.sha256(raw).hexdigest())


@pytest.mark.assets
def test_current_engine_identity_matches_independent_source_digest():
    identity = independent_identity(CURRENT)
    assert identity == dualengine.engine_fingerprint()
    assert len(identity["legacy_engines"]) == 4
    for module in (
        validation.runner,
        validation.runner_c13,
        validation.python_engine,
        validation.python_c13,
        validation.sql_c3,
        validation.sql_c13,
    ):
        assert Path(module.__file__).resolve().parent == CURRENT
    common.verify_engine_imports(identity)


@pytest.fixture(scope="module")
def synthetic(tmp_path_factory):
    f = build_c13_dataset(
        tmp_path_factory.mktemp("engine-binding"),
        start=dt.date(2026, 7, 1),
        prehistory_start=dt.date(2025, 1, 2),
        end=DAY,
        include_closed_days=True,
    )
    return open_frozen_dataset(f["out_dir"])


def test_writer_and_reader_use_current_engines(synthetic, tmp_path, monkeypatch):
    from qp.research.dualengine import evidence

    calls = []

    def trace(module, name):
        fn = getattr(module, name)

        def wrapped(*args, **kwargs):
            calls.append(name)
            return fn(*args, **kwargs)

        monkeypatch.setattr(module, name, wrapped)

    for module, name in [
        (validation, "run_c3_reconciliation"),
        (validation, "run_c13_reconciliation"),
        (validation.runner, "run_c3_sql"),
        (validation.runner_c13, "run_c13_sql"),
        (evidence, "run_c3_python"),
        (evidence, "run_c13_python"),
        (evidence, "reconcile_results"),
    ]:
        trace(module, name)
    root = tmp_path / "current"
    result = dualengine.run_observation(synthetic, root=root)
    assert result["status"] == "succeeded", result["error"]
    assert result["parameters"]["engine"] == independent_identity(CURRENT)
    assert set(calls) == {
        "run_c3_reconciliation",
        "run_c13_reconciliation",
        "run_c3_sql",
        "run_c13_sql",
        "run_c3_python",
        "run_c13_python",
        "reconcile_results",
    }
    calls.clear()
    assert dualengine.verify_observations(root)["ok"]
    assert set(calls) == {"run_c3_python", "run_c13_python", "reconcile_results"}
    assert not (root / "natural_claims").exists()


@pytest.mark.parametrize("trigger", ["manual", "natural"])
@pytest.mark.parametrize("component", ["module", "script", "convention", "version"])
def test_other_engine_is_rejected_before_replaying_any_report(
    synthetic, tmp_path, write_observation, monkeypatch, component, trigger
):
    root = tmp_path / "other"
    other = independent_identity(CURRENT)
    if component == "module":
        other["modules"]["qp/research/validation/compare.py"] = "0" * 64
    elif component == "script":
        other["legacy_engines"]["quality_analysis"] = "0" * 64
    elif component == "convention":
        other["modules"]["qp/signals/return_convention.py"] = "0" * 64
    else:
        other["return_convention"] = "other"
    other.pop("fingerprint_sha256")
    other["fingerprint_sha256"] = hashlib.sha256(common.canonical_json_bytes(other)).hexdigest()
    write_observation(root, DAY, frozen=synthetic, engine=other, trigger=trigger)

    def wrong(*args, **kwargs):
        pytest.fail("current engine used to replay an incompatible report")

    monkeypatch.setattr("qp.research.dualengine.store.verify_report_evidence", wrong)
    verified = dualengine.verify_observations(root)
    assert not verified["ok"]
    assert {e["code"] for e in verified["errors"]} == {"engine_version_changed"}
    assert "different engine sources" in verified["errors"][0]["message"]


@pytest.mark.parametrize("failure", ["module_cache", "missing_root", "shadowed_module", "missing_script"])
def test_unavailable_or_shadowed_sources_stop_writes_and_verification(
    synthetic, tmp_path, monkeypatch, failure, write_observation
):
    existing = tmp_path / "existing"
    write_observation(existing, DAY, frozen=synthetic)
    if failure == "module_cache":
        monkeypatch.setattr(validation.common, "_MODULE_CACHE", {})
    elif failure == "missing_root":

        def unavailable():
            raise validation.ValidationEngineError("missing archive")

        monkeypatch.setattr(validation.common, "research_root", unavailable)
    elif failure == "missing_script":
        monkeypatch.setattr(validation.common, "engine_version_hashes", lambda: {})
    else:
        monkeypatch.setattr(validation, "runner", validation.runner_c13)
    root = tmp_path / "never-created"
    with pytest.raises(dualengine.DualEngineInputError):
        dualengine.run_observation(synthetic, root=root)
    assert not root.exists()
    verified = dualengine.verify_observations(existing)
    assert not verified["ok"]
    assert "engine_unavailable" in {e["code"] for e in verified["errors"]}
