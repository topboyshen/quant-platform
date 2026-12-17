"""Per-event reconciliation, field-level diff classification and reports."""

from __future__ import annotations

import json
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .common import normalize_value

# Registry entry shape:
# id -> {
#   "scope": case name or "*",
#   "fields": ["field", ...] or None,
#   "diff_types": ["numeric_precision", ...] or None,
#   "description": "...",
# }
# Only differences with a registered explanation are countable as explained;
# anything else blocks acceptance by keeping n_unexplained > 0.
EXPLAINED_DIFFERENCES: dict[str, dict[str, Any]] = {
    "c13_floating_accumulation": {
        "scope": "c13_same_pool",
        "fields": [
            "value_open",
            "turnover",
            "traded",
            "nav_close",
            "initial_nav",
            "final_nav",
            "nav_min",
            "nav_max",
            "avg_exposure",
            "avg_positions",
            "avg_turnover",
            "total_return",
            "cagr",
            "vol",
            "sharpe",
            "max_drawdown",
            "yearly",
            "rolling_3y",
        ],
        "diff_types": ["numeric_precision"],
        "description": (
            "Explained IEEE-754 precision difference: the existing phase-5 Python engine "
            "accumulates mark-to-market values sequentially in dict order and computes "
            "statistics with Python's exact-ratio pstdev/median; the independent DuckDB SQL "
            "engine uses unordered SUM/AVG/STDDEV_POP/POWER. Differences are bounded by "
            "<=1e-12 relative; quantities, fills, fees, cash rounding, dates, targets and "
            "status fields must still match exactly."
        ),
    },
}


def _lookup_explanation(
    case: str,
    field: str,
    diff_type: str,
    explanations: Mapping[str, Mapping[str, Any]] | None,
) -> tuple[str, str] | None:
    registry = EXPLAINED_DIFFERENCES if explanations is None else explanations
    for explanation_id, entry in registry.items():
        scope = entry.get("scope", "*")
        if scope not in {"*", case}:
            continue
        fields = entry.get("fields")
        if fields is not None and field not in fields:
            continue
        diff_types = entry.get("diff_types")
        if diff_types is not None and diff_type not in diff_types:
            continue
        return explanation_id, str(entry.get("description") or explanation_id)
    return None


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _leaf_diff_is_precision(left: Any, right: Any) -> bool:
    if left is None and right is None:
        return True
    if isinstance(left, bool) or isinstance(right, bool):
        return left == right
    if _is_number(left) and _is_number(right):
        if left == right:
            return True
        if isinstance(left, float) or isinstance(right, float):
            lf, rf = float(left), float(right)
            if math.isfinite(lf) and math.isfinite(rf):
                return abs(lf - rf) <= 1e-12 * max(1.0, abs(lf), abs(rf))
        return False
    if isinstance(left, dict) and isinstance(right, dict):
        if set(left) != set(right):
            return False
        return all(_leaf_diff_is_precision(left[k], right[k]) for k in left)
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        if len(left) != len(right):
            return False
        return all(_leaf_diff_is_precision(a, b) for a, b in zip(left, right, strict=True))
    return left == right


def _structured_has_precision_diff(left: Any, right: Any) -> bool:
    if isinstance(left, dict) and isinstance(right, dict) and set(left) == set(right):
        return any(_leaf_diff_is_precision(left[k], right[k]) and left[k] != right[k] for k in left)
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)) and len(left) == len(right):
        return any(_leaf_diff_is_precision(a, b) and a != b for a, b in zip(left, right, strict=True))
    return False


def _diff_type(field: str, left: Any, right: Any) -> str | None:
    if left is None and right is None:
        return None
    if left is None or right is None:
        return "null_mismatch"
    if isinstance(left, bool) or isinstance(right, bool):
        return None if left == right else "boolean_mismatch"
    if _is_number(left) and _is_number(right):
        if left == right:
            return None
        if isinstance(left, float) or isinstance(right, float):
            left_f = float(left)
            right_f = float(right)
            if math.isfinite(left_f) and math.isfinite(right_f):
                delta = abs(left_f - right_f)
                scale = max(1.0, abs(left_f), abs(right_f))
                if delta <= 1e-12 * scale:
                    return "numeric_precision"
        return "numeric_mismatch"
    if isinstance(left, (dict, list, tuple)) or isinstance(right, (dict, list, tuple)):
        if normalize_value(left) == normalize_value(right):
            return None
        if _leaf_diff_is_precision(left, right) and _structured_has_precision_diff(left, right):
            return "numeric_precision"
        return "structured_value_mismatch"
    if left == right:
        return None
    if field == "status":
        return "status_mismatch"
    if field == "exclusion_reason" or field.endswith("_reason"):
        return "reason_mismatch"
    if field.endswith("_date") or field in {"entry_date", "exit_date", "signal_date", "execute_date"}:
        return "date_mismatch"
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return "numeric_mismatch"
    return "value_mismatch"


def _key_sort_value(value: Any) -> str:
    normalized = normalize_value(value)
    return json.dumps(normalized, ensure_ascii=False, sort_keys=True)


def reconcile_results(
    case: str,
    *,
    left_name: str = "python",
    left_rows: Sequence[Mapping[str, Any]],
    right_name: str = "sql",
    right_rows: Sequence[Mapping[str, Any]],
    key_fields: Sequence[str],
    compare_fields: Sequence[str],
    engines: Mapping[str, Any] | None = None,
    dataset_info: Mapping[str, Any] | None = None,
    parameters: Mapping[str, Any] | None = None,
    explanations: Mapping[str, Mapping[str, Any]] | None = None,
    left_metadata: Mapping[str, Any] | None = None,
    right_metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    integrity_errors: list[dict[str, Any]] = []

    def index_rows(name: str, rows: Sequence[Mapping[str, Any]]) -> tuple[dict[tuple[Any, ...], dict], Counter]:
        indexed: dict[tuple[Any, ...], dict] = {}
        counts: Counter = Counter()
        for row in rows:
            key = tuple(normalize_value(row.get(field)) for field in key_fields)
            counts[key] += 1
            if key not in indexed:
                indexed[key] = dict(row)
        for key, count in sorted(counts.items(), key=lambda item: _key_sort_value(item[0])):
            if count > 1:
                integrity_errors.append(
                    {
                        "code": "duplicate_key",
                        "severity": "error",
                        "table": case,
                        "message": f"duplicate output key in {name}",
                        "details": {
                            "engine": name,
                            "key_fields": list(key_fields),
                            "key": dict(zip(key_fields, key, strict=True)),
                            "count": count,
                        },
                    }
                )
        return indexed, counts

    left_index, _ = index_rows(left_name, left_rows)
    right_index, _ = index_rows(right_name, right_rows)
    all_keys = sorted(set(left_index) | set(right_index), key=_key_sort_value)
    if not all_keys:
        integrity_errors.append(
            {
                "code": "empty_results",
                "severity": "error",
                "table": case,
                "message": "reconciliation has no output keys to compare; empty evidence cannot be accepted",
                "details": {"left_rows": len(left_rows), "right_rows": len(right_rows)},
            }
        )

    events: list[dict[str, Any]] = []
    differences: list[dict[str, Any]] = []
    field_counts: Counter = Counter()
    type_counts: Counter = Counter()
    explained_count = 0
    unexplained_count = 0
    matched_keys = 0

    for key in all_keys:
        key_dict = dict(zip(key_fields, key, strict=True))
        left = left_index.get(key)
        right = right_index.get(key)
        diffs: list[dict[str, Any]] = []
        if left is None or right is None:
            diff_type = "extra_key" if left is None else "missing_key"
            diff = {
                "key": key_dict,
                "field": "__record__",
                "python": normalize_value(left),
                "sql": normalize_value(right),
                "diff_type": diff_type,
                "explained": False,
                "explanation_id": None,
                "explanation": None,
            }
            diffs.append(diff)
        else:
            for field in compare_fields:
                left_value = normalize_value(left.get(field))
                right_value = normalize_value(right.get(field))
                diff_type = _diff_type(field, left_value, right_value)
                if diff_type is None:
                    continue
                explanation = _lookup_explanation(case, field, diff_type, explanations)
                diff = {
                    "key": key_dict,
                    "field": field,
                    "python": left_value,
                    "sql": right_value,
                    "diff_type": diff_type,
                    "explained": explanation is not None,
                    "explanation_id": explanation[0] if explanation else None,
                    "explanation": explanation[1] if explanation else None,
                }
                diffs.append(diff)
        if diffs:
            for diff in diffs:
                field_counts[diff["field"]] += 1
                type_counts[diff["diff_type"]] += 1
                differences.append(diff)
                if diff["explained"]:
                    explained_count += 1
                else:
                    unexplained_count += 1
        else:
            matched_keys += 1
        event_entry: dict[str, Any] = {
            "key": key_dict,
            "match": not diffs,
            "diffs": diffs,
            left_name: normalize_value(left),
            right_name: normalize_value(right),
        }
        if left_name != "python":
            event_entry["python"] = normalize_value(left)
        if right_name != "sql":
            event_entry["sql"] = normalize_value(right)
        events.append(event_entry)

    summary = {
        "n_keys": len(all_keys),
        "n_matched_keys": matched_keys,
        "n_diff_keys": len(all_keys) - matched_keys,
        "difference_count": len(differences),
        "explained_count": explained_count,
        "n_explained": explained_count,
        "n_unexplained": unexplained_count,
        "field_diff_counts": dict(sorted(field_counts.items())),
        "diff_type_counts": dict(sorted(type_counts.items())),
        "integrity_errors": integrity_errors,
        "accepted": unexplained_count == 0 and not integrity_errors,
    }
    minimal = None
    unexplained_differences = [diff for diff in differences if not diff["explained"]]
    if unexplained_differences:
        candidate = unexplained_differences[0]
        minimal = {
            "case": case,
            "key": candidate["key"],
            "field": candidate["field"],
            "diff_type": candidate["diff_type"],
            "python": candidate["python"],
            "sql": candidate["sql"],
            "explained": candidate["explained"],
            "explanation_id": candidate["explanation_id"],
        }
    engine_summary = dict(engines or {})
    if left_metadata:
        engine_summary.setdefault(left_name, {}).update(dict(left_metadata))
    if right_metadata:
        engine_summary.setdefault(right_name, {}).update(dict(right_metadata))
    return {
        "case": case,
        "dataset": normalize_value(dataset_info) if dataset_info is not None else None,
        "parameters": normalize_value(parameters) if parameters is not None else None,
        "engines": normalize_value(engine_summary),
        "events": events,
        "differences": differences,
        "explained_differences": [
            {
                "id": explanation_id,
                "description": str(entry.get("description") or explanation_id),
            }
            for explanation_id, entry in (EXPLAINED_DIFFERENCES if explanations is None else explanations).items()
        ],
        "summary": summary,
        "minimal_failure_sample": minimal,
    }


def write_report(report: Mapping[str, Any], path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        json.dump(normalize_value(report), handle, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
        handle.write("\n")
    return path
