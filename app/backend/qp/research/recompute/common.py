"""Shared helpers for full historical recomputation."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from qp.research.freeze import FrozenDataset
from qp.research.freeze.source import sha256_file
from qp.research.validation.common import engine_version_hashes, normalize_value
from qp.signals.return_convention import RETURN_CONVENTION_VERSION

from .errors import RecomputeVerificationError

RECOMPUTE_FORMAT = "qp-research-recomputation"
RECOMPUTE_SCHEMA_VERSION = "1.0"
RECOMPUTE_PROTOCOL = (
    "phase3-quality-20261210 + phase4.first-decision.v2 + phase5.same-pool.v2 + equity_net_same_cost_v1"
)

PACKAGE_DIR = Path(__file__).resolve().parent


def recompute_code_version() -> dict[str, Any]:
    package_hashes = {path.name: sha256_file(path) for path in sorted(PACKAGE_DIR.glob("*.py")) if path.is_file()}
    return {
        "engine_scripts": engine_version_hashes(),
        "recompute_package": package_hashes,
        "recompute_protocol": RECOMPUTE_PROTOCOL,
        "return_convention": RETURN_CONVENTION_VERSION,
    }


def dataset_info(handle: FrozenDataset) -> dict[str, Any]:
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


def recompute_parameters(handle: FrozenDataset, phases: tuple[str, ...]) -> dict[str, Any]:
    return {
        "recompute_protocol": RECOMPUTE_PROTOCOL,
        "return_convention": RETURN_CONVENTION_VERSION,
        "phases": list(phases),
        "research_window": normalize_value(handle.manifest["parameters"]["research_window"]),
        "benchmark_code": "510300",
        "execution_notional": 1_000_000.0,
        "lot": 100,
        "bootstrap_n": 10_000,
        "bootstrap_seed": 20261210,
    }


def result_json_bytes(payload: Mapping[str, Any]) -> bytes:
    text = json.dumps(
        normalize_value(payload),
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    )
    return (text + "\n").encode("utf-8")


def result_sha256(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(result_json_bytes(payload)).hexdigest()


def write_recompute_result(payload: Mapping[str, Any], path: Path | str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        handle.write(result_json_bytes(payload).decode("utf-8"))
    return path


def partial_year_flags(calendar: Sequence[dt.date], window_start: dt.date, window_end: dt.date) -> dict[int, bool]:
    """Mark calendar years not fully covered by the frozen research window."""

    open_dates = sorted(calendar)
    years = sorted({day.year for day in open_dates} | {window_start.year, window_end.year})
    flags: dict[int, bool] = {}
    for year in years:
        partial = False
        if year == window_start.year:
            if any(day.year == year and day < window_start for day in open_dates):
                partial = True
            elif window_start > dt.date(year, 1, 2):
                partial = True
        if year == window_end.year and window_end < dt.date(year, 12, 31):
            partial = True
        flags[year] = partial
    return flags


def require_accepted_report(case: str, report: Any) -> dict[str, Any]:
    summary = report.get("summary") if isinstance(report, dict) else None
    unexplained = summary.get("n_unexplained") if isinstance(summary, dict) else None
    integrity_errors = summary.get("integrity_errors") if isinstance(summary, dict) else None
    if (
        not isinstance(summary, dict)
        or summary.get("accepted") is not True
        or isinstance(unexplained, bool)
        or not isinstance(unexplained, int)
        or unexplained != 0
        or not isinstance(integrity_errors, list)
        or bool(integrity_errors)
        or summary.get("no_events") is True
        or summary.get("coverage_complete") is False
    ):
        raise RecomputeVerificationError(
            f"{case} independent Python/DuckDB reconciliation is not accepted: {summary!r}"
        )
    for field in ("n_keys", "n_expected_keys"):
        value = summary.get(field)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value <= 0):
            raise RecomputeVerificationError(f"{case} reconciliation has no positive coverage for {field}: {summary!r}")
    return summary


def values_close(left: Any, right: Any, *, tolerance: float = 1e-12) -> bool:
    if left is None or right is None:
        return left is None and right is None
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        left_f = float(left)
        right_f = float(right)
        if not (math.isfinite(left_f) and math.isfinite(right_f)):
            return False
        return abs(left_f - right_f) <= tolerance * max(1.0, abs(left_f), abs(right_f))
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        return len(left) == len(right) and all(
            values_close(a, b, tolerance=tolerance) for a, b in zip(left, right, strict=True)
        )
    if isinstance(left, dict) and isinstance(right, dict):
        return set(left) == set(right) and all(values_close(left[key], right[key], tolerance=tolerance) for key in left)
    return left == right
