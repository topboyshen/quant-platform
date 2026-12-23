"""Orchestrate independent statistical validation of a recomputation report."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path
from typing import Any

from qp.research.freeze import FrozenDataset
from qp.research.validation.common import as_dataset, normalize_value
from qp.research.validation.expected import (
    expected_c3_keys,
    expected_c13_keys,
    expected_phase3_keys,
    expected_phase4_keys,
)
from qp.signals.return_convention import RETURN_CONVENTION_VERSION

from .common import (
    BOOTSTRAP_N,
    PERMUTATION_N,
    STATISTICS_FORMAT,
    STATISTICS_SCHEMA_VERSION,
    canonical_report_sha256,
    statistics_code_version,
)
from .engine import analyze_recomputation_report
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


def _parse_optional_date(value: Any) -> dt.date | None:
    if value is None:
        return None
    return dt.date.fromisoformat(str(value)[:10])


def _survivorship_audit(handle: FrozenDataset) -> dict[str, Any]:
    window = handle.manifest.get("parameters", {}).get("research_window", {})
    start = dt.date.fromisoformat(str(window.get("start"))[:10])
    end = dt.date.fromisoformat(str(window.get("end"))[:10])
    universe = handle.read_table("universe").to_pylist()
    instruments = handle.read_table("instruments").to_pylist()
    as_of_dates = sorted({str(row["as_of"])[:10] for row in universe if row.get("as_of") is not None})
    first_bars = [parsed for row in universe if (parsed := _parse_optional_date(row.get("first_bar"))) is not None]
    last_bars = [parsed for row in universe if (parsed := _parse_optional_date(row.get("last_bar"))) is not None]
    single_as_of = len(as_of_dates) == 1
    as_of_equals_end = as_of_dates == [end.isoformat()]
    all_active_at_end = bool(universe) and len(last_bars) == len(universe) and all(last >= end for last in last_bars)
    delisted = sum(1 for last in last_bars if last < end)
    listed_on_or_before_start = sum(1 for first in first_bars if first <= start)
    listed_after_start = sum(1 for first in first_bars if first > start)
    static_current_pool = bool(single_as_of and as_of_equals_end)
    risk_detected = bool(static_current_pool and all_active_at_end)
    if not universe:
        status = "insufficient_universe_metadata"
        passed = False
    elif risk_detected:
        status = "risk_detected_static_current_pool"
        passed = False
    elif single_as_of:
        status = "limited_no_point_in_time_universe"
        passed = False
    else:
        status = "no_static_current_pool_detected"
        passed = True
    return {
        "performed": True,
        "passed": passed,
        "status": status,
        "risk_detected": risk_detected,
        "point_in_time_universe_history_available": len(as_of_dates) > 1,
        "universe_as_of_dates": as_of_dates,
        "single_as_of_snapshot": single_as_of,
        "universe_as_of_equals_window_end": as_of_equals_end,
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "n_universe_codes": len(universe),
        "n_instruments": len(instruments),
        "all_universe_codes_have_bars_through_window_end": all_active_at_end,
        "delisted_or_missing_at_window_end_count": delisted,
        "listed_on_or_before_window_start": listed_on_or_before_start,
        "listed_after_window_start": listed_after_start,
        "checks": {
            "universe_rows_present": bool(universe),
            "single_as_of_snapshot": single_as_of,
            "universe_as_of_equals_window_end": as_of_equals_end,
            "point_in_time_universe_history_available": len(as_of_dates) > 1,
            "all_universe_codes_have_bars_through_window_end": all_active_at_end,
            "no_delisted_codes_in_pool": delisted == 0,
        },
        "limitation": (
            "A single current-pool as_of snapshot cannot rule out survivorship bias: historical "
            "constituent changes, delistings and point-in-time eligibility are absent, so the "
            "pool is a survivor-selected static universe. Promotion remains disallowed."
        ),
    }


def _expected_key_sets(handle: FrozenDataset) -> dict[str, list[tuple[Any, ...]]]:
    return {
        "c3": expected_c3_keys(handle),
        "c13": expected_c13_keys(handle),
        "phase3": expected_phase3_keys(handle),
        "phase4": expected_phase4_keys(handle),
    }


def _report_identity(report: dict[str, Any], path: Path | None) -> dict[str, str]:
    identity = {"content_sha256": canonical_report_sha256(report)}
    if path is not None:
        raw = path.read_bytes()
        try:
            saved = json.loads(raw)
        except ValueError as exc:
            raise StatisticsInputError("recomputation report file is not valid JSON") from exc
        if not isinstance(saved, dict) or canonical_report_sha256(saved) != identity["content_sha256"]:
            raise StatisticsInputError("recomputation report file differs from the analyzed content")
        identity.update(path=str(path), file_sha256=hashlib.sha256(raw).hexdigest())
    return identity


def run_statistical_validation(
    dataset: FrozenDataset | Path | str,
    recompute_report: dict[str, Any],
    *,
    recompute_report_path: Path | str | None = None,
    bootstrap_n: int = BOOTSTRAP_N,
    permutation_n: int = PERMUTATION_N,
) -> dict[str, Any]:
    handle = as_dataset(dataset)
    path = Path(recompute_report_path) if recompute_report_path is not None else None
    if not isinstance(recompute_report, dict):
        raise StatisticsInputError("recomputation report must be a JSON object")
    reported_dataset = recompute_report.get("dataset")
    if not isinstance(reported_dataset, dict):
        raise StatisticsInputError("recomputation report lacks dataset metadata")
    if reported_dataset.get("dataset_id") != handle.manifest["dataset_id"]:
        raise StatisticsInputError("recomputation dataset_id differs from the frozen dataset")
    if reported_dataset.get("content_sha256") != handle.manifest["content_sha256"]:
        raise StatisticsInputError("recomputation content_sha256 differs from the frozen dataset")
    if reported_dataset.get("manifest_sha256") != handle.manifest_sha256:
        raise StatisticsInputError("recomputation manifest_sha256 differs from the frozen dataset")
    expected_window = normalize_value(handle.manifest["parameters"]["research_window"])
    if normalize_value(reported_dataset.get("research_window")) != expected_window:
        raise StatisticsInputError("recomputation research_window differs from the frozen dataset")
    identity = _report_identity(recompute_report, path)
    # analyze_recomputation_report verifies and binds the detail rows once, before
    # any statistical computation, including for callers without a report path.
    analysis = analyze_recomputation_report(
        recompute_report,
        bootstrap_n=bootstrap_n,
        permutation_n=permutation_n,
        expected_keys=_expected_key_sets(handle),
        report_base_dir=path.resolve().parent if path is not None else None,
    )
    survivorship = _survivorship_audit(handle)
    analysis["results"]["dataset_audits"] = {"survivorship_bias": survivorship}
    analysis["summary"]["survivorship_bias_check"] = {
        "performed": True,
        "passed": survivorship["passed"],
        "status": survivorship["status"],
        "risk_detected": survivorship["risk_detected"],
        "point_in_time_universe_history_available": survivorship["point_in_time_universe_history_available"],
    }
    analysis["summary"]["rolling_oos_label_leakage_checks_ok"] = all(
        entry.get("rolling_oos", {}).get("label_leakage_check_ok") is True
        for entry in analysis["results"]["phase4_candidates"]["candidates"].values()
    )
    if not survivorship["passed"]:
        analysis["summary"]["warnings"].append("survivorship_bias_risk_detected_static_current_pool")
    recompute_input: dict[str, Any] = {
        **identity,
        "dataset_id": recompute_report["dataset"]["dataset_id"],
        "dataset_manifest_sha256": recompute_report["dataset"]["manifest_sha256"],
        "verification": {
            case: {
                "accepted": recompute_report["verification"][case]["accepted"],
                "n_keys": recompute_report["verification"][case].get("n_keys"),
                "n_matched_keys": recompute_report["verification"][case].get("n_matched_keys"),
                "difference_count": recompute_report["verification"][case].get("difference_count"),
                "n_unexplained": recompute_report["verification"][case].get("n_unexplained"),
                "report_sha256": recompute_report["verification"][case].get("report_sha256"),
            }
            for case in ("c3", "c13", "phase4", "phase3")
            if case in recompute_report["verification"]
        },
    }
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
