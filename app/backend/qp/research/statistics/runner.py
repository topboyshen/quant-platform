"""Orchestrate independent statistical validation of a recomputation report."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from qp.research.freeze import FrozenDataset
from qp.research.freeze.source import sha256_file
from qp.research.validation.common import as_dataset, normalize_value
from qp.signals.return_convention import RETURN_CONVENTION_VERSION

from .common import (
    BOOTSTRAP_N,
    PERMUTATION_N,
    STATISTICS_FORMAT,
    STATISTICS_SCHEMA_VERSION,
    canonical_report_sha256,
    statistics_code_version,
)
from .engine import analyze_recomputation_report, validate_recomputation_report
from .errors import StatisticsInputError


def _dataset_info(handle: FrozenDataset) -> dict[str, Any]:
    return {
        "dataset_id": handle.manifest["dataset_id"],
        "content_sha256": handle.manifest["content_sha256"],
        "manifest_sha256": handle.manifest_sha256,
        "path": str(handle.path),
        "research_window": normalize_value(handle.manifest["parameters"]["research_window"]),
        "tables": {
            name: {"sha256": info["sha256"], "rows": info["rows"]}
            for name, info in sorted(handle.manifest["tables"].items())
        },
    }


def run_statistical_validation(
    dataset: FrozenDataset | Path | str,
    recompute_report: dict[str, Any],
    *,
    recompute_report_path: Path | str | None = None,
    bootstrap_n: int = BOOTSTRAP_N,
    permutation_n: int = PERMUTATION_N,
) -> dict[str, Any]:
    handle = as_dataset(dataset)
    validate_recomputation_report(recompute_report)
    reported_dataset = recompute_report.get("dataset")
    if not isinstance(reported_dataset, dict):
        raise StatisticsInputError("recomputation report lacks dataset metadata")
    if reported_dataset.get("dataset_id") != handle.manifest["dataset_id"]:
        raise StatisticsInputError("recomputation dataset_id differs from the frozen dataset")
    if reported_dataset.get("content_sha256") != handle.manifest["content_sha256"]:
        raise StatisticsInputError("recomputation content_sha256 differs from the frozen dataset")
    if reported_dataset.get("manifest_sha256") != handle.manifest_sha256:
        raise StatisticsInputError("recomputation manifest_sha256 differs from the frozen dataset")
    analysis = analyze_recomputation_report(
        recompute_report,
        bootstrap_n=bootstrap_n,
        permutation_n=permutation_n,
    )
    recompute_input: dict[str, Any] = {
        "content_sha256": canonical_report_sha256(recompute_report),
        "dataset_id": recompute_report["dataset"]["dataset_id"],
        "dataset_manifest_sha256": recompute_report["dataset"]["manifest_sha256"],
        "verification": {
            case: {
                "accepted": recompute_report["verification"][case]["accepted"],
                "n_keys": recompute_report["verification"][case].get("n_keys"),
                "n_unexplained": recompute_report["verification"][case].get("n_unexplained"),
                "report_sha256": recompute_report["verification"][case].get("report_sha256"),
            }
            for case in ("c3", "c13")
        },
    }
    if recompute_report_path is not None:
        path = Path(recompute_report_path)
        recompute_input["path"] = str(path)
        recompute_input["file_sha256"] = sha256_file(path)
    report = {
        "format": STATISTICS_FORMAT,
        "schema_version": STATISTICS_SCHEMA_VERSION,
        "parameters": analysis["parameters"],
        "inputs": {
            "dataset": _dataset_info(handle),
            "recompute_report": recompute_input,
        },
        "code_version": statistics_code_version(),
        "results": analysis["results"],
        "summary": analysis["summary"],
        "reproduce": {
            "command": [
                "python",
                "-m",
                "qp.research.statistics",
                "validate",
                "--dataset",
                "<frozen-dataset>",
                "--recompute-report",
                "<verified-recomputation.json>",
                "--out",
                "<new-statistics-report.json>",
            ],
            "method_version": analysis["parameters"]["method_version"],
            "return_convention": RETURN_CONVENTION_VERSION,
            "dataset_id": handle.manifest["dataset_id"],
            "dataset_manifest_sha256": handle.manifest_sha256,
            "recompute_content_sha256": recompute_input["content_sha256"],
        },
    }
    return normalize_value(report)
