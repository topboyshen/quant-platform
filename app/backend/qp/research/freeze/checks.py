"""Integrity, duplicate, alignment and visibility checks for freeze rows."""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

from .errors import Issue
from .source import SourceBundle


def _key_text(value: Any) -> Any:
    return value.isoformat() if hasattr(value, "isoformat") else value


def _duplicates(
    bundle: SourceBundle,
    table: str,
    fields: tuple[str, ...],
    code: str,
    description: str,
) -> None:
    counter: Counter[tuple[Any, ...]] = Counter(
        tuple(_key_text(row.get(field)) for field in fields) for row in bundle.rows[table]
    )
    duplicates = [key for key, count in counter.items() if count > 1]
    if duplicates:
        bundle.issues.append(
            Issue(
                code,
                "error",
                table,
                description,
                {
                    "primary_key": list(fields),
                    "duplicate_key_count": len(duplicates),
                    "duplicate_row_count": sum(counter[key] - 1 for key in duplicates),
                    "samples": [list(key) for key in duplicates[:5]],
                },
            )
        )


def _is_bad_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not math.isfinite(float(value))


def validate_rows(bundle: SourceBundle) -> list[Issue]:
    issues = bundle.issues
    rows = bundle.rows

    _duplicates(bundle, "bars_raw", ("code", "date"), "duplicate_bar", "duplicate raw bar (code, date)")
    _duplicates(
        bundle,
        "adjust_factors",
        ("code", "date"),
        "duplicate_adjust_factor",
        "duplicate adjust_factor row (code, date)",
    )
    _duplicates(bundle, "calendar", ("date",), "duplicate_calendar_date", "duplicate calendar date")
    _duplicates(bundle, "instruments", ("code",), "duplicate_instrument", "duplicate instrument code")
    _duplicates(
        bundle,
        "universe",
        ("as_of", "code"),
        "duplicate_universe_row",
        "duplicate universe row (as_of, code)",
    )
    _duplicates(
        bundle,
        "corporate_actions",
        ("code", "ex_date", "type"),
        "duplicate_corporate_action",
        "duplicate corporate action key",
    )
    _duplicates(bundle, "quality", ("code",), "duplicate_quality", "duplicate quality row")
    _duplicates(
        bundle,
        "events",
        ("event_set", "code", "data_date"),
        "duplicate_event",
        "duplicate event key (event_set, code, data_date)",
    )
    _duplicates(
        bundle,
        "decisions",
        ("event_set", "event_id", "decision_date"),
        "duplicate_decision",
        "duplicate decision key (event_set, event_id, decision_date)",
    )

    # Required key/date fields and numeric sanity.
    bar_keys: set[tuple[str, Any]] = set()
    for index, row in enumerate(rows["bars_raw"]):
        if row.get("code") is None or row.get("date") is None:
            issues.append(
                Issue(
                    "missing_required_field",
                    "error",
                    "bars_raw",
                    "raw bar requires code and date",
                    {"row_index": index},
                )
            )
            continue
        bar_keys.add((row["code"], row["date"]))
        for field in ("open", "high", "low", "close", "volume", "amount"):
            value = row.get(field)
            if value is not None and _is_bad_number(value):
                issues.append(
                    Issue(
                        "non_finite_price",
                        "error",
                        "bars_raw",
                        f"raw bar {field} is not finite",
                        {"code": row["code"], "date": row["date"].isoformat(), "field": field},
                    )
                )
            if field in {"open", "high", "low", "close"} and value is not None and value <= 0:
                issues.append(
                    Issue(
                        "non_positive_price",
                        "error",
                        "bars_raw",
                        f"raw bar {field} must be positive",
                        {"code": row["code"], "date": row["date"].isoformat(), "field": field},
                    )
                )
        if all(row.get(field) is None for field in ("open", "high", "low", "close")):
            issues.append(
                Issue(
                    "missing_price_field",
                    "warning",
                    "bars_raw",
                    "raw bar has no OHLC price fields",
                    {"code": row["code"], "date": row["date"].isoformat()},
                )
            )

    zero_volume = 0
    for row in rows["bars_raw"]:
        volume = row.get("volume")
        if volume is not None and math.isfinite(float(volume)):
            if volume == 0:
                zero_volume += 1
            elif volume < 0:
                issues.append(
                    Issue(
                        "negative_volume",
                        "error",
                        "bars_raw",
                        "raw bar volume must not be negative",
                        {"code": row["code"], "date": row["date"].isoformat(), "volume": volume},
                    )
                )
    if zero_volume:
        issues.append(
            Issue(
                "zero_volume_bar",
                "warning",
                "bars_raw",
                "suspended/zero-volume raw bars are preserved",
                {"count": zero_volume},
            )
        )

    adjust_keys: set[tuple[str, Any]] = set()
    null_adjust_prices = 0
    for index, row in enumerate(rows["adjust_factors"]):
        if row.get("code") is None or row.get("date") is None:
            issues.append(
                Issue(
                    "missing_required_field",
                    "error",
                    "adjust_factors",
                    "adjust_factor requires code and date",
                    {"row_index": index},
                )
            )
            continue
        adjust_keys.add((row["code"], row["date"]))
        for field in ("split_factor", "adj_open", "adj_high", "adj_low", "adj_close", "total_return_factor"):
            value = row.get(field)
            if value is not None and _is_bad_number(value):
                issues.append(
                    Issue(
                        "non_finite_price",
                        "error",
                        "adjust_factors",
                        f"adjust_factor {field} is not finite",
                        {"code": row["code"], "date": row["date"].isoformat(), "field": field},
                    )
                )
            if field in {"adj_open", "adj_high", "adj_low", "adj_close"}:
                if value is None:
                    null_adjust_prices += 1
                elif value <= 0:
                    issues.append(
                        Issue(
                            "non_positive_price",
                            "error",
                            "adjust_factors",
                            f"adjust_factor {field} must be positive",
                            {"code": row["code"], "date": row["date"].isoformat(), "field": field},
                        )
                    )
    if null_adjust_prices:
        issues.append(
            Issue(
                "missing_adjusted_price",
                "warning",
                "adjust_factors",
                "adjust records contain NULL price fields; they stay NULL under the price-basis rule",
                {"field_count": null_adjust_prices},
            )
        )

    orphan_adjust = sorted(adjust_keys - bar_keys)
    if orphan_adjust:
        issues.append(
            Issue(
                "orphan_adjust_factor",
                "error",
                "adjust_factors",
                "adjust_factor rows exist without a matching raw bar",
                {
                    "count": len(orphan_adjust),
                    "samples": [[code, _key_text(day)] for code, day in orphan_adjust[:5]],
                },
            )
        )
    bars_without_adjust = sorted(bar_keys - adjust_keys)
    if bars_without_adjust:
        issues.append(
            Issue(
                "missing_adjust_record",
                "warning",
                "bars_adjusted",
                "bars without adjust_factor rows use the raw-price fallback",
                {
                    "count": len(bars_without_adjust),
                    "samples": [[code, _key_text(day)] for code, day in bars_without_adjust[:5]],
                },
            )
        )

    calendar_rows = rows["calendar"]
    calendar_open_dates = {row["date"] for row in calendar_rows if row.get("is_open")}
    calendar_all_dates = [row["date"] for row in calendar_rows if row.get("date") is not None]
    if calendar_all_dates:
        calendar_min, calendar_max = min(calendar_all_dates), max(calendar_all_dates)
        bad_calendar_bars = [
            row
            for row in rows["bars_raw"]
            if row.get("date") is not None
            and calendar_min <= row["date"] <= calendar_max
            and row["date"] not in calendar_open_dates
        ]
        if bad_calendar_bars:
            issues.append(
                Issue(
                    "bar_on_non_open_day",
                    "error",
                    "bars_raw",
                    "raw bars fall on a calendar day that is not open",
                    {
                        "count": len(bad_calendar_bars),
                        "samples": [[row["code"], row["date"].isoformat()] for row in bad_calendar_bars[:5]],
                    },
                )
            )

    open_dates = bundle.open_dates
    for row in rows["decisions"]:
        if row["decision_date"] not in open_dates:
            issues.append(
                Issue(
                    "decision_date_not_open",
                    "error",
                    "decisions",
                    "decision date is not an open calendar day",
                    {
                        "event_id": row["event_id"],
                        "decision_date": row["decision_date"].isoformat(),
                    },
                )
            )

    instrument_codes = {row["code"] for row in rows["instruments"]}
    for row in rows["universe"]:
        first_bar = row.get("first_bar")
        last_bar = row.get("last_bar")
        eligible_from = row.get("eligible_from")
        if row["code"] not in instrument_codes:
            issues.append(
                Issue(
                    "universe_unknown_code",
                    "error",
                    "universe",
                    "universe code is not present in frozen instruments",
                    {"code": row["code"]},
                )
            )
        if row.get("as_of") is not None and row["as_of"] > bundle.research_end:
            issues.append(
                Issue(
                    "universe_as_of_after_research_window",
                    "error",
                    "universe",
                    "universe as_of date follows the research window end",
                    {"code": row["code"], "as_of": row["as_of"].isoformat()},
                )
            )
        if first_bar and last_bar and first_bar > last_bar:
            issues.append(
                Issue(
                    "universe_date_order",
                    "error",
                    "universe",
                    "universe first_bar follows last_bar",
                    {"code": row["code"]},
                )
            )
        if first_bar and eligible_from and eligible_from < first_bar:
            issues.append(
                Issue(
                    "universe_eligible_before_first_bar",
                    "error",
                    "universe",
                    "universe eligible_from precedes first_bar",
                    {
                        "code": row["code"],
                        "first_bar": first_bar.isoformat(),
                        "eligible_from": eligible_from.isoformat(),
                    },
                )
            )

    bar_counts: Counter[str] = Counter(row["code"] for row in rows["bars_raw"])
    for row in rows["instruments"]:
        first_bar = row.get("first_bar")
        last_bar = row.get("last_bar")
        if first_bar and last_bar and first_bar > last_bar:
            issues.append(
                Issue(
                    "instrument_date_order",
                    "error",
                    "instruments",
                    "instrument first_bar follows last_bar",
                    {"code": row["code"]},
                )
            )
        recorded = row.get("bars")
        actual = bar_counts.get(row["code"], 0)
        if recorded is not None and int(recorded) != actual:
            issues.append(
                Issue(
                    "instrument_bar_count_mismatch",
                    "error",
                    "instruments",
                    "instrument bar count disagrees with frozen raw bars in the research window",
                    {"code": row["code"], "recorded": int(recorded), "actual": actual},
                )
            )

    for row in rows["events"]:
        if row["code"] not in instrument_codes:
            issues.append(
                Issue(
                    "event_unknown_instrument",
                    "error",
                    "events",
                    "event code is not present in frozen instruments",
                    {"event_id": row["event_id"]},
                )
            )
        if row["first_decision_date"] > bundle.research_end:
            issues.append(
                Issue(
                    "event_after_research_window",
                    "error",
                    "events",
                    "event first decision date follows the research window end",
                    {"event_id": row["event_id"], "first_decision_date": row["first_decision_date"].isoformat()},
                )
            )
    return issues
