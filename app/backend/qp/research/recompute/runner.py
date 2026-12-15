"""Orchestrate verified full historical recomputation."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from qp.research.freeze import FrozenDataset
from qp.research.validation.common import as_dataset, normalize_value, research_modules
from qp.research.validation.runner import run_c3_reconciliation
from qp.research.validation.runner_c13 import run_c13_reconciliation
from qp.signals.return_convention import RETURN_CONVENTION_VERSION

from .common import (
    RECOMPUTE_FORMAT,
    RECOMPUTE_SCHEMA_VERSION,
    dataset_info,
    recompute_code_version,
    recompute_parameters,
)
from .errors import RecomputeInputError, RecomputeVerificationError
from .phase3 import recompute_phase3
from .phase4 import recompute_phase4
from .phase5 import recompute_phase5

PHASES = ("phase3", "phase4", "phase5")


def _verification_json_bytes(report: dict[str, Any]) -> bytes:
    text = json.dumps(
        normalize_value(report),
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    )
    return (text + "\n").encode("utf-8")


def _verify_case(
    case: str,
    report: dict[str, Any],
    *,
    verification_dir: Path | None,
) -> dict[str, Any]:
    summary = report.get("summary") if isinstance(report, dict) else None
    if not isinstance(summary, dict) or summary.get("accepted") is not True:
        raise RecomputeVerificationError(
            f"{case} independent Python/DuckDB reconciliation is not accepted: {summary!r}"
        )
    payload = _verification_json_bytes(report)
    digest = hashlib.sha256(payload).hexdigest()
    entry: dict[str, Any] = {
        "accepted": True,
        "n_unexplained": summary.get("n_unexplained", 0),
        "n_keys": summary.get("n_keys"),
        "summary": normalize_value(summary),
        "explained_differences": normalize_value(report.get("explained_differences", [])),
        "report_sha256": digest,
    }
    if verification_dir is not None:
        path = Path(verification_dir) / f"{case}-reconciliation.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as handle:
            handle.write(payload.decode("utf-8"))
        entry["path"] = str(path)
    return entry


def run_historical_recomputation(
    dataset: FrozenDataset | Path | str,
    *,
    phases: tuple[str, ...] = PHASES,
    verification_dir: Path | str | None = None,
) -> dict[str, Any]:
    phases = tuple(phases)
    if not phases:
        raise RecomputeInputError("at least one phase must be requested")
    unknown = [phase for phase in phases if phase not in PHASES]
    if unknown:
        raise RecomputeInputError(f"unknown recomputation phase(s): {unknown}")
    if len(set(phases)) != len(phases):
        raise RecomputeInputError(f"duplicate recomputation phases: {list(phases)}")
    handle = as_dataset(dataset)
    verification_path = Path(verification_dir) if verification_dir is not None else None

    c3_report = run_c3_reconciliation(handle)
    c3_entry = _verify_case("c3", c3_report, verification_dir=verification_path)
    c13_report = run_c13_reconciliation(handle)
    c13_entry = _verify_case("c13", c13_report, verification_dir=verification_path)

    modules = research_modules()
    results: dict[str, Any] = {}
    for phase in phases:
        if phase == "phase3":
            results[phase] = recompute_phase3(handle, modules)
        elif phase == "phase4":
            results[phase] = recompute_phase4(handle, modules, validation_c3_report=c3_report)
        else:
            results[phase] = recompute_phase5(handle, modules, validation_c13_report=c13_report)

    report = {
        "format": RECOMPUTE_FORMAT,
        "schema_version": RECOMPUTE_SCHEMA_VERSION,
        "parameters": recompute_parameters(handle, phases),
        "dataset": dataset_info(handle),
        "code_version": recompute_code_version(),
        "verification": {
            "required": True,
            "c3": c3_entry,
            "c13": c13_entry,
        },
        "results": results,
        "reproduce": {
            "command": [
                "python",
                "-m",
                "qp.research.recompute",
                "run",
                "--dataset",
                "<frozen-dataset>",
                "--out",
                "<new-result.json>",
            ],
            "dataset_id": handle.manifest["dataset_id"],
            "dataset_manifest_sha256": handle.manifest_sha256,
            "dataset_content_sha256": handle.manifest["content_sha256"],
            "return_convention": RETURN_CONVENTION_VERSION,
            "phases": list(phases),
        },
    }
    return normalize_value(report)
