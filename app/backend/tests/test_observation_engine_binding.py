"""The original observation protocol must run and replay its actual frozen code."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import runpy
from pathlib import Path

import pytest
from _dual_engine_archive_support import observation_writer  # noqa: F401
from _dual_engine_provenance_support import make_provenance
from _research_validation_support import build_c13_dataset

from qp.research import dualengine, validation
from qp.research.dualengine import common
from qp.research.freeze import open_frozen_dataset
from qp.signals.return_convention import RETURN_CONVENTION_VERSION

BACKEND = Path(__file__).resolve().parents[1]
FROZEN = BACKEND / "qp/research/dualengine/validation_20261223"
DAY = dt.date(2026, 12, 30)
START = dt.date(2026, 12, 23)
END = dt.date(2027, 1, 6)
PIN = "16192f48780c9b8a25e4ec11fdcee4ac43959e5f0ec97a1e1260c4b8a52809e8"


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
def test_reader_and_writer_use_same_exact_sources_and_preserve_current_validation():
    baseline = independent_identity(FROZEN)
    assert len(baseline["modules"]) == 20
    reader = runpy.run_path(str(BACKEND.parent / "deploy/observation/daily-check.py"))
    assert baseline["fingerprint_sha256"] == PIN == reader["fp"]
    assert reader["engine_fingerprint"]() == baseline == dualengine.engine_fingerprint()
    current = independent_identity(BACKEND / "qp/research/validation")
    for day in (START, DAY, END):
        assert dualengine.engine_fingerprint(observed_on=day) == baseline
        assert dualengine.engine_fingerprint(observed_on=day, trigger="manual") == current
    for day in (START - dt.timedelta(days=1), END + dt.timedelta(days=1)):
        assert dualengine.engine_fingerprint(observed_on=day) == current
    frozen = common.validation_package(frozen=True)
    assert validation is common.validation_package(frozen=False)
    assert validation is not frozen and hasattr(validation.sql_c13, "_required_row")
    for module in (
        frozen.runner,
        frozen.runner_c13,
        frozen.python_engine,
        frozen.python_c13,
        frozen.sql_c3,
        frozen.sql_c13,
    ):
        assert Path(module.__file__).resolve().parent == FROZEN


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


def record(dataset, root):
    return dualengine.run_observation(
        dataset,
        root=root,
        trigger="natural",
        calendar=dualengine.calendar_from_dataset(dataset),
        now=dt.datetime.combine(DAY, dt.time(18, 30, 30), tzinfo=common.CST),
        schedule_provenance=make_provenance(DAY),
    )


def test_isolated_writer_and_reader_execute_both_frozen_engines(synthetic, tmp_path, monkeypatch):
    frozen = common.validation_package(frozen=True)
    calls = []

    def trace(module, name):
        fn = getattr(module, name)

        def wrapped(*args, **kwargs):
            calls.append(name)
            return fn(*args, **kwargs)

        monkeypatch.setattr(module, name, wrapped)

    def wrong(*args, **kwargs):
        pytest.fail("current engine used for the frozen window")

    for name in ("run_c3_reconciliation", "run_c13_reconciliation"):
        monkeypatch.setattr(validation, name, wrong)
        trace(frozen, name)
    for module, name in [
        (frozen.runner, "run_c3_sql"),
        (frozen.runner_c13, "run_c13_sql"),
        (frozen.python_engine, "run_c3_python"),
        (frozen.python_c13, "run_c13_python"),
        (frozen, "reconcile_results"),
    ]:
        trace(module, name)
    root = tmp_path / "isolation"
    result = record(synthetic, root)
    assert result["status"] == "succeeded", result["error"]
    assert result["parameters"]["engine"] == independent_identity(FROZEN)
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
    with pytest.raises(dualengine.ObservationConflictError):
        record(synthetic, root)


@pytest.mark.parametrize("problem", ["sql_c13.py", "return_convention.py", "legacy", "missing", "unexpected"])
def test_any_drift_fails_before_writing_a_claim(synthetic, tmp_path, monkeypatch, problem):
    original = common.sha256_file
    frozen = common.validation_package(frozen=True)
    if problem == "legacy":
        monkeypatch.setattr(frozen.common, "engine_version_hashes", lambda: {})
    elif problem in ("missing", "unexpected"):
        glob = Path.glob

        def changed(path, pattern):
            files = list(glob(path, pattern))
            if path == FROZEN and pattern == "*.py":
                if problem == "missing":
                    files.remove(FROZEN / "compare.py")
                else:
                    files.append(Path(__file__))
            return iter(files)

        monkeypatch.setattr(Path, "glob", changed)
    else:
        monkeypatch.setattr(common, "sha256_file", lambda path: "0" * 64 if path.name == problem else original(path))
    root = tmp_path / "never-created"
    with pytest.raises(dualengine.DualEngineInputError, match="engine changed"):
        record(synthetic, root)
    assert not root.exists()


@pytest.mark.parametrize("failure", ["module_cache", "missing_root", "shadowed_module"])
def test_broken_imports_leave_the_natural_day_unclaimed(synthetic, tmp_path, monkeypatch, failure):
    frozen = common.validation_package(frozen=True)
    if failure == "module_cache":
        monkeypatch.setattr(frozen.common, "_MODULE_CACHE", {})
    elif failure == "missing_root":

        def unavailable():
            raise frozen.ValidationEngineError("missing archive")

        monkeypatch.setattr(frozen.common, "research_root", unavailable)
    else:
        monkeypatch.setattr(frozen, "runner", validation.runner)
    root = tmp_path / "unclaimed"
    with pytest.raises(dualengine.DualEngineInputError, match="legacy research|unexpected source"):
        record(synthetic, root)
    assert not root.exists()


def test_a_wrong_but_self_consistent_first_record_cannot_pass_a_subwindow(
    synthetic, tmp_path, write_observation, monkeypatch
):
    root = tmp_path / "foreign"
    other = independent_identity(BACKEND / "qp/research/validation")
    write_observation(root, DAY, frozen=synthetic, engine=other)

    def wrong(*args, **kwargs):
        pytest.fail("mismatched archive selected the current implementation")

    monkeypatch.setattr(validation, "reconcile_results", wrong)
    verified = dualengine.verify_observations(root)
    assert not verified["ok"]
    assert "engine_version_changed" in {e["code"] for e in verified["errors"]}
    for start in (None, DAY):
        result = dualengine.evaluate_window(
            root, calendar=dualengine.calendar_from_dataset(synthetic), start=start, as_of=DAY
        )
        assert result["status"] == "failed" and not result["observed_days"]
        assert "engine_version_changed" in result["failed_days"][0]["errors"]


def test_manual_research_within_window_still_uses_current_sources(synthetic, tmp_path, monkeypatch):
    def wrong(*args, **kwargs):
        pytest.fail("manual run used the natural window engine")

    frozen = common.validation_package(frozen=True)
    for name in ("run_c3_reconciliation", "run_c13_reconciliation", "reconcile_results"):
        monkeypatch.setattr(frozen, name, wrong)
    root = tmp_path / "manual"
    result = dualengine.run_observation(
        synthetic, root=root, trigger="manual", calendar=dualengine.calendar_from_dataset(synthetic)
    )
    assert result["status"] == "succeeded", result["error"]
    assert result["parameters"]["engine"] == independent_identity(BACKEND / "qp/research/validation")
    assert dualengine.verify_observations(root)["ok"]
    assert not list(root.glob("natural_claims/*.json"))
    summary = dualengine.evaluate_window(
        root, calendar=dualengine.calendar_from_dataset(synthetic), start=DAY, as_of=DAY
    )
    assert not summary["observed_days"]
