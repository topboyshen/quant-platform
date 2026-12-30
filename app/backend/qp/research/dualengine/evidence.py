"""Validate accepted C3/C13 evidence on both sides of the archive boundary."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import duckdb

from qp.research.freeze import FrozenDataset
from qp.research.validation import C3_COMPARE_FIELDS, C3_PARAMETERS, C13_PARAMETERS, reconcile_results
from qp.research.validation.common import normalize_value
from qp.research.validation.expected import expected_c3_keys, expected_c13_keys
from qp.research.validation.python_c13 import run_c13_python
from qp.research.validation.python_engine import run_c3_python
from qp.research.validation.runner_c13 import C13_COMPARE_FIELDS
from qp.research.validation.sql_c3 import _core_sql, _mdd_sql

from .common import EXPECTED_CASES, canonical_json_bytes, sha256_bytes

_SQL_INTEGER_FIELDS = {
    "shares",
    "n_target",
    "n_eligible",
    "qty",
    "shares_after",
    "nav_count",
    "min_positions",
    "max_positions",
    "rebalances_count",
    "n",
}


def _sql_types_match(reference: Any, actual: Any, field: str = "") -> bool:
    """Require identical nested schemas, including SQL counts and boolean flags.

    SQL always casts monetary and statistical metrics to DOUBLE, even when
    Python returns an integer (for example, the mean of identical counts).
    """
    if isinstance(reference, dict):
        return (
            isinstance(actual, dict)
            and actual.keys() == reference.keys()
            and all(_sql_types_match(value, actual[name], name) for name, value in reference.items())
        )
    if isinstance(reference, list):
        return (
            isinstance(actual, list)
            and len(actual) == len(reference)
            and all(_sql_types_match(value, other, field) for value, other in zip(reference, actual, strict=True))
        )
    if type(reference) in (int, float):
        return type(actual) is (int if field in _SQL_INTEGER_FIELDS else float)
    return type(reference) is type(actual)


def _sql_metadata(key: str, window: Mapping[str, str], python_counts: dict, version: str) -> dict:
    """Rebuild SQL identity and query digests without replaying every trade in DuckDB."""
    if key == "c3":
        name, implementation = "duckdb_sql", "qp.research.validation.sql_c3 DuckDB SQL CTE engine"
        scope = dict(
            benchmark_code=C3_PARAMETERS["benchmark_code"], window_start=window["start"], window_end=window["end"]
        )
        models = C3_PARAMETERS["cost_models"]
        selected = python_counts["selected_by_cost_model"]
        # Python's Counter omits zeroes. SQL persists one count per model.
        counts = {"selected_by_cost_model": {model: selected.get(model, 0) for model in models}}
        queries = {}
        for model, cost in models.items():
            core = _core_sql(
                cost_name=model,
                cost=cost,
                notional=C3_PARAMETERS["notional"],
                lot=C3_PARAMETERS["lot"],
                horizon=C3_PARAMETERS["horizon"],
                **scope,
            )
            queries[f"{model}.core"] = sha256_bytes(core.encode())
            queries[f"{model}.mdd"] = sha256_bytes(_mdd_sql(**scope).encode())
    else:
        name, implementation = "duckdb_sql_c13", "qp.research.validation.sql_c13 DuckDB SQL orchestration engine"
        counts = {"rebalances_by_portfolio": python_counts["rebalances_by_portfolio"]}
        # The v1 SQL adapter hashes the repr of this ordered setup record.
        setup = {
            "start": window["start"],
            "end": window["end"],
            "rebalance": C13_PARAMETERS["rebalance_sessions"],
            "lookback": C13_PARAMETERS["lookback"],
            "top_k": C13_PARAMETERS["top_k"],
            "benchmark": C13_PARAMETERS["benchmark_code"],
        }
        queries = {"setup": sha256_bytes(repr(setup).encode())}
    return {
        "name": name,
        "implementation": implementation,
        "counts": counts,
        "version": {"duckdb": version, "query_sha256": queries},
    }


def verify_report_evidence(handle: FrozenDataset, key: str, report: Mapping[str, Any]) -> None:
    """Reconcile archived raw rows and anchor them to an independent frozen-input replay.

    Replaying the deterministic Python side catches coordinated edits to both
    rows. Reconcile the *recorded* SQL rows with the original precision policy
    because parallel DuckDB reductions need not repeat bit for bit.
    """
    if report.get("report_schema_version") != "1.0" or report.get("case") != EXPECTED_CASES.get(key):
        raise ValueError("unsupported observation report format")
    engines = report.get("engines")
    if not isinstance(engines, Mapping) or not all(
        isinstance(engines.get(side), Mapping) and engines[side].get("name") for side in ("python", "sql")
    ):
        raise ValueError("reconciliation report lacks engine identities")
    fields: tuple[str, ...]
    replay: Callable[[FrozenDataset], dict[str, Any]]
    if key == "c3":
        fields = ("event_id", "cost_model")
        compare_fields = C3_COMPARE_FIELDS
        expected = expected_c3_keys(handle)
        parameters = C3_PARAMETERS
        replay = run_c3_python
    elif key == "c13":
        fields = ("record_type", "portfolio", "execute_date")
        compare_fields = C13_COMPARE_FIELDS
        expected = expected_c13_keys(handle)
        parameters = C13_PARAMETERS
        replay = run_c13_python
    else:
        raise ValueError(f"unknown report: {key}")

    manifest = handle.manifest
    window = manifest["parameters"]["research_window"]
    dataset = {
        "dataset_id": manifest["dataset_id"],
        "content_sha256": manifest["content_sha256"],
        "manifest_sha256": handle.manifest_sha256,
        "path": str(handle.path),
        "research_window": window,
        "tables": {name: {"sha256": info["sha256"], "rows": info["rows"]} for name, info in manifest["tables"].items()},
    }
    if canonical_json_bytes(report.get("dataset")) != canonical_json_bytes(dataset):
        raise ValueError("reconciliation evidence does not match verified frozen dataset")
    if canonical_json_bytes(report.get("parameters")) != canonical_json_bytes(
        {**parameters, "research_window": window}
    ):
        raise ValueError("reconciliation parameters differ from the observation protocol")

    events = report.get("events")
    remaining = set(expected)
    if not remaining or len(remaining) != len(expected):
        raise ValueError("frozen expected keys must be nonempty and unique")
    if not isinstance(events, list) or len(events) != len(expected):
        raise ValueError(
            f"expected {len(expected)} reconciliation events, got {len(events) if isinstance(events, list) else 'none'}"
        )
    left: list[Mapping[str, Any]] = []
    right: list[Mapping[str, Any]] = []
    for event in events:
        outer = event.get("key") if isinstance(event, Mapping) else None
        if not isinstance(outer, Mapping) or set(outer) != set(fields):
            raise ValueError("malformed reconciliation event key")
        row_key = tuple(outer[field] for field in fields)
        if row_key not in remaining:
            raise ValueError(f"unexpected or duplicate reconciliation event: {row_key!r}")
        remaining.remove(row_key)
        for side, rows in (("python", left), ("sql", right)):
            row = event.get(side)
            if not isinstance(row, Mapping) or any(
                row.get(field) != outer[field] or field not in row for field in fields
            ):
                raise ValueError(f"{side} details do not match event key: {row_key!r}")
            rows.append(row)

    recomputed = reconcile_results(
        EXPECTED_CASES[key],
        left_rows=left,
        right_rows=right,
        key_fields=fields,
        compare_fields=compare_fields,
        expected_keys=expected,
    )
    if not recomputed["summary"]["accepted"]:
        sample = recomputed["minimal_failure_sample"] or recomputed["summary"]["integrity_errors"][:1]
        raise ValueError(f"raw engine details do not reconcile: {sample!r}")
    for field in ("summary", "events", "differences", "explained_differences", "minimal_failure_sample"):
        if field not in report or canonical_json_bytes(report[field]) != canonical_json_bytes(recomputed[field]):
            raise ValueError(f"report {field} disagrees with recomputed evidence")

    python = replay(handle)
    replay_rows = python.pop("rows")
    version = duckdb.__version__
    expected_engines = {"python": python, "sql": _sql_metadata(key, window, python["counts"], version)}
    if canonical_json_bytes(engines) != canonical_json_bytes(expected_engines):
        raise ValueError("engine identity or counts disagree with frozen replay")
    reference = {tuple(row[field] for field in fields): normalize_value(row) for row in replay_rows}
    if len(replay_rows) != len(expected) or set(reference) != set(expected):
        raise ValueError("frozen replay does not cover expected keys")
    for row, sql in zip(left, right, strict=True):
        row_key = tuple(row[field] for field in fields)
        if canonical_json_bytes(row) != canonical_json_bytes(reference[row_key]):
            raise ValueError(f"python detail differs from frozen replay: {row_key!r}")
        if not _sql_types_match(reference[row_key], sql):
            raise ValueError(f"SQL detail schema differs from frozen replay: {row_key!r}")
