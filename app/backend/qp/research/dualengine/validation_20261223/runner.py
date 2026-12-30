"""Reconciliation runners and report enrichment."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from qp.research.freeze import FrozenDataset

from .common import as_dataset, json_sha256, normalize_value
from .compare import reconcile_results
from .expected import expected_c3_keys
from .parameters import C3_COMPARE_FIELDS, C3_PARAMETERS, COST_MODELS
from .python_engine import run_c3_python
from .sql_c3 import run_c3_sql


def _dataset_info(handle: FrozenDataset) -> dict[str, Any]:
    return {
        "dataset_id": handle.manifest["dataset_id"],
        "content_sha256": handle.manifest["content_sha256"],
        "manifest_sha256": handle.manifest_sha256,
        "path": str(handle.path),
        "research_window": handle.manifest["parameters"]["research_window"],
        "tables": {
            name: {"sha256": info["sha256"], "rows": info["rows"]}
            for name, info in sorted(handle.manifest["tables"].items())
        },
    }


def _c3_sample_input(handle: FrozenDataset, event_id: str) -> dict[str, Any]:
    events = handle.read_table("events").to_pylist()
    event = next((normalize_value(row) for row in events if row["event_id"] == event_id), None)
    slice_info: dict[str, Any] = {"event": event}
    if event is not None:
        code = event["code"]
        first_date = event["first_decision_date"]
        calendar = [
            normalize_value(row)
            for row in handle.read_table("calendar").to_pylist()
            if row["is_open"] and normalize_value(row["date"]) >= first_date
        ]
        # Include the entry/exit bars referenced by the smallest reproducible window.
        slice_info["candidate_calendar_window"] = calendar[:21]
        if len(calendar) >= 21:
            exit_date = calendar[20]["date"]
            bars = [
                normalize_value(row)
                for row in handle.read_table("bars_adjusted").to_pylist()
                if normalize_value(row["date"]) >= first_date
                and normalize_value(row["date"]) <= exit_date
                and row["code"] in {code, C3_PARAMETERS["benchmark_code"]}
            ]
            slice_info["bars_adjusted"] = bars
    return slice_info


def run_c3_reconciliation(
    dataset: FrozenDataset | Path | str,
    *,
    cost_models: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    handle = as_dataset(dataset)
    models = COST_MODELS if cost_models is None else cost_models
    python_result = run_c3_python(handle, cost_models=models)
    sql_result = run_c3_sql(handle, cost_models=models)
    parameters = {
        **C3_PARAMETERS,
        "cost_models": {name: dict(spec) for name, spec in models.items()},
        "research_window": handle.manifest["parameters"]["research_window"],
    }
    report = reconcile_results(
        "c3_t20",
        left_name="python",
        left_rows=python_result["rows"],
        right_name="sql",
        right_rows=sql_result["rows"],
        key_fields=("event_id", "cost_model"),
        compare_fields=C3_COMPARE_FIELDS,
        expected_keys=expected_c3_keys(handle, cost_models=models),
        engines={
            "python": {key: value for key, value in python_result.items() if key != "rows"},
            "sql": {key: value for key, value in sql_result.items() if key != "rows"},
        },
        dataset_info=_dataset_info(handle),
        parameters=parameters,
    )
    sample = report.get("minimal_failure_sample")
    if sample:
        event_id = str(sample["key"].get("event_id"))
        sample["dataset"] = _dataset_info(handle)
        sample["parameters"] = normalize_value(parameters)
        sample["input_slice"] = _c3_sample_input(handle, event_id)
        sample["reproduce"] = {
            "command": [
                "python",
                "-m",
                "qp.research.validation",
                "reconcile",
                "--case",
                "c3",
                "--dataset",
                str(handle.path),
                "--out",
                "<new-report.json>",
            ],
            "key": sample["key"],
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
            "c3",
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
