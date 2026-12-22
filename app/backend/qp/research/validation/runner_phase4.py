"""Phase-4 C1-C4 candidate reconciliation runner and report enrichment."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from qp.research.freeze import FrozenDataset

from .common import as_dataset, normalize_value
from .compare import reconcile_results
from .expected import expected_phase4_keys
from .parameters import C3_HORIZON, COST_MODELS, LOT, NOTIONAL
from .python_engine import manifest_window
from .python_phase4 import PHASE4_COMPARE_FIELDS, run_phase4_python
from .runner import _dataset_info
from .sql_phase4 import PHASE4_CANDIDATES, run_phase4_sql


def run_phase4_reconciliation(dataset: FrozenDataset | Path | str) -> dict[str, Any]:
    handle = as_dataset(dataset)
    python_result = run_phase4_python(handle)
    sql_result = run_phase4_sql(handle)
    window_start, window_end = manifest_window(handle)
    parameters = {
        "case": "phase4_c1_c4",
        "family": list(PHASE4_CANDIDATES),
        "horizon": int(C3_HORIZON),
        "notional": float(NOTIONAL),
        "lot": int(LOT),
        "cost_models": {name: dict(spec) for name, spec in COST_MODELS.items()},
        "research_window": {"start": window_start.isoformat(), "end": window_end.isoformat()},
        "selection": {name: {"event_set": spec[0], "predicate": spec[1]} for name, spec in PHASE4_CANDIDATES.items()},
    }
    report = reconcile_results(
        "phase4_c1_c4",
        left_name="python",
        left_rows=python_result["rows"],
        right_name="sql",
        right_rows=sql_result["rows"],
        key_fields=("candidate", "cost_model", "code", "data_date"),
        compare_fields=PHASE4_COMPARE_FIELDS,
        expected_keys=expected_phase4_keys(handle),
        engines={
            "python": {key: value for key, value in python_result.items() if key != "rows"},
            "sql": {key: value for key, value in sql_result.items() if key != "rows"},
        },
        dataset_info=_dataset_info(handle),
        parameters=parameters,
    )
    sample = report.get("minimal_failure_sample")
    if sample:
        sample["dataset"] = _dataset_info(handle)
        sample["parameters"] = normalize_value(parameters)
        sample["reproduce"] = {
            "command": [
                "python",
                "-m",
                "qp.research.validation",
                "reconcile",
                "--case",
                "phase4",
                "--dataset",
                str(handle.path),
                "--out",
                "<new-report.json>",
            ],
            "key": sample["key"],
            "dataset_id": handle.manifest["dataset_id"],
            "dataset_manifest_sha256": handle.manifest_sha256,
        }
    report["report_schema_version"] = "1.0"
    report["reproduce"] = {
        "command": [
            "python",
            "-m",
            "qp.research.validation",
            "reconcile",
            "--case",
            "phase4",
            "--dataset",
            str(handle.path),
            "--out",
            "<new-report.json>",
        ],
        "parameters": normalize_value(parameters),
        "dataset_id": handle.manifest["dataset_id"],
        "dataset_manifest_sha256": handle.manifest_sha256,
        "input_hashes": {name: info["sha256"] for name, info in sorted(handle.manifest["tables"].items())},
    }
    return report
