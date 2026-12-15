"""Read-only comparison of archived research results with recomputed results."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from qp.research.freeze.source import sha256_file
from qp.research.validation.common import normalize_value

from .common import values_close
from .errors import RecomputeError

_PHASE3_SECTIONS = (
    "full_sample",
    "timing_slices",
    "sectors",
    "sector_holm",
    "years",
    "stability",
    "classification",
)
_PHASE4_SECTIONS = (
    "candidates",
    "holm_family",
    "overlap_week_keys",
    "any_worth_v2_hypothesis",
    "conclusion",
)
_PHASE5_OLD_TO_NEW = {
    "c13": "c13",
    "ew_20d": "ew_broad_20d",
    "benchmark_510300": "benchmark_510300",
}
_PHASE5_FIELDS = (
    "metrics",
    "yearly",
    "rolling_3y",
    "return_status",
    "avg_exposure",
    "avg_positions",
    "min_positions",
    "max_positions",
    "avg_turnover",
    "initial_nav",
    "final_nav",
    "nav_count",
    "nav_min",
    "nav_max",
    "rebalances_count",
    "missing_events",
)


def _flatten(value: Any, prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    if isinstance(value, dict):
        if not value:
            out[prefix] = {}
            return out
        for key in sorted(value, key=str):
            child = f"{prefix}.{key}" if prefix else str(key)
            out.update(_flatten(value[key], child))
    else:
        out[prefix] = normalize_value(value)
    return out


def _diff_paths(
    old: dict[str, Any],
    new: dict[str, Any],
    *,
    prefix: str = "",
    tolerance: float = 1e-12,
) -> list[dict[str, Any]]:
    old_flat = _flatten(old, prefix)
    new_flat = _flatten(new, prefix)
    differences: list[dict[str, Any]] = []
    for path in sorted(set(old_flat) | set(new_flat)):
        if path not in old_flat:
            differences.append({"path": path, "change": "added", "old": None, "new": new_flat[path]})
            continue
        if path not in new_flat:
            differences.append({"path": path, "change": "removed", "old": old_flat[path], "new": None})
            continue
        old_value = old_flat[path]
        new_value = new_flat[path]
        if values_close(old_value, new_value, tolerance=tolerance):
            continue
        delta = None
        if (
            isinstance(old_value, (int, float))
            and isinstance(new_value, (int, float))
            and not isinstance(old_value, bool)
            and not isinstance(new_value, bool)
            and math.isfinite(float(old_value))
            and math.isfinite(float(new_value))
        ):
            delta = float(new_value) - float(old_value)
        differences.append(
            {
                "path": path,
                "change": "changed",
                "old": old_value,
                "new": new_value,
                "delta": delta,
            }
        )
    return differences


def _load_unchanged(path: Path) -> tuple[dict[str, Any], str]:
    before = sha256_file(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise RecomputeError(f"archived result is not a JSON object: {path}")
    after = sha256_file(path)
    if before != after:
        raise RecomputeError(f"archived result changed while reading: {path}")
    return data, before


def _compare_present_sections(
    sections: tuple[str, ...],
    archived: dict[str, Any],
    recomputed: dict[str, Any],
    *,
    tolerance: float,
) -> list[dict[str, Any]]:
    collected: list[dict[str, Any]] = []
    for section in sections:
        old_present = section in archived
        new_present = section in recomputed
        if not old_present and not new_present:
            continue
        old_value = archived.get(section)
        new_value = recomputed.get(section)
        if old_present and new_present and isinstance(old_value, dict) and isinstance(new_value, dict):
            collected.extend(_diff_paths(old_value, new_value, prefix=section, tolerance=tolerance))
        else:
            old_map = {section: old_value} if old_present else {}
            new_map = {section: new_value} if new_present else {}
            collected.extend(_diff_paths(old_map, new_map, tolerance=tolerance))
    return collected


def _compare_phase3(archived: dict[str, Any], recomputed: dict[str, Any], *, tolerance: float) -> dict[str, Any]:
    collected = _compare_present_sections(_PHASE3_SECTIONS, archived, recomputed, tolerance=tolerance)
    return {
        "sections": list(_PHASE3_SECTIONS),
        "differences": collected,
        "n_differences": len(collected),
    }


def _compare_phase4(archived: dict[str, Any], recomputed: dict[str, Any], *, tolerance: float) -> dict[str, Any]:
    collected = _compare_present_sections(_PHASE4_SECTIONS, archived, recomputed, tolerance=tolerance)
    return {
        "sections": list(_PHASE4_SECTIONS),
        "differences": collected,
        "n_differences": len(collected),
    }


def _compare_phase5(
    archived: dict[str, Any],
    recomputed: dict[str, Any],
    *,
    tolerance: float,
) -> dict[str, Any]:
    recomputed_portfolios = recomputed.get("portfolios", {})
    collected: list[dict[str, Any]] = []
    compared: list[str] = []
    missing_old: list[str] = []
    uncompared: dict[str, dict[str, list[str]]] = {}
    for old_name, new_name in _PHASE5_OLD_TO_NEW.items():
        if old_name not in archived:
            missing_old.append(old_name)
            continue
        old_portfolio = archived.get(old_name, {})
        new_portfolio = recomputed_portfolios.get(new_name, {})
        old_sections = {field: old_portfolio.get(field) for field in _PHASE5_FIELDS if field in old_portfolio}
        new_sections = {field: new_portfolio.get(field) for field in _PHASE5_FIELDS if field in new_portfolio}
        collected.extend(
            _diff_paths(
                old_sections,
                new_sections,
                prefix=new_name,
                tolerance=tolerance,
            )
        )
        compared.append(new_name)
        uncompared[new_name] = {
            "old_only": sorted(set(old_portfolio) - set(old_sections)),
            "new_only": sorted(set(new_portfolio) - set(new_sections)),
        }
    return {
        "mapping": {"old_ew_20d": "ew_broad_20d"},
        "compared_portfolios": compared,
        "missing_old_portfolios": missing_old,
        "new_only_portfolios": sorted(set(recomputed_portfolios) - set(compared)),
        "uncompared_fields_by_portfolio": uncompared,
        "differences": collected,
        "n_differences": len(collected),
    }


def compare_archived_results(
    recomputed: dict[str, Any],
    *,
    phase3_path: Path | str | None = None,
    phase4_path: Path | str | None = None,
    phase5_path: Path | str | None = None,
    tolerance: float = 1e-12,
) -> dict[str, Any]:
    """Compare archived JSON result files against a recomputed report without modifying them."""

    output: dict[str, Any] = {}
    if phase3_path is not None:
        path = Path(phase3_path)
        archived, digest = _load_unchanged(path)
        entry = _compare_phase3(archived, recomputed.get("results", {}).get("phase3", {}), tolerance=tolerance)
        output["phase3"] = {"path": str(path), "sha256": digest, **entry}
    if phase4_path is not None:
        path = Path(phase4_path)
        archived, digest = _load_unchanged(path)
        entry = _compare_phase4(archived, recomputed.get("results", {}).get("phase4", {}), tolerance=tolerance)
        output["phase4"] = {"path": str(path), "sha256": digest, **entry}
    if phase5_path is not None:
        path = Path(phase5_path)
        archived, digest = _load_unchanged(path)
        entry = _compare_phase5(archived, recomputed.get("results", {}).get("phase5", {}), tolerance=tolerance)
        output["phase5"] = {"path": str(path), "sha256": digest, **entry}
    return output
