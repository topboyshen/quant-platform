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

CST = dt.timezone(dt.timedelta(hours=8))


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


def _date_or_none(value: Any) -> dt.date | None:
    if value is None:
        return None
    try:
        return _parse_optional_date(value)
    except (TypeError, ValueError):
        return None


def _visible_timestamp(value: Any) -> dt.datetime | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        parsed = value
    elif isinstance(value, dt.date):
        # A bare date does not establish a close-before visibility instant.
        return None
    elif isinstance(value, str):
        text = value.strip()
        if not text or ("T" not in text and " " not in text and len(text) <= 10):
            return None
        try:
            parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(CST)


def _provenance_value(row: dict[str, Any], keys: tuple[str, ...]) -> tuple[Any, str | None]:
    for key in keys:
        if key in row and row[key] is not None:
            value = row[key]
            if isinstance(value, str):
                value = value.strip()
            if value not in (None, ""):
                return value, key
    return None, None


PUBLICATION_TIME_FIELDS = ("published_at",)
AVAILABILITY_TIME_FIELDS = ("available_at", "source_available_at")
COLLECTION_TIME_FIELDS = ("collected_at", "ingested_at", "observed_at", "fetched_at")
PROVENANCE_TIME_FIELDS = PUBLICATION_TIME_FIELDS + AVAILABILITY_TIME_FIELDS + COLLECTION_TIME_FIELDS
BENCHMARK_CODE = "510300"


def _parse_provenance_time(value: Any) -> tuple[dt.datetime | None, str]:
    """Parse an explicit timestamp without silently treating a date as close-visible."""
    if isinstance(value, dt.datetime):
        parsed = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None, "missing"
        # Date-only ISO values do not establish an intraday visibility time.
        if "T" not in text and " " not in text and len(text) <= 10:
            return None, "date_only"
        try:
            parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None, "invalid"
    elif isinstance(value, dt.date):
        return None, "date_only"
    else:
        return None, "invalid"
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None, "invalid_timezone"
    return parsed.astimezone(CST), "ok"


def _row_provenance(row: dict[str, Any], as_of: dt.date) -> dict[str, Any]:
    source, source_key = _provenance_value(
        row, ("source", "source_name", "source_id", "provider", "vendor", "upstream_source")
    )
    version, version_key = _provenance_value(
        row,
        (
            "source_version",
            "snapshot_version",
            "snapshot_id",
            "source_snapshot",
            "source_revision",
            "revision",
            "version",
        ),
    )
    times: dict[str, dt.datetime] = {}
    date_only_fields: list[str] = []
    invalid_fields: list[str] = []
    for field in PROVENANCE_TIME_FIELDS:
        if field not in row or row[field] is None:
            continue
        raw = row[field]
        if isinstance(raw, str) and not raw.strip():
            continue
        parsed, reason = _parse_provenance_time(raw)
        if parsed is None:
            if reason == "date_only":
                date_only_fields.append(field)
            else:
                invalid_fields.append(field)
        else:
            times[field] = parsed
    close = dt.datetime.combine(as_of, dt.time(15), tzinfo=CST)
    after_close_fields = sorted(field for field, value in times.items() if value > close)
    conflict_reasons: list[str] = []
    published = next((times[field] for field in PUBLICATION_TIME_FIELDS if field in times), None)
    available = next((times[field] for field in AVAILABILITY_TIME_FIELDS if field in times), None)
    collections = [times[field] for field in COLLECTION_TIME_FIELDS if field in times]
    if published is not None and available is not None and available < published:
        conflict_reasons.append("available_before_published")
    for collected in collections:
        if published is not None and collected < published:
            conflict_reasons.append("collected_before_published")
            break
    for collected in collections:
        if available is not None and collected < available:
            conflict_reasons.append("collected_before_available")
            break
    if len(AVAILABILITY_TIME_FIELDS) == 2:
        av_values = [times[f] for f in AVAILABILITY_TIME_FIELDS if f in times]
        if len(av_values) == 2 and av_values[0] != av_values[1]:
            conflict_reasons.append("availability_aliases_conflict")
    # A source/version plus at least one explicit timestamp is required. Any
    # supplied timestamp later than the snapshot close is evidence of late
    # availability, even if another earlier timestamp is also present.
    provided = sorted(times)
    complete = bool(
        source is not None
        and version is not None
        and provided
        and not date_only_fields
        and not invalid_fields
        and not after_close_fields
        and not conflict_reasons
    )
    # Canonical independence signature: alias names and local collection times
    # cannot manufacture a new source revision. Conflicts were checked first.
    signature = (
        str(source) if source is not None else None,
        str(version) if version is not None else None,
        published.isoformat() if published is not None else None,
        available.isoformat() if available is not None else None,
    )
    return {
        "source": str(source) if source is not None else None,
        "version": str(version) if version is not None else None,
        "published_at": published,
        "available_at": available,
        "collected_at": max(collections) if collections else None,
        "times": times,
        "provided_time_fields": provided,
        "date_only_fields": sorted(date_only_fields),
        "invalid_fields": sorted(invalid_fields),
        "after_close_fields": after_close_fields,
        "conflict_reasons": sorted(set(conflict_reasons)),
        "complete": complete,
        "after_close": bool(after_close_fields),
        "date_only": bool(date_only_fields),
        "conflict": bool(conflict_reasons),
        "invalid": bool(invalid_fields),
        "signature": signature,
        "fields": (source_key, version_key),
    }


def _decision_usages(handle: FrozenDataset) -> tuple[list[dict[str, Any]], str, int]:
    """Read decision rows, distinguishing read failure, valid empty, and invalid fields."""
    try:
        rows = handle.read_table("decisions").to_pylist()
    except KeyError:
        return [], "read_error", 0
    except (AttributeError, OSError, TypeError, ValueError):
        return [], "read_error", 0
    if not isinstance(rows, list):
        return [], "invalid_fields", 1
    usages: list[dict[str, Any]] = []
    invalid_rows = 0
    for row in rows:
        if not isinstance(row, dict):
            invalid_rows += 1
            continue
        raw_code = row.get("code")
        code = raw_code.strip() if isinstance(raw_code, str) else raw_code
        day = _date_or_none(row.get("decision_date"))
        visible = _visible_timestamp(row.get("visible_at")) if row.get("visible_at") is not None else None
        explicit_benchmark = row.get("is_benchmark") is True or row.get("purpose") == "benchmark"
        if not isinstance(code, str) or not code or day is None:
            invalid_rows += 1
            continue
        if row.get("visible_at") is not None and visible is None:
            invalid_rows += 1
            continue
        usages.append(
            {"code": code, "decision_date": day, "visible": visible, "explicit_benchmark": explicit_benchmark}
        )
    if invalid_rows:
        status = "invalid_fields"
    elif not rows:
        status = "empty"
    else:
        status = "ok"
    return usages, status, invalid_rows


def _read_bars_table(handle: FrozenDataset) -> tuple[set[tuple[str, dt.date]] | None, str, int]:
    """Return decision-day bar coverage set; missing optional probe table falls back."""
    try:
        rows = handle.read_table("bars_raw").to_pylist()
    except KeyError:
        return None, "not_provided", 0
    except (AttributeError, OSError, TypeError, ValueError):
        return None, "read_error", 0
    if not isinstance(rows, list):
        return None, "invalid_fields", 1
    pairs: set[tuple[str, dt.date]] = set()
    invalid = 0
    for row in rows:
        if not isinstance(row, dict):
            invalid += 1
            continue
        raw_code = row.get("code")
        code = raw_code.strip() if isinstance(raw_code, str) else raw_code
        day = _date_or_none(row.get("date"))
        if not isinstance(code, str) or not code or day is None:
            invalid += 1
            continue
        pairs.add((code, day))
    if invalid:
        return pairs, "invalid_fields", invalid
    return pairs, ("empty" if not rows else "ok"), 0


def _has_bar_coverage(
    code: str,
    day: dt.date,
    record: dict[str, Any] | None,
    bars_pairs: set[tuple[str, dt.date]] | None,
    bars_status: str,
) -> bool:
    if bars_status in ("ok", "empty"):
        return bars_pairs is not None and (code, day) in bars_pairs
    if bars_status == "not_provided":
        return bool(
            record is not None
            and record["first_bar"] is not None
            and record["first_bar"] <= day
            and record["last_bar"] is not None
            and record["last_bar"] >= day
        )
    return False


def _portfolio_target_usages(report: dict[str, Any] | None) -> tuple[list[dict[str, Any]], str, int, int]:
    """Extract actual phase5 rebalance targets; report missing/invalid is not silently empty."""
    if report is None:
        return [], "not_provided", 0, 0
    results = report.get("results") if isinstance(report, dict) else None
    phase5 = results.get("phase5") if isinstance(results, dict) else None
    portfolios = phase5.get("portfolios") if isinstance(phase5, dict) else None
    if not isinstance(portfolios, dict):
        return [], "read_error", 0, 1
    usages: list[dict[str, Any]] = []
    invalid = 0
    total_rebalances = 0
    for portfolio_name, portfolio in sorted(portfolios.items()):
        if not isinstance(portfolio_name, str) or not isinstance(portfolio, dict):
            invalid += 1
            continue
        rebalances = portfolio.get("rebalances")
        if not isinstance(rebalances, list):
            invalid += 1
            continue
        for rebalance in rebalances:
            total_rebalances += 1
            if not isinstance(rebalance, dict):
                invalid += 1
                continue
            signal_date = _date_or_none(rebalance.get("signal_date"))
            raw_target = rebalance.get("target")
            codes: list[str] = []
            valid_target = True
            if isinstance(raw_target, list):
                for item in raw_target:
                    if isinstance(item, str) and item.strip():
                        codes.append(item.strip())
                    elif isinstance(item, dict) and isinstance(item.get("code"), str) and item["code"].strip():
                        codes.append(item["code"].strip())
                    else:
                        valid_target = False
            elif isinstance(raw_target, dict):
                for key in raw_target:
                    if isinstance(key, str) and key.strip():
                        codes.append(key.strip())
                    else:
                        valid_target = False
            else:
                valid_target = False
            if signal_date is None or not valid_target:
                invalid += 1
                continue
            usages.append({"portfolio": portfolio_name, "signal_date": signal_date, "target_codes": codes})
    if invalid:
        status = "invalid_fields"
    elif not portfolios:
        status = "empty"
    elif not usages and total_rebalances:
        status = "invalid_fields"
    else:
        status = "ok"
    return usages, status, invalid, total_rebalances


def _survivorship_audit(
    handle: FrozenDataset,
    recompute_report: dict[str, Any] | None = None,
    *,
    require_portfolio_check: bool = False,
) -> dict[str, Any]:
    """Audit point-in-time universe eligibility and actual decision/rebalance usage.

    Fail-closed: benchmark exceptions require explicit benchmark code and use;
    copied snapshots, inferred eligibility, conflicting/late/date-only source
    timestamps, missing bars, malformed/empty instruments, read errors and
    unverified usages cannot produce an overall pass.
    """
    window = handle.manifest.get("parameters", {}).get("research_window", {})
    start = dt.date.fromisoformat(str(window.get("start"))[:10])
    end = dt.date.fromisoformat(str(window.get("end"))[:10])
    try:
        universe = handle.read_table("universe").to_pylist()
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        universe = []
        universe_read_error = True
    else:
        universe_read_error = False
    try:
        instruments = handle.read_table("instruments").to_pylist()
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        instruments = []
        instruments_read_error = True
    else:
        instruments_read_error = False
    instrument_codes = {
        row["code"].strip()
        for row in instruments
        if isinstance(row, dict) and isinstance(row.get("code"), str) and row["code"].strip()
    }

    records: list[dict[str, Any]] = []
    all_codes: set[str] = set()
    effective_codes: set[str] = set()
    as_of_seen: set[dt.date] = set()
    seen_pairs: set[tuple[dt.date, str]] = set()
    invalid_rows = 0
    duplicate_snapshot_code_rows = 0
    missing_eligibility_rows = 0
    missing_visibility_rows = 0
    missing_first_bar_rows = 0
    missing_last_bar_rows = 0
    invalid_date_rows = 0
    for row in universe:
        if not isinstance(row, dict):
            invalid_rows += 1
            continue
        raw_code = row.get("code")
        code = raw_code.strip() if isinstance(raw_code, str) else raw_code
        code_ok = isinstance(code, str) and bool(code)
        if code_ok:
            all_codes.add(code)
        as_of = _date_or_none(row.get("as_of"))
        membership = row.get("in_universe")
        membership_ok = isinstance(membership, bool) or (type(membership) is int and membership in (0, 1))
        first_raw, last_raw = row.get("first_bar"), row.get("last_bar")
        eligible_raw, visible_raw = row.get("eligible_from"), row.get("visible_at")
        first_bar = _date_or_none(first_raw) if first_raw is not None else None
        last_bar = _date_or_none(last_raw) if last_raw is not None else None
        eligible_from = _date_or_none(eligible_raw) if eligible_raw is not None else None
        visible_at = _visible_timestamp(visible_raw)
        if first_raw is None:
            missing_first_bar_rows += 1
        elif first_bar is None:
            invalid_date_rows += 1
        if last_raw is None:
            missing_last_bar_rows += 1
        elif last_bar is None:
            invalid_date_rows += 1
        if eligible_raw is None:
            missing_eligibility_rows += 1
        elif eligible_from is None:
            invalid_date_rows += 1
        if visible_raw is None:
            missing_visibility_rows += 1
        elif visible_at is None:
            invalid_date_rows += 1
        row_ok = bool(code_ok and as_of is not None and membership_ok)
        if not row_ok:
            invalid_rows += 1
        if as_of is not None:
            as_of_seen.add(as_of)
        if as_of is not None and code_ok:
            if (as_of, code) in seen_pairs:
                duplicate_snapshot_code_rows += 1
            seen_pairs.add((as_of, code))
            active = bool(membership) if membership_ok else None
            if active is True:
                effective_codes.add(code)
            provenance = _row_provenance(row, as_of)
            records.append(
                {
                    "as_of": as_of,
                    "code": code,
                    "membership": active,
                    "first_bar": first_bar,
                    "last_bar": last_bar,
                    "eligible_from": eligible_from,
                    "visible_local": visible_at,
                    "provenance": provenance,
                    "static_signature": (active, first_bar, last_bar, eligible_from),
                }
            )
    as_of_dates = sorted(as_of_seen)
    snapshot_codes: dict[dt.date, set[str]] = {day: set() for day in as_of_dates}
    snapshot_effective: dict[dt.date, set[str]] = {day: set() for day in as_of_dates}
    snapshot_rows: dict[dt.date, int] = {day: 0 for day in as_of_dates}
    record_by_snapshot_code: dict[tuple[dt.date, str], dict[str, Any]] = {}
    for record in records:
        snapshot_codes[record["as_of"]].add(record["code"])
        snapshot_rows[record["as_of"]] += 1
        if record["membership"] is True:
            snapshot_effective[record["as_of"]].add(record["code"])
        record_by_snapshot_code[(record["as_of"], record["code"])] = record
    empty_snapshots = [day for day in as_of_dates if not snapshot_codes[day]]
    by_code: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        by_code.setdefault(record["code"], []).append(record)

    missing_eligibility_codes = 0
    missing_visibility_codes = 0
    missing_first_bar_codes = 0
    missing_last_bar_codes = 0
    visibility_after_as_of_codes = 0
    visibility_after_close_codes = 0
    eligibility_after_as_of_codes = 0
    eligibility_before_first_bar_codes = 0
    duplicated_static_metadata_codes = 0
    codes_with_membership_changes = 0
    codes_with_eligibility_changes = 0
    codes_present_in_all_snapshots = 0
    codes_observed_once = 0
    eligibility_equals_first_bar_rows = 0
    comparable_eligibility_rows = 0
    eligibility_inferred_codes = 0
    last_bar_after_as_of_codes = 0
    last_bar_after_as_of_rows = 0
    first_bar_by_code: dict[str, dt.date | None] = {}
    snapshot_set = set(as_of_dates)
    latest_as_of = as_of_dates[-1] if as_of_dates else None
    delisted_or_missing_codes: set[str] = set()
    exited_codes: set[str] = set()
    if latest_as_of is not None:
        latest_active = snapshot_effective[latest_as_of]
        for code, rows in by_code.items():
            if code not in latest_active:
                if any(row["membership"] is True for row in rows):
                    exited_codes.add(code)
                continue
            latest_row = record_by_snapshot_code.get((latest_as_of, code))
            if latest_row is None or latest_row["last_bar"] is None or latest_row["last_bar"] < end:
                delisted_or_missing_codes.add(code)

    for code, rows in by_code.items():
        snapshots_present = {row["as_of"] for row in rows}
        if len(rows) == 1:
            codes_observed_once += 1
        if snapshot_set and snapshots_present == snapshot_set:
            codes_present_in_all_snapshots += 1
        memberships = {row["membership"] for row in rows if row["membership"] is not None}
        if len(memberships) > 1:
            codes_with_membership_changes += 1
        elig_dates = {row["eligible_from"] for row in rows if row["eligible_from"] is not None}
        if len(elig_dates) > 1:
            codes_with_eligibility_changes += 1
        if any(row["eligible_from"] is None for row in rows):
            missing_eligibility_codes += 1
        if any(row["visible_local"] is None for row in rows):
            missing_visibility_codes += 1
        if any(row["first_bar"] is None for row in rows):
            missing_first_bar_codes += 1
            first_bar_by_code[code] = None
        else:
            first_bar_by_code[code] = min(row["first_bar"] for row in rows)
        if any(row["last_bar"] is None for row in rows):
            missing_last_bar_codes += 1
        if any(row["visible_local"] is not None and row["visible_local"].date() > row["as_of"] for row in rows):
            visibility_after_as_of_codes += 1
        if any(
            row["visible_local"] is not None
            and (
                row["visible_local"].date() > row["as_of"]
                or (row["visible_local"].date() == row["as_of"] and row["visible_local"].time() > dt.time(15, 0))
            )
            for row in rows
        ):
            visibility_after_close_codes += 1
        if any(row["eligible_from"] is not None and row["eligible_from"] > row["as_of"] for row in rows):
            eligibility_after_as_of_codes += 1
        if any(
            row["eligible_from"] is not None
            and row["first_bar"] is not None
            and row["eligible_from"] < row["first_bar"]
            for row in rows
        ):
            eligibility_before_first_bar_codes += 1
        if any(row["last_bar"] is not None and row["last_bar"] > row["as_of"] for row in rows):
            last_bar_after_as_of_codes += 1
        last_bar_after_as_of_rows += sum(
            1 for row in rows if row["last_bar"] is not None and row["last_bar"] > row["as_of"]
        )
        signatures = {row["static_signature"] for row in rows}
        required_static_present = all(
            row["eligible_from"] is not None
            and row["first_bar"] is not None
            and row["last_bar"] is not None
            and row["visible_local"] is not None
            for row in rows
        )
        if required_static_present and len(rows) > 1 and len(signatures) == 1 and len(snapshots_present) > 1:
            provenance_signatures = [row["provenance"]["signature"] for row in rows]
            independent_provenance = all(row["provenance"]["complete"] for row in rows) and len(
                set(provenance_signatures)
            ) == len(rows)
            if not independent_provenance:
                duplicated_static_metadata_codes += 1
        inferred_code = False
        for row in rows:
            if row["eligible_from"] is not None and row["first_bar"] is not None:
                comparable_eligibility_rows += 1
                if row["eligible_from"] == row["first_bar"]:
                    eligibility_equals_first_bar_rows += 1
                    if not row["provenance"]["complete"]:
                        inferred_code = True
        if inferred_code:
            eligibility_inferred_codes += 1

    all_eligibility_equals_first_bar = bool(comparable_eligibility_rows) and (
        eligibility_equals_first_bar_rows == comparable_eligibility_rows
    )

    # Source provenance: explicit source, version and coherent timestamps only.
    snapshot_provenance: dict[dt.date, set[tuple[Any, ...]]] = {day: set() for day in as_of_dates}
    provenance_complete_rows = 0
    provenance_after_close_rows = 0
    provenance_conflict_rows = 0
    provenance_date_only_rows = 0
    provenance_invalid_time_rows = 0
    for record in records:
        prov = record["provenance"]
        if prov["complete"]:
            provenance_complete_rows += 1
            snapshot_provenance[record["as_of"]].add(prov["signature"])
        if prov["after_close"]:
            provenance_after_close_rows += 1
        if prov["conflict"]:
            provenance_conflict_rows += 1
        if prov["date_only"]:
            provenance_date_only_rows += 1
        if prov["invalid"]:
            provenance_invalid_time_rows += 1
    snapshots_missing_provenance = sorted(
        day
        for day in as_of_dates
        if not snapshot_provenance[day]
        or any(not row["provenance"]["complete"] for row in records if row["as_of"] == day)
    )
    snapshot_prov_signature = {day: frozenset(signatures) for day, signatures in snapshot_provenance.items()}
    duplicated_snapshot_provenance = (
        len(as_of_dates) > 1
        and all(snapshot_prov_signature[day] for day in as_of_dates)
        and len(set(snapshot_prov_signature.values())) < len(as_of_dates)
    )
    source_provenance_ok = (
        bool(as_of_dates)
        and not snapshots_missing_provenance
        and provenance_after_close_rows == 0
        and provenance_conflict_rows == 0
        and provenance_date_only_rows == 0
        and provenance_invalid_time_rows == 0
        and not duplicated_snapshot_provenance
    )

    # Actual event decisions and independent decision-day bar coverage.
    decision_usages, event_table_status, event_invalid_rows = _decision_usages(handle)
    bars_pairs, bars_table_status, bars_table_invalid_rows = _read_bars_table(handle)
    cst = dt.timezone(dt.timedelta(hours=8))
    event_decisions_checked = 0
    benchmark_decision_usages = 0
    event_decisions_missing_snapshot = 0
    event_decisions_outside_effective_universe = 0
    event_decisions_before_eligibility = 0
    event_decisions_without_bar_coverage = 0
    event_decisions_before_visibility = 0
    event_benchmark_mismatch = 0
    unverified: set[str] = set()
    if event_table_status in ("read_error", "invalid_fields"):
        unverified.add("event_decisions")
    if bars_table_status in ("read_error", "invalid_fields"):
        unverified.add("bar_coverage")

    def _snapshot_for(day: dt.date) -> tuple[dt.date | None, dict[str, Any] | None]:
        eligible = [snap_day for snap_day in as_of_dates if snap_day <= day]
        if not eligible:
            return None, None
        return eligible[-1], None

    for usage in decision_usages:
        code = usage["code"]
        decision_day = usage["decision_date"]
        decision_visible = usage["visible"]
        if usage["explicit_benchmark"]:
            if code == BENCHMARK_CODE:
                benchmark_decision_usages += 1
                continue
            event_benchmark_mismatch += 1
            continue
        event_decisions_checked += 1
        snap, _ = _snapshot_for(decision_day)
        if snap is None:
            event_decisions_missing_snapshot += 1
            continue
        record = record_by_snapshot_code.get((snap, code))
        if record is None or record["membership"] is not True:
            event_decisions_outside_effective_universe += 1
            continue
        if record["eligible_from"] is None or record["eligible_from"] > decision_day:
            event_decisions_before_eligibility += 1
        if (
            record["first_bar"] is None
            or record["first_bar"] > decision_day
            or not _has_bar_coverage(code, decision_day, record, bars_pairs, bars_table_status)
        ):
            event_decisions_without_bar_coverage += 1
        decision_close = dt.datetime.combine(decision_day, dt.time(15), tzinfo=cst)
        if (
            record["visible_local"] is None
            or record["visible_local"] > decision_close
            or (decision_visible is not None and decision_visible > decision_close)
        ):
            event_decisions_before_visibility += 1
    event_universe_check_passed = bool(
        event_table_status in ("ok", "empty")
        and event_invalid_rows == 0
        and event_benchmark_mismatch == 0
        and not unverified.intersection({"event_decisions", "bar_coverage"})
        and event_decisions_missing_snapshot == 0
        and event_decisions_outside_effective_universe == 0
        and event_decisions_before_eligibility == 0
        and event_decisions_without_bar_coverage == 0
        and event_decisions_before_visibility == 0
    )

    # Actual non-benchmark phase5 rebalance targets at their signal date.
    portfolio_usages, portfolio_table_status, portfolio_invalid_rows, portfolio_rebalances_total = (
        _portfolio_target_usages(recompute_report)
    )
    portfolio_check_required = bool(require_portfolio_check or recompute_report is not None)
    portfolio_rebalance_rows_checked = 0
    portfolio_target_usages_checked = 0
    benchmark_rebalance_target_usages = 0
    portfolio_targets_missing_snapshot = 0
    portfolio_targets_outside_effective_universe = 0
    portfolio_targets_before_eligibility = 0
    portfolio_targets_without_bar_coverage = 0
    portfolio_targets_before_visibility = 0
    portfolio_benchmark_mismatch = 0
    if portfolio_table_status in ("read_error", "invalid_fields"):
        unverified.add("portfolio_rebalance_targets")
    if portfolio_table_status in ("not_provided", "read_error", "invalid_fields") and portfolio_check_required:
        unverified.add("portfolio_rebalance_targets")
    for usage in portfolio_usages:
        portfolio_name = usage["portfolio"]
        signal_date = usage["signal_date"]
        target_codes = usage["target_codes"]
        if portfolio_name == "benchmark_510300":
            for code in target_codes:
                if code == BENCHMARK_CODE:
                    benchmark_rebalance_target_usages += 1
                else:
                    portfolio_benchmark_mismatch += 1
            continue
        portfolio_rebalance_rows_checked += 1
        for code in target_codes:
            portfolio_target_usages_checked += 1
            snap, _ = _snapshot_for(signal_date)
            if snap is None:
                portfolio_targets_missing_snapshot += 1
                continue
            record = record_by_snapshot_code.get((snap, code))
            if record is None or record["membership"] is not True:
                portfolio_targets_outside_effective_universe += 1
                continue
            if record["eligible_from"] is None or record["eligible_from"] > signal_date:
                portfolio_targets_before_eligibility += 1
            if (
                record["first_bar"] is None
                or record["first_bar"] > signal_date
                or not _has_bar_coverage(code, signal_date, record, bars_pairs, bars_table_status)
            ):
                portfolio_targets_without_bar_coverage += 1
            signal_close = dt.datetime.combine(signal_date, dt.time(15), tzinfo=cst)
            if record["visible_local"] is None or record["visible_local"] > signal_close:
                portfolio_targets_before_visibility += 1
    portfolio_usage_check_passed = bool(
        portfolio_table_status in ("ok", "empty")
        and portfolio_invalid_rows == 0
        and portfolio_benchmark_mismatch == 0
        and not unverified.intersection({"portfolio_rebalance_targets", "bar_coverage"})
        and portfolio_targets_missing_snapshot == 0
        and portfolio_targets_outside_effective_universe == 0
        and portfolio_targets_before_eligibility == 0
        and portfolio_targets_without_bar_coverage == 0
        and portfolio_targets_before_visibility == 0
    )
    if not portfolio_check_required:
        portfolio_usage_check_passed = True

    first_bars = [value for value in first_bar_by_code.values() if value is not None]
    listed_on_or_before_start = sum(1 for value in first_bars if value <= start)
    listed_after_start = sum(1 for value in first_bars if value > start)
    single_as_of = len(as_of_dates) == 1
    as_of_equals_end = as_of_dates == [end]
    latest_snapshot_equals_window_end = bool(latest_as_of == end)
    all_dates_in_window = bool(as_of_dates) and all(day <= end for day in as_of_dates)
    delisted = len(delisted_or_missing_codes)
    has_effective_member = bool(effective_codes)
    all_active_at_end = bool(has_effective_member and latest_snapshot_equals_window_end) and delisted == 0
    static_current_pool = bool(single_as_of and as_of_equals_end and has_effective_member)
    unknown_universe_codes = sorted(all_codes - instrument_codes)
    instruments_valid = bool(instrument_codes) and not instruments_read_error and not unknown_universe_codes
    rows_and_dates_valid = (
        bool(universe)
        and not universe_read_error
        and invalid_rows == 0
        and duplicate_snapshot_code_rows == 0
        and not empty_snapshots
        and instruments_valid
        and invalid_date_rows == 0
    )
    provenance_ok = (
        rows_and_dates_valid
        and bool(all_codes)
        and missing_eligibility_codes == 0
        and missing_visibility_codes == 0
        and visibility_after_as_of_codes == 0
        and visibility_after_close_codes == 0
        and eligibility_after_as_of_codes == 0
        and eligibility_before_first_bar_codes == 0
        and last_bar_after_as_of_codes == 0
        and all_dates_in_window
    )
    coverage_ok = (
        bool(has_effective_member)
        and missing_first_bar_codes == 0
        and missing_last_bar_codes == 0
        and last_bar_after_as_of_codes == 0
        and latest_snapshot_equals_window_end
        and all_active_at_end
    )
    copied_or_inferred = bool(duplicated_static_metadata_codes > 0 or eligibility_inferred_codes > 0)
    required_eligibility_present = bool(all_codes) and missing_eligibility_codes == 0 and missing_visibility_codes == 0
    base_metadata_usable = bool(
        universe and rows_and_dates_valid and has_effective_member and required_eligibility_present
    )
    risk_detected = bool(base_metadata_usable and (static_current_pool or copied_or_inferred))
    unverified_usages = sorted(unverified)
    history_available = bool(
        len(as_of_dates) > 1
        and latest_snapshot_equals_window_end
        and has_effective_member
        and base_metadata_usable
        and provenance_ok
        and coverage_ok
        and event_universe_check_passed
        and portfolio_usage_check_passed
        and source_provenance_ok
        and not copied_or_inferred
        and not unverified_usages
    )

    if not universe:
        status = "insufficient_universe_metadata"
        passed = False
    elif not rows_and_dates_valid:
        status = "invalid_universe_metadata"
        passed = False
    elif not has_effective_member or not required_eligibility_present:
        status = "insufficient_point_in_time_eligibility_evidence"
        passed = False
    elif static_current_pool:
        status = "risk_detected_static_current_pool"
        passed = False
    elif copied_or_inferred:
        status = "risk_detected_copied_or_inferred_universe"
        passed = False
    elif single_as_of:
        status = "limited_no_point_in_time_universe"
        passed = False
    elif (
        provenance_ok
        and coverage_ok
        and event_universe_check_passed
        and portfolio_usage_check_passed
        and source_provenance_ok
        and not unverified_usages
    ):
        status = "no_static_current_pool_detected"
        passed = True
    else:
        status = "insufficient_point_in_time_eligibility_evidence"
        passed = False

    return {
        "performed": True,
        "passed": passed,
        "status": status,
        "risk_detected": risk_detected,
        "point_in_time_universe_history_available": history_available,
        "snapshot_scope": (
            "unavailable_no_snapshot" if not as_of_dates else ("single_snapshot" if single_as_of else "multi_snapshot")
        ),
        "universe_as_of_dates": [day.isoformat() for day in as_of_dates],
        "single_as_of_snapshot": single_as_of,
        "universe_as_of_equals_window_end": as_of_equals_end,
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "n_universe_rows": len(universe),
        "n_universe_codes": len(all_codes),
        "n_universe_snapshots": len(as_of_dates),
        "n_effective_universe_codes": len(effective_codes),
        "n_instruments": len(instruments),
        "universe_rows_per_snapshot": {day.isoformat(): snapshot_rows[day] for day in as_of_dates},
        "universe_codes_per_snapshot": {day.isoformat(): len(snapshot_codes[day]) for day in as_of_dates},
        "effective_codes_per_snapshot": {day.isoformat(): len(snapshot_effective[day]) for day in as_of_dates},
        "source_instrument_codes": len(instrument_codes),
        "instruments_read_error": instruments_read_error,
        "universe_read_error": universe_read_error,
        "unknown_universe_codes": unknown_universe_codes,
        "codes_present_in_all_snapshots": codes_present_in_all_snapshots,
        "codes_observed_once": codes_observed_once,
        "codes_with_membership_changes": codes_with_membership_changes,
        "codes_with_eligibility_changes": codes_with_eligibility_changes,
        "duplicate_snapshot_code_rows": duplicate_snapshot_code_rows,
        "duplicated_static_metadata_codes": duplicated_static_metadata_codes,
        "invalid_universe_rows": invalid_rows,
        "missing_eligibility_from_rows": missing_eligibility_rows,
        "missing_visible_at_rows": missing_visibility_rows,
        "invalid_date_rows": invalid_date_rows,
        "missing_eligibility_from_codes": missing_eligibility_codes,
        "missing_visible_at_codes": missing_visibility_codes,
        "visibility_after_as_of_codes": visibility_after_as_of_codes,
        "visibility_after_close_codes": visibility_after_close_codes,
        "eligibility_after_as_of_codes": eligibility_after_as_of_codes,
        "eligibility_before_first_bar_codes": eligibility_before_first_bar_codes,
        "eligibility_equals_first_bar_rows": eligibility_equals_first_bar_rows,
        "eligibility_inferred_codes": eligibility_inferred_codes,
        "all_eligibility_equals_first_bar": all_eligibility_equals_first_bar,
        "last_bar_after_as_of_rows": last_bar_after_as_of_rows,
        "last_bar_after_as_of_codes": last_bar_after_as_of_codes,
        "missing_first_bar_codes": missing_first_bar_codes,
        "missing_last_bar_codes": missing_last_bar_codes,
        "all_universe_codes_have_bars_through_window_end": all_active_at_end,
        "delisted_or_missing_at_window_end_count": delisted,
        "exited_codes_count": len(exited_codes),
        "listed_on_or_before_window_start": listed_on_or_before_start,
        "listed_after_window_start": listed_after_start,
        "snapshots_missing_provenance": [day.isoformat() for day in snapshots_missing_provenance],
        "provenance_complete_rows": provenance_complete_rows,
        "provenance_after_close_rows": provenance_after_close_rows,
        "provenance_conflict_rows": provenance_conflict_rows,
        "provenance_date_only_rows": provenance_date_only_rows,
        "provenance_invalid_time_rows": provenance_invalid_time_rows,
        "duplicated_snapshot_provenance": duplicated_snapshot_provenance,
        "source_provenance_ok": source_provenance_ok,
        "decision_table_status": event_table_status,
        "event_decisions_invalid_rows": event_invalid_rows,
        "decision_rows_checked": event_decisions_checked,
        "benchmark_decision_usages": benchmark_decision_usages,
        "event_benchmark_mismatch": event_benchmark_mismatch,
        "event_decisions_missing_snapshot": event_decisions_missing_snapshot,
        "event_decisions_outside_effective_universe": event_decisions_outside_effective_universe,
        "event_decisions_before_eligibility": event_decisions_before_eligibility,
        "event_decisions_without_bar_coverage": event_decisions_without_bar_coverage,
        "event_decisions_before_visibility": event_decisions_before_visibility,
        "event_universe_check_passed": event_universe_check_passed,
        "bars_table_status": bars_table_status,
        "bars_table_invalid_rows": bars_table_invalid_rows,
        "portfolio_table_status": portfolio_table_status,
        "portfolio_usage_check_required": portfolio_check_required,
        "portfolio_usage_check_passed": portfolio_usage_check_passed,
        "portfolio_invalid_rows": portfolio_invalid_rows,
        "portfolio_rebalances_total": portfolio_rebalances_total,
        "portfolio_rebalance_rows_checked": portfolio_rebalance_rows_checked,
        "portfolio_target_usages_checked": portfolio_target_usages_checked,
        "benchmark_rebalance_target_usages": benchmark_rebalance_target_usages,
        "portfolio_benchmark_mismatch": portfolio_benchmark_mismatch,
        "portfolio_targets_missing_snapshot": portfolio_targets_missing_snapshot,
        "portfolio_targets_outside_effective_universe": portfolio_targets_outside_effective_universe,
        "portfolio_targets_before_eligibility": portfolio_targets_before_eligibility,
        "portfolio_targets_without_bar_coverage": portfolio_targets_without_bar_coverage,
        "portfolio_targets_before_visibility": portfolio_targets_before_visibility,
        "unverified_usages": unverified_usages,
        "checks": {
            "universe_rows_present": bool(universe),
            "single_as_of_snapshot": single_as_of,
            "universe_as_of_equals_window_end": as_of_equals_end,
            "successful_point_in_time_universe_history": history_available,
            "point_in_time_universe_history_available": history_available,
            "effective_universe_members_present": has_effective_member,
            "all_universe_codes_have_bars_through_window_end": all_active_at_end,
            "no_delisted_codes_in_pool": delisted == 0,
            "rows_and_dates_valid": rows_and_dates_valid,
            "instruments_valid_nonempty": instruments_valid,
            "all_snapshots_within_research_window": all_dates_in_window,
            "latest_snapshot_at_window_end": latest_snapshot_equals_window_end,
            "eligibility_dates_present": bool(all_codes) and missing_eligibility_codes == 0,
            "visibility_times_present": bool(all_codes) and missing_visibility_codes == 0,
            "visibility_not_after_as_of": visibility_after_as_of_codes == 0,
            "visibility_by_decision_close": visibility_after_close_codes == 0,
            "eligibility_not_after_as_of": eligibility_after_as_of_codes == 0,
            "eligibility_not_before_first_bar": eligibility_before_first_bar_codes == 0,
            "eligibility_not_inferred_from_first_bar": eligibility_inferred_codes == 0,
            "no_duplicate_snapshot_code_rows": duplicate_snapshot_code_rows == 0,
            "no_duplicated_static_metadata": duplicated_static_metadata_codes == 0,
            "no_future_last_bar_relative_to_snapshot": last_bar_after_as_of_codes == 0,
            "source_provenance_complete": source_provenance_ok,
            "decision_table_valid_or_empty": event_table_status in ("ok", "empty") and event_invalid_rows == 0,
            "event_decisions_within_effective_universe": event_universe_check_passed,
            "portfolio_targets_within_effective_universe": portfolio_usage_check_passed,
            "no_unverified_usages": not unverified_usages,
            "bar_coverage_complete": coverage_ok and bars_table_status not in ("read_error", "invalid_fields"),
        },
        "limitation": (
            "A single current-pool as_of snapshot cannot rule out survivorship bias: historical "
            "constituent changes, delistings and point-in-time eligibility are absent, so the "
            "pool is a survivor-selected static universe. Promotion remains disallowed. "
            "Multi-snapshot metadata is accepted only with independent source/version and coherent "
            "published/available/collected timestamps no later than each snapshot close, explicit "
            "effective eligibility, verified event decisions and non-benchmark rebalance targets "
            "with independent bar coverage. Benchmark exemptions require both the benchmark code "
            "and explicit benchmark purpose. Upstream source documents are not independently authenticated."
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
    survivorship = _survivorship_audit(handle, recompute_report=recompute_report, require_portfolio_check=True)
    analysis["results"]["dataset_audits"] = {"survivorship_bias": survivorship}
    snapshot_scope = survivorship["snapshot_scope"]
    analysis["parameters"]["survivorship_audit"] = {
        "single_snapshot": "single_as_of_pool_check_and_disclosure",
        "multi_snapshot": "multi_snapshot_point_in_time_audit",
        "unavailable_no_snapshot": "unavailable_no_snapshot_audit",
    }[snapshot_scope]
    analysis["summary"]["survivorship_bias_check"] = {
        "performed": True,
        "passed": survivorship["passed"],
        "status": survivorship["status"],
        "risk_detected": survivorship["risk_detected"],
        "point_in_time_universe_history_available": survivorship["point_in_time_universe_history_available"],
        "snapshot_count": survivorship["n_universe_snapshots"],
        "snapshot_scope": snapshot_scope,
        "source_provenance_ok": survivorship["source_provenance_ok"],
        "event_universe_check_passed": survivorship["event_universe_check_passed"],
        "portfolio_usage_check_passed": survivorship["portfolio_usage_check_passed"],
        "unverified_usages": survivorship["unverified_usages"],
    }
    analysis["summary"]["rolling_oos_label_leakage_checks_ok"] = all(
        entry.get("rolling_oos", {}).get("label_leakage_check_ok") is True
        for entry in analysis["results"]["phase4_candidates"]["candidates"].values()
    )
    warnings = [
        item
        for item in analysis["summary"]["warnings"]
        if item != "survivorship_audit_uses_single_current_pool_as_of_snapshot"
    ]
    if survivorship["single_as_of_snapshot"]:
        warnings.append("survivorship_audit_uses_single_current_pool_as_of_snapshot")
    warning = None
    if not survivorship["passed"]:
        warning = {
            "risk_detected_static_current_pool": "survivorship_bias_risk_detected_static_current_pool",
            "risk_detected_copied_or_inferred_universe": "survivorship_bias_risk_detected_copied_or_inferred_universe",
            "limited_no_point_in_time_universe": "survivorship_bias_point_in_time_universe_unavailable",
            "insufficient_universe_metadata": "survivorship_bias_evidence_insufficient",
            "insufficient_point_in_time_eligibility_evidence": "survivorship_bias_evidence_insufficient",
            "invalid_universe_metadata": "survivorship_bias_metadata_invalid",
        }.get(survivorship["status"], "survivorship_bias_evidence_insufficient")
        warnings.append(warning)
    analysis["summary"]["warnings"] = list(dict.fromkeys(warnings))
    analysis["summary"]["survivorship_bias_check"]["warning"] = warning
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
