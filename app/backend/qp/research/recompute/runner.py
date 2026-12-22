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
from qp.research.validation.runner_phase3 import run_phase3_reconciliation
from qp.research.validation.runner_phase4 import run_phase4_reconciliation
from qp.signals.return_convention import RETURN_CONVENTION_VERSION

from .common import (
    RECOMPUTE_FORMAT,
    RECOMPUTE_SCHEMA_VERSION,
    dataset_info,
    recompute_code_version,
    recompute_parameters,
    require_accepted_report,
)
from .errors import RecomputeInputError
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


def _verify_case(case: str, report: dict[str, Any], *, embed_report: bool) -> tuple[dict[str, Any], bytes]:
    summary = require_accepted_report(case, report)
    payload = _verification_json_bytes(report)
    digest = hashlib.sha256(payload).hexdigest()
    explained = report.get("explained_differences", []) if summary.get("difference_count") else []
    entry: dict[str, Any] = {
        "accepted": True,
        "n_unexplained": summary.get("n_unexplained", 0),
        "n_keys": summary.get("n_keys"),
        "n_matched_keys": summary.get("n_matched_keys"),
        "n_diff_keys": summary.get("n_diff_keys"),
        "difference_count": summary.get("difference_count"),
        "n_expected_keys": summary.get("n_expected_keys"),
        "coverage_complete": summary.get("coverage_complete"),
        "no_events": summary.get("no_events"),
        "summary": normalize_value(summary),
        "explained_differences": normalize_value(explained),
        "report_sha256": digest,
    }
    if embed_report:
        # In-memory callers have no verification-report file to hash later; keep
        # the exact report content so statistics can recompute report_sha256.
        entry["report"] = normalize_value(report)
    return entry, payload


def _write_verification_reports(
    verification_path: Path,
    entries: dict[str, tuple[dict[str, Any], bytes]],
) -> None:
    targets = []
    for case, (_entry, payload) in entries.items():
        path = verification_path / f"{case}-reconciliation.json"
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"refusing to overwrite verification report: {path}")
        if path.parent.exists() and not path.parent.is_dir():
            raise NotADirectoryError(f"verification directory is not a directory: {path.parent}")
        targets.append((case, path, payload))
    for case, path, payload in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as handle:
            handle.write(payload.decode("utf-8"))
        entries[case][0]["path"] = str(path.resolve())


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
    c3_entry, c3_payload = _verify_case("c3", c3_report, embed_report=verification_path is None)
    c13_report = run_c13_reconciliation(handle)
    c13_entry, c13_payload = _verify_case("c13", c13_report, embed_report=verification_path is None)
    phase4_report = run_phase4_reconciliation(handle)
    phase4_entry, phase4_payload = _verify_case("phase4", phase4_report, embed_report=verification_path is None)
    phase3_report = run_phase3_reconciliation(handle)
    phase3_entry, phase3_payload = _verify_case("phase3", phase3_report, embed_report=verification_path is None)
    if verification_path is not None:
        _write_verification_reports(
            verification_path,
            {
                "c3": (c3_entry, c3_payload),
                "c13": (c13_entry, c13_payload),
                "phase4": (phase4_entry, phase4_payload),
                "phase3": (phase3_entry, phase3_payload),
            },
        )

    modules = research_modules()
    results: dict[str, Any] = {}
    for phase in phases:
        if phase == "phase3":
            results[phase] = recompute_phase3(
                handle,
                modules,
                validation_phase3_report=phase3_report,
            )
        elif phase == "phase4":
            results[phase] = recompute_phase4(
                handle,
                modules,
                validation_c3_report=c3_report,
                validation_phase4_report=phase4_report,
            )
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
            "phase4": phase4_entry,
            "phase3": phase3_entry,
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
