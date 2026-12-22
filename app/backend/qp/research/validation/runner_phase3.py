"""Phase-3 weekly MACD T+5/T+10/T+20 reconciliation runner."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from qp.research.freeze import FrozenDataset

from .common import as_dataset, normalize_value
from .compare import reconcile_results
from .expected import expected_phase3_keys
from .parameters import COST_MODELS, LOT, NOTIONAL
from .python_engine import manifest_window
from .python_phase3 import PHASE3_COMPARE_FIELDS, PHASE3_HORIZONS, run_phase3_python
from .runner import _dataset_info
from .sql_phase3 import run_phase3_sql


def run_phase3_reconciliation(dataset: FrozenDataset | Path | str) -> dict[str, Any]:
    handle = as_dataset(dataset)
    python_result = run_phase3_python(handle)
    sql_result = run_phase3_sql(handle)
    window_start, window_end = manifest_window(handle)
    parameters = {
        "case": "phase3_t5_t10_t20",
        "event_set": "weekly_macd",
        "predicate": "allowed_any == true",
        "decision_date": "min(allowed_dates)",
        "horizons": list(PHASE3_HORIZONS),
        "notional": float(NOTIONAL),
        "lot": int(LOT),
        "cost_models": {name: dict(spec) for name, spec in COST_MODELS.items()},
        "research_window": {"start": window_start.isoformat(), "end": window_end.isoformat()},
    }
    report = reconcile_results(
        "phase3_t5_t10_t20",
        left_name="python",
        left_rows=python_result["rows"],
        right_name="sql",
        right_rows=sql_result["rows"],
        key_fields=("horizon", "cost_model", "code", "data_date"),
        compare_fields=PHASE3_COMPARE_FIELDS,
        expected_keys=expected_phase3_keys(handle),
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
                "phase3",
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
            "phase3",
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
