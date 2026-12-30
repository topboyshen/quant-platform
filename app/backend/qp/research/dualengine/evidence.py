"""Validate accepted C3/C13 evidence on both sides of the archive boundary."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import ModuleType
from typing import Any

import duckdb

from qp.research.freeze import FrozenDataset
from qp.research.freeze.schema import LEGACY_SCHEMA_VERSION

from .common import (
    EXPECTED_CASES,
    WINDOW_FINGERPRINT,
    canonical_json_bytes,
    engine_fingerprint,
    is_digest,
    sha256_bytes,
    validation_package,
    verify_window_imports,
)

# Only the two deployed pre-coverage compare.py versions have this shape.
_PRE_COVERAGE_WRITERS = {
    "b557dc8c672217625269537d519b1a08402dfbfe08a1cfdbe7c261d50df6e3a2",  # c066f5c6
    "d57d0b5b5eb671788810f5dfc8ddfd1735bb724ce499dbfe994eb6dab74a8b2a",  # a468fea3
}
_COVERAGE_FIELDS = {"n_expected_keys", "n_missing_expected_keys", "n_unexpected_keys", "coverage_complete", "no_events"}
# requirements-runtime.lock has pinned every released observer to this version.
_ARCHIVED_DUCKDB_VERSIONS = {"2.0.1"}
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


def _sql_metadata(key: str, window: Mapping[str, str], python_counts: dict, version: str, package: ModuleType) -> dict:
    """Rebuild SQL identity and query digests without replaying every trade in DuckDB."""
    if key == "c3":
        name, implementation = "duckdb_sql", "qp.research.validation.sql_c3 DuckDB SQL CTE engine"
        scope = dict(
            benchmark_code=package.C3_PARAMETERS["benchmark_code"],
            window_start=window["start"],
            window_end=window["end"],
        )
        models = package.C3_PARAMETERS["cost_models"]
        selected = python_counts["selected_by_cost_model"]
        # Python's Counter omits zeroes. SQL persists one count per model.
        counts = {"selected_by_cost_model": {model: selected.get(model, 0) for model in models}}
        queries = {}
        for model, cost in models.items():
            core = package.sql_c3._core_sql(
                cost_name=model,
                cost=cost,
                notional=package.C3_PARAMETERS["notional"],
                lot=package.C3_PARAMETERS["lot"],
                horizon=package.C3_PARAMETERS["horizon"],
                **scope,
            )
            queries[f"{model}.core"] = sha256_bytes(core.encode())
            queries[f"{model}.mdd"] = sha256_bytes(package.sql_c3._mdd_sql(**scope).encode())
    else:
        name, implementation = "duckdb_sql_c13", "qp.research.validation.sql_c13 DuckDB SQL orchestration engine"
        counts = {"rebalances_by_portfolio": python_counts["rebalances_by_portfolio"]}
        # The v1 SQL adapter hashes the repr of this ordered setup record.
        setup = {
            "start": window["start"],
            "end": window["end"],
            "rebalance": package.C13_PARAMETERS["rebalance_sessions"],
            "lookback": package.C13_PARAMETERS["lookback"],
            "top_k": package.C13_PARAMETERS["top_k"],
            "benchmark": package.C13_PARAMETERS["benchmark_code"],
        }
        queries = {"setup": sha256_bytes(repr(setup).encode())}
    return {
        "name": name,
        "implementation": implementation,
        "counts": counts,
        "version": {"duckdb": version, "query_sha256": queries},
    }


def verify_report_evidence(
    handle: FrozenDataset,
    key: str,
    report: Mapping[str, Any],
    *,
    archived_engine: Mapping[str, Any] | None = None,
    package: ModuleType | None = None,
) -> None:
    """Reconcile archived raw rows and anchor them to an independent frozen-input replay.

    Replaying the deterministic Python side catches coordinated edits to both
    rows. Reconcile the *recorded* SQL rows with the original precision policy
    because parallel DuckDB reductions need not repeat bit for bit.
    """
    if package is None:
        # A stored digest can select only the matching, locally verified
        # package. Never import a module name supplied by archive data.
        frozen = archived_engine is not None and archived_engine.get("fingerprint_sha256") == WINDOW_FINGERPRINT
        package = validation_package(frozen=frozen)
        if frozen:
            identity = engine_fingerprint()
            if identity != archived_engine:
                raise ValueError("frozen observation engine material differs from the installed snapshot")
            verify_window_imports(package, identity)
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
        compare_fields = package.C3_COMPARE_FIELDS
        expected = package.expected.expected_c3_keys(handle)
        parameters = package.C3_PARAMETERS
        replay = package.python_engine.run_c3_python
    elif key == "c13":
        fields = ("record_type", "portfolio", "execute_date")
        compare_fields = package.runner_c13.C13_COMPARE_FIELDS
        expected = package.expected.expected_c13_keys(handle)
        parameters = package.C13_PARAMETERS
        replay = package.python_c13.run_c13_python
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

    recomputed = package.reconcile_results(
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
    # Before 2026-12-22 the 1.0 writer persisted exactly the same details
    # without these five coverage counters. They have just been recomputed
    # from the verified freeze. Never accept a partially missing field set.
    modules = archived_engine.get("modules") if isinstance(archived_engine, Mapping) else None
    if (
        isinstance(modules, Mapping)
        and modules.get("qp/research/validation/compare.py") in _PRE_COVERAGE_WRITERS
        and manifest["schema_version"] == LEGACY_SCHEMA_VERSION
        and _COVERAGE_FIELDS.isdisjoint(report["summary"])
    ):
        recomputed["summary"] = {k: v for k, v in recomputed["summary"].items() if k not in _COVERAGE_FIELDS}
    for field in ("summary", "events", "differences", "explained_differences", "minimal_failure_sample"):
        if field not in report or canonical_json_bytes(report[field]) != canonical_json_bytes(recomputed[field]):
            raise ValueError(f"report {field} disagrees with recomputed evidence")

    python = replay(handle)
    replay_rows = python.pop("rows")
    version = duckdb.__version__
    if archived_engine is not None:
        # An existing package may have been produced on a different runtime.
        # Its Python source identities are independently pinned in the archive.
        scripts = archived_engine.get("legacy_engines")
        if (
            not isinstance(scripts, Mapping)
            or scripts.keys() != python["version"].keys()
            or not all(is_digest(value) for value in scripts.values())
        ):
            raise ValueError("invalid archived Python engine identities")
        python["version"] = scripts
        sql_version = engines["sql"].get("version")
        archived_version = sql_version.get("duckdb") if isinstance(sql_version, Mapping) else None
        if not isinstance(archived_version, str) or (
            archived_version != duckdb.__version__ and archived_version not in _ARCHIVED_DUCKDB_VERSIONS
        ):
            raise ValueError("unrecognized archived DuckDB version")
        version = archived_version
    expected_engines = {"python": python, "sql": _sql_metadata(key, window, python["counts"], version, package)}
    if canonical_json_bytes(engines) != canonical_json_bytes(expected_engines):
        raise ValueError("engine identity or counts disagree with frozen replay")
    reference = {tuple(row[field] for field in fields): package.common.normalize_value(row) for row in replay_rows}
    if len(replay_rows) != len(expected) or set(reference) != set(expected):
        raise ValueError("frozen replay does not cover expected keys")
    for row, sql in zip(left, right, strict=True):
        row_key = tuple(row[field] for field in fields)
        if canonical_json_bytes(row) != canonical_json_bytes(reference[row_key]):
            raise ValueError(f"python detail differs from frozen replay: {row_key!r}")
        if not _sql_types_match(reference[row_key], sql):
            raise ValueError(f"SQL detail schema differs from frozen replay: {row_key!r}")
