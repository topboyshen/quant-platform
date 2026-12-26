"""Shared helpers for the independent validation engines and reconciler."""

from __future__ import annotations

import datetime as dt
import hashlib
import importlib
import math
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Protocol

import duckdb

from qp.research.freeze import FrozenDataset, Issue, open_frozen_dataset
from qp.research.freeze.source import sha256_file

from .parameters import C13_PARAMETERS


class SQLExecutor(Protocol):
    """Query interface shared by DuckDB and the frozen dataset's guarded connection."""

    def execute(self, query: str, /) -> duckdb.DuckDBPyConnection: ...


class ValidationError(Exception):
    def __init__(self, message: str, *, issues: tuple[Issue, ...] | list[Issue] = ()) -> None:
        super().__init__(message)
        self.issues = tuple(issues)


class ValidationInputError(ValidationError):
    pass


class ValidationEngineError(ValidationError):
    pass


def as_dataset(dataset: FrozenDataset | Path | str) -> FrozenDataset:
    if isinstance(dataset, FrozenDataset):
        return dataset
    if isinstance(dataset, (str, Path)):
        return open_frozen_dataset(Path(dataset))
    raise TypeError(f"unsupported dataset handle: {type(dataset)!r}")


def research_root() -> Path:
    start = Path(__file__).resolve()
    for parent in start.parents:
        if (parent / "research" / "phase4-profit-candidates-20261210").is_dir():
            return parent
    raise ValidationEngineError("research scripts directory is unavailable (release tree without research/)")


_MODULE_CACHE: dict[str, Any] | None = None


def research_modules() -> dict[str, Any]:
    global _MODULE_CACHE
    if _MODULE_CACHE is not None:
        return _MODULE_CACHE
    root = research_root()
    folders = (
        "phase2-longhistory-20261209",
        "phase3-quality-20261210",
        "phase4-profit-candidates-20261210",
        "phase5-rotation-20261210",
    )
    for folder in folders:
        path = str(root / "research" / folder)
        if path not in sys.path:
            sys.path.insert(0, path)
    modules = {
        "quality_analysis": importlib.import_module("quality_analysis"),
        "net_income_compare": importlib.import_module("net_income_compare"),
        "run_phase4_comparison": importlib.import_module("run_phase4_comparison"),
        "c13_evaluation": importlib.import_module("c13_evaluation"),
    }
    _MODULE_CACHE = modules
    return modules


def engine_version_hashes() -> dict[str, str]:
    root = research_root()
    paths = {
        "quality_analysis": root / "research" / "phase3-quality-20261210" / "quality_analysis.py",
        "net_income_compare": root / "research" / "phase4-profit-candidates-20261210" / "net_income_compare.py",
        "run_phase4_comparison": root / "research" / "phase4-profit-candidates-20261210" / "run_phase4_comparison.py",
        "c13_evaluation": root / "research" / "phase5-rotation-20261210" / "c13_evaluation.py",
    }
    return {name: sha256_file(path) for name, path in paths.items() if path.is_file()}


def normalize_value(value: Any) -> Any:
    if isinstance(value, dt.datetime):
        return value.isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        return value
    if isinstance(value, dict):
        return {str(key): normalize_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [normalize_value(item) for item in value]
    return value


def json_sha256(payload: Any) -> str:
    import json

    text = json.dumps(normalize_value(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def validate_c13_parameters(parameters: Mapping[str, Any] | None) -> dict[str, Any]:
    """C13's existing phase-5 script uses frozen module constants; reject overrides."""

    defaults = dict(C13_PARAMETERS)
    if parameters is None:
        return defaults
    provided = dict(parameters)
    overrides = {key: value for key, value in provided.items() if defaults.get(key) != value}
    if overrides:
        issue = Issue(
            "unsupported_parameter",
            "error",
            "parameters",
            "C13 reconciliation supports the frozen default parameter list only",
            {"overrides": {key: repr(value) for key, value in sorted(overrides.items())}},
        )
        raise ValidationInputError(
            "C13 parameter overrides are not supported by the existing Python engine adapter: "
            + ", ".join(sorted(overrides)),
            issues=[issue],
        )
    return defaults
