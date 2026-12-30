"""C13 reconciliation runner and minimal failure sample enrichment."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from qp.research.freeze import FrozenDataset

from .common import as_dataset, json_sha256, normalize_value, validate_c13_parameters
from .compare import reconcile_results
from .expected import expected_c13_keys
from .parameters import (
    C13_REBALANCE_FIELDS,
    C13_SUMMARY_FIELDS,
)
from .python_c13 import run_c13_python
from .runner import _dataset_info
from .sql_c13 import run_c13_sql

C13_COMPARE_FIELDS = tuple(dict.fromkeys([*C13_REBALANCE_FIELDS, *C13_SUMMARY_FIELDS]))


def _c13_sample_input(handle: FrozenDataset, key: Mapping[str, Any]) -> dict[str, Any]:
    slice_info: dict[str, Any] = {}
    execute_date = key.get("execute_date")
    if execute_date:
        rows = [
            normalize_value(row)
            for row in handle.read_table("bars_adjusted").to_pylist()
            if normalize_value(row["date"]) == execute_date
        ]
        slice_info["bars_adjusted_on_execute_date"] = rows
        calendar = [
            normalize_value(row)
            for row in handle.read_table("calendar").to_pylist()
            if row["is_open"] and normalize_value(row["date"]) == execute_date
        ]
        slice_info["calendar_on_execute_date"] = calendar
    return slice_info


def run_c13_reconciliation(
    dataset: FrozenDataset | Path | str,
    *,
    parameters: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    handle = as_dataset(dataset)
    params = validate_c13_parameters(parameters)
    python_result = run_c13_python(handle, parameters=params)
    sql_result = run_c13_sql(handle, parameters=params)
    report_parameters = {
        **params,
        "research_window": handle.manifest["parameters"]["research_window"],
    }
    report = reconcile_results(
        "c13_same_pool",
        left_name="python",
        left_rows=python_result["rows"],
        right_name="sql",
        right_rows=sql_result["rows"],
        key_fields=("record_type", "portfolio", "execute_date"),
        compare_fields=C13_COMPARE_FIELDS,
        expected_keys=expected_c13_keys(handle, parameters=params),
        engines={
            "python": {key: value for key, value in python_result.items() if key != "rows"},
            "sql": {key: value for key, value in sql_result.items() if key != "rows"},
        },
        dataset_info=_dataset_info(handle),
        parameters=report_parameters,
    )
    sample = report.get("minimal_failure_sample")
    if sample:
        key = sample["key"]
        sample["dataset"] = _dataset_info(handle)
        sample["parameters"] = normalize_value(report_parameters)
        sample["input_slice"] = _c13_sample_input(handle, key)
        sample["reproduce"] = {
            "command": [
                "python",
                "-m",
                "qp.research.validation",
                "reconcile",
                "--case",
                "c13",
                "--dataset",
                str(handle.path),
                "--out",
                "<new-report.json>",
            ],
            "key": key,
            "dataset_id": handle.manifest["dataset_id"],
            "dataset_manifest_sha256": handle.manifest_sha256,
        }
        sample["input_slice_sha256"] = json_sha256(sample["input_slice"])
    report["report_schema_version"] = "1.0"
    report["reproduce"] = {
        "command": [
            "python",
            "-m",
            "qp.research.validation",
            "reconcile",
            "--case",
            "c13",
            "--dataset",
            str(handle.path),
            "--out",
            "<new-report.json>",
        ],
        "parameters": normalize_value(report_parameters),
        "dataset_id": handle.manifest["dataset_id"],
        "dataset_manifest_sha256": handle.manifest_sha256,
        "input_hashes": {name: info["sha256"] for name, info in sorted(handle.manifest["tables"].items())},
    }
    return report
