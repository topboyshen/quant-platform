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


_C3_ALLOWED_STATUSES = frozenset({"excluded", "pending", "missing_price", "unfillable", "matured"})
_C3_MATURED_FIELDS = (
    "entry_date",
    "exit_date",
    "entry_price",
    "buy_price",
    "shares",
    "buy_amount",
    "buy_fee",
    "cash_after_buy",
    "exit_price",
    "sell_price",
    "sell_amount",
    "sell_fee",
    "cash_final",
    "gross_return",
    "net_return",
)
_PHASE3_ALLOWED_STATUSES = frozenset({"pending", "missing_price", "unfillable", "matured", "missing_benchmark"})
_PHASE3_MATURED_FIELDS = (
    "entry_price",
    "exit_price",
    "gross_return",
    "net_return",
    "buy_price",
    "shares",
    "buy_amount",
    "buy_fee",
    "cash_after_buy",
    "sell_price",
    "sell_amount",
    "sell_fee",
    "cash_final",
)
_PHASE4_ALLOWED_STATUSES = frozenset({"pending", "missing_price", "unfillable", "matured"})
_PHASE4_MATURED_FIELDS = _PHASE3_MATURED_FIELDS
_C13_REBALANCE_REQUIRED_FIELDS = (
    "signal_date",
    "execute_date",
    "target",
    "eligible",
    "missing",
    "fills",
    "traded",
    "value_open",
    "n_target",
    "n_eligible",
    "cash_after",
    "shares_after",
    "nav_close",
)
_C13_SUMMARY_REQUIRED_FIELDS = (
    "return_status",
    "initial_nav",
    "final_nav",
    "nav_count",
    "rebalances_count",
    "missing_events",
)


def _business_value_missing(value: Any) -> bool:
    normalized = normalize_value(value)
    return normalized is None or (isinstance(normalized, str) and not normalized.strip())


def business_value_problems(case: str, row: Mapping[str, Any], compare_fields: Sequence[str]) -> list[dict[str, str]]:
    """Return required-value problems for one reconciliation row under its business status."""

    fields = set(compare_fields)
    problems: list[dict[str, str]] = []

    def present(field: str) -> bool:
        return field in fields and field in row

    def missing(field: str) -> bool:
        return _business_value_missing(row.get(field))

    def require(required_fields: Sequence[str], reason: str) -> None:
        for field in required_fields:
            if present(field) and missing(field):
                problems.append({"field": field, "reason": reason})

    def status_value(allowed: frozenset[str], label: str) -> str | None:
        status = row.get("status")
        if not present("status"):
            return None
        if not isinstance(status, str) or not status.strip():
            problems.append({"field": "status", "reason": f"{label}_status_required"})
            return None
        if status not in allowed:
            problems.append({"field": "status", "reason": f"unknown_{label}_status"})
            return None
        return status

    if case == "c3_t20":
        require(("code", "data_date", "decision_date"), "c3_required_identity_field")
        status = status_value(_C3_ALLOWED_STATUSES, "c3")
        if present("selected"):
            selected = row.get("selected")
            if not isinstance(selected, bool):
                problems.append({"field": "selected", "reason": "c3_selected_must_be_boolean"})
            elif selected is False:
                if present("exclusion_reason") and missing("exclusion_reason"):
                    problems.append({"field": "exclusion_reason", "reason": "excluded_row_requires_reason"})
                if status is not None and status != "excluded":
                    problems.append({"field": "status", "reason": "unselected_row_must_be_excluded"})
            else:
                if present("exclusion_reason") and not missing("exclusion_reason"):
                    problems.append({"field": "exclusion_reason", "reason": "selected_row_must_not_have_reason"})
                if status == "excluded":
                    problems.append({"field": "status", "reason": "selected_row_cannot_be_excluded"})
        if status == "matured":
            require(_C3_MATURED_FIELDS, "c3_matured_row_requires_value")
    elif case == "phase3_t5_t10_t20":
        require(("code", "data_date", "decision_date"), "phase3_required_identity_field")
        status = status_value(_PHASE3_ALLOWED_STATUSES, "phase3")
        if status in {"missing_price", "unfillable", "matured", "missing_benchmark"}:
            require(("entry_date", "exit_date"), "phase3_status_requires_dates")
        if status in {"matured", "missing_benchmark"}:
            require(_PHASE3_MATURED_FIELDS, "phase3_matured_row_requires_value")
    elif case == "phase4_c1_c4":
        require(("candidate", "code", "data_date", "decision_date"), "phase4_required_identity_field")
        status = status_value(_PHASE4_ALLOWED_STATUSES, "phase4")
        if status == "matured":
            require(_PHASE4_MATURED_FIELDS, "phase4_matured_row_requires_value")
    elif case == "c13_same_pool":
        record_type = row.get("record_type")
        if present("record_type"):
            if _business_value_missing(record_type):
                problems.append({"field": "record_type", "reason": "c13_record_type_required"})
                record_type = None
            elif record_type not in {"summary", "rebalance"}:
                problems.append({"field": "record_type", "reason": "unknown_c13_record_type"})
        if present("portfolio") and missing("portfolio"):
            problems.append({"field": "portfolio", "reason": "c13_portfolio_required"})
        if record_type == "rebalance":
            require(_C13_REBALANCE_REQUIRED_FIELDS, "c13_rebalance_row_requires_value")
        elif record_type == "summary":
            require(_C13_SUMMARY_REQUIRED_FIELDS, "c13_summary_row_requires_value")
    return problems


def reconcile_results(
    case: str,
    *,
    left_name: str = "python",
    left_rows: Sequence[Mapping[str, Any]],
    right_name: str = "sql",
    right_rows: Sequence[Mapping[str, Any]],
    key_fields: Sequence[str],
    compare_fields: Sequence[str],
    expected_keys: Sequence[Sequence[Any]] | None = None,
    engines: Mapping[str, Any] | None = None,
    dataset_info: Mapping[str, Any] | None = None,
    parameters: Mapping[str, Any] | None = None,
    explanations: Mapping[str, Mapping[str, Any]] | None = None,
    left_metadata: Mapping[str, Any] | None = None,
    right_metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    integrity_errors: list[dict[str, Any]] = []
    expected_set: set[tuple[Any, ...]] | None = None
    if expected_keys is not None:
        expected_set = set()
        for expected_key in expected_keys:
            if len(expected_key) != len(key_fields):
                raise ValueError("expected key length does not match key_fields")
            expected_set.add(tuple(normalize_value(value) for value in expected_key))

    def index_rows(name: str, rows: Sequence[Mapping[str, Any]]) -> tuple[dict[tuple[Any, ...], dict], Counter]:
        indexed: dict[tuple[Any, ...], dict] = {}
        counts: Counter = Counter()
        for row_index, row in enumerate(rows):
            if not isinstance(row, Mapping):
                integrity_errors.append(
                    {
                        "code": "invalid_row",
                        "severity": "error",
                        "table": case,
                        "message": f"output row is not an object in {name}",
                        "details": {"engine": name, "row_index": row_index, "type": type(row).__name__},
                    }
                )
                continue
            key_values: list[Any] = []
            empty_components: list[str] = []
            for field in key_fields:
                if field not in row:
                    integrity_errors.append(
                        {
                            "code": "empty_key",
                            "severity": "error",
                            "table": case,
                            "message": f"output row lacks key field {field!r} in {name}",
                            "details": {
                                "engine": name,
                                "row_index": row_index,
                                "field": field,
                                "reason": "missing_key_field",
                            },
                        }
                    )
                    empty_components.append(field)
                    key_values.append(normalize_value(None))
                    continue
                value = normalize_value(row.get(field))
                if value is None:
                    # C13 summary rows legitimately carry a null execute_date; every
                    # other null key component is an empty key and must be rejected.
                    nullable_summary_key = field == "execute_date" and str(row.get("record_type") or "") == "summary"
                    if not nullable_summary_key:
                        empty_components.append(field)
                        integrity_errors.append(
                            {
                                "code": "empty_key",
                                "severity": "error",
                                "table": case,
                                "message": f"output row has a null key field {field!r} in {name}",
                                "details": {
                                    "engine": name,
                                    "row_index": row_index,
                                    "field": field,
                                    "reason": "null_key_field",
                                },
                            }
                        )
                elif isinstance(value, str) and not value.strip():
                    empty_components.append(field)
                    integrity_errors.append(
                        {
                            "code": "empty_key",
                            "severity": "error",
                            "table": case,
                            "message": f"output row has a blank key field {field!r} in {name}",
                            "details": {
                                "engine": name,
                                "row_index": row_index,
                                "field": field,
                                "reason": "blank_key_field",
                            },
                        }
                    )
                key_values.append(value)
            if len(empty_components) == len(key_fields):
                integrity_errors.append(
                    {
                        "code": "empty_key",
                        "severity": "error",
                        "table": case,
                        "message": f"output row has an all-empty key in {name}",
                        "details": {
                            "engine": name,
                            "row_index": row_index,
                            "key_fields": list(key_fields),
                            "reason": "all_key_fields_empty",
                        },
                    }
                )
            key = tuple(key_values)
            for problem in business_value_problems(case, row, compare_fields):
                integrity_errors.append(
                    {
                        "code": "invalid_business_value",
                        "severity": "error",
                        "table": case,
                        "message": (
                            f"output row has invalid business value for {problem['field']!r} in {name}: "
                            f"{problem['reason']}"
                        ),
                        "details": {
                            "engine": name,
                            "row_index": row_index,
                            "key": dict(zip(key_fields, key, strict=True)),
                            "field": problem["field"],
                            "reason": problem["reason"],
                        },
                    }
                )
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
    missing_expected_keys: list[tuple[Any, ...]] = []
    unexpected_keys: list[tuple[Any, ...]] = []
    if expected_set is not None:
        actual_keys = set(all_keys)
        for expected_key in sorted(expected_set - actual_keys, key=_key_sort_value):
            missing_expected_keys.append(expected_key)
            integrity_errors.append(
                {
                    "code": "missing_expected_key",
                    "severity": "error",
                    "table": case,
                    "message": "expected reconciliation key is missing from both engines",
                    "details": {
                        "key_fields": list(key_fields),
                        "key": dict(zip(key_fields, expected_key, strict=True)),
                    },
                }
            )
        for unexpected_key in sorted(actual_keys - expected_set, key=_key_sort_value):
            unexpected_keys.append(unexpected_key)
            integrity_errors.append(
                {
                    "code": "unexpected_key",
                    "severity": "error",
                    "table": case,
                    "message": "reconciliation key is not part of the expected key set",
                    "details": {
                        "key_fields": list(key_fields),
                        "key": dict(zip(key_fields, unexpected_key, strict=True)),
                    },
                }
            )
    no_events = not all_keys or (expected_set is not None and not expected_set)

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
                if field not in left or field not in right:
                    integrity_errors.append(
                        {
                            "code": "missing_field",
                            "severity": "error",
                            "table": case,
                            "message": f"required field {field!r} is missing from one or both engines",
                            "details": {
                                "key": key_dict,
                                "field": field,
                                left_name + "_has_field": field in left,
                                right_name + "_has_field": field in right,
                            },
                        }
                    )
                    continue
                left_value = normalize_value(left[field])
                right_value = normalize_value(right[field])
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
        "n_expected_keys": len(expected_set) if expected_set is not None else None,
        "n_missing_expected_keys": len(missing_expected_keys),
        "n_unexpected_keys": len(unexpected_keys),
        "coverage_complete": expected_set is None or (not missing_expected_keys and not unexpected_keys),
        "no_events": bool(no_events),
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
