"""Read approved research source files into canonical freeze rows.

Only the approved research environment is expected to hold the large raw
snapshot and event tables.  This module never writes to those source files.
"""

from __future__ import annotations

import csv
import dataclasses
import datetime as dt
import hashlib
import json
import math
import re
import sqlite3
from pathlib import Path
from typing import Any

from .errors import FreezeSourceError, Issue
from .schema import PRICE_BASIS, TABLE_ORDER, UNIVERSE_PROVENANCE_FIELDS, UNIVERSE_TIME_FIELDS, date_visible_at

SOURCE_COLUMNS: dict[str, tuple[str, ...]] = {
    "instrument": ("code", "name", "exchange", "asset_class", "first_bar", "last_bar", "bars", "status"),
    "calendar": ("date", "is_open", "source"),
    "bar": ("code", "date", "open", "high", "low", "close", "volume", "amount", "source"),
    "corporate_action": (
        "code",
        "ex_date",
        "type",
        "price_ratio",
        "dividend",
        "cumulative_delta",
        "source",
        "confidence",
    ),
    "adjust_factor": (
        "code",
        "date",
        "split_factor",
        "adj_close",
        "adj_open",
        "adj_high",
        "adj_low",
        "total_return_factor",
        "method",
    ),
    "universe": ("as_of", "code", "in_universe", "first_bar", "last_bar", "eligible_from"),
    "quality": (
        "code",
        "bars",
        "expected_sessions",
        "missing_sessions",
        "missing_pct",
        "dividends",
        "splits",
        "unmatched_raw_jumps",
        "max_adj_jump",
        "status",
        "gate_blockers",
    ),
    "meta": ("key", "value"),
}

WEEKLY_REQUIRED_COLUMNS = ("code", "data_date", "first_decision_date", "allowed_any", "allowed_first", "allowed_dates")
DAILY_REQUIRED_COLUMNS = ("code", "data_date", "first_decision_date", "allowed_any", "allowed_first")

KNOWN_EVENT_COLUMNS = {
    "code",
    "name",
    "sector",
    "data_date",
    "first_decision_date",
    "last_decision_date",
    "days_triggered",
    "allowed_any",
    "allowed_first",
    "allowed_dates",
    "first_level",
    "levels",
    "gates",
    "gate",
    "dif",
    "dea",
    "weekly_close",
    "close",
    "oil_ambiguous",
    "signal_type",
    "period",
}


@dataclasses.dataclass
class SourceBundle:
    rows: dict[str, list[dict[str, Any]]]
    source: dict[str, Any]
    issues: list[Issue]
    open_dates: set[dt.date]
    research_start: dt.date
    research_end: dt.date


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _issue(
    issues: list[Issue],
    code: str,
    table: str,
    message: str,
    details: dict[str, Any] | None = None,
    severity: str = "error",
) -> None:
    issues.append(Issue(code, severity, table, message, details or {}))


def _context(table: str, index: int, row: Any, fields: tuple[str, ...] = ("code", "date")) -> dict[str, Any]:
    result: dict[str, Any] = {"table": table, "row_index": index}
    for field in fields:
        try:
            result[field] = row[field] if field in row.keys() else None
        except Exception:
            result[field] = None
    return result


def _parse_date(
    value: Any,
    *,
    table: str,
    field: str,
    issues: list[Issue],
    context: dict[str, Any],
    required: bool = True,
) -> dt.date | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            _issue(
                issues,
                "missing_required_field",
                table,
                f"{table}.{field} is required",
                {**context, "field": field},
            )
        return None
    text = str(value).strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        _issue(
            issues,
            "invalid_date",
            table,
            f"{table}.{field} is not an ISO date (YYYY-MM-DD): {value!r}",
            {**context, "field": field, "value": str(value)},
        )
        if required:
            _issue(
                issues,
                "missing_required_field",
                table,
                f"{table}.{field} could not be parsed",
                {**context, "field": field, "value": str(value)},
            )
        return None
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        _issue(
            issues,
            "invalid_date",
            table,
            f"{table}.{field} is not a valid calendar date: {value!r}",
            {**context, "field": field, "value": str(value)},
        )
        if required:
            _issue(
                issues,
                "missing_required_field",
                table,
                f"{table}.{field} could not be parsed",
                {**context, "field": field, "value": str(value)},
            )
        return None


def _parse_float(
    value: Any,
    *,
    table: str,
    field: str,
    issues: list[Issue],
    context: dict[str, Any],
    required: bool = False,
) -> float | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            _issue(
                issues,
                "missing_required_field",
                table,
                f"{table}.{field} is required",
                {**context, "field": field},
            )
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        _issue(
            issues,
            "invalid_number",
            table,
            f"{table}.{field} is not numeric: {value!r}",
            {**context, "field": field, "value": str(value)},
        )
        return None
    if not math.isfinite(number):
        _issue(
            issues,
            "non_finite_number",
            table,
            f"{table}.{field} must be finite: {value!r}",
            {**context, "field": field, "value": str(value)},
        )
    return number


def _parse_int(
    value: Any,
    *,
    table: str,
    field: str,
    issues: list[Issue],
    context: dict[str, Any],
) -> int | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        _issue(
            issues,
            "invalid_number",
            table,
            f"{table}.{field} must be an integer: {value!r}",
            {**context, "field": field, "value": str(value)},
        )
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer():
            return int(value)
        _issue(
            issues,
            "invalid_number",
            table,
            f"{table}.{field} must be a finite integer: {value!r}",
            {**context, "field": field, "value": str(value)},
        )
        return None
    text = str(value).strip()
    if re.fullmatch(r"[+-]?\d+", text):
        return int(text)
    _issue(
        issues,
        "invalid_number",
        table,
        f"{table}.{field} is not an integer: {value!r}",
        {**context, "field": field, "value": str(value)},
    )
    return None


def _parse_csv_bool(
    value: Any,
    *,
    table: str,
    field: str,
    issues: list[Issue],
    context: dict[str, Any],
    required: bool = True,
) -> bool | None:
    if value is None or not str(value).strip():
        if required:
            _issue(
                issues,
                "missing_required_field",
                table,
                f"{table}.{field} is required",
                {**context, "field": field},
            )
        return None
    text = str(value).strip().lower()
    if text == "true":
        return True
    if text == "false":
        return False
    _issue(
        issues,
        "invalid_boolean",
        table,
        f"{table}.{field} must be True/False: {value!r}",
        {**context, "field": field, "value": str(value)},
    )
    return None


def _parse_sqlite_bool(
    value: Any,
    *,
    table: str,
    field: str,
    issues: list[Issue],
    context: dict[str, Any],
    required: bool = True,
) -> bool | None:
    if value is None:
        if required:
            _issue(
                issues,
                "missing_required_field",
                table,
                f"{table}.{field} is required",
                {**context, "field": field},
            )
        return None
    text = str(value).strip().lower()
    if text in {"1", "true", "yes"}:
        return True
    if text in {"0", "false", "no"}:
        return False
    _issue(
        issues,
        "invalid_boolean",
        table,
        f"{table}.{field} must be 0/1: {value!r}",
        {**context, "field": field, "value": str(value)},
    )
    return None


def _open_sqlite(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _sqlite_tables(connection: sqlite3.Connection) -> dict[str, set[str]]:
    tables: dict[str, set[str]] = {}
    for row in connection.execute("select name from sqlite_master where type='table'"):
        name = str(row[0])
        columns = {str(item[1]) for item in connection.execute(f"pragma table_info('{name}')")}
        tables[name] = columns
    return tables


def _read_calendar_file(path: Path, issues: list[Issue]) -> set[dt.date]:
    dates: set[dt.date] = set()
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            for index, row in enumerate(reader):
                if not row:
                    continue
                raw = row[0].strip()
                if not raw:
                    continue
                if index == 0 and raw.lower() in {"date", "trade_date", "day"}:
                    continue
                try:
                    dates.add(dt.date.fromisoformat(raw[:10]))
                except ValueError:
                    _issue(
                        issues,
                        "invalid_date",
                        "calendar_file",
                        f"calendar file row {index + 1} is not an ISO date: {raw!r}",
                        {"row_index": index, "value": raw},
                    )
    except OSError as exc:
        raise FreezeSourceError(f"cannot read calendar file {path}: {exc}") from exc
    return dates


def _universe_provenance(row: sqlite3.Row, as_of: dt.date) -> dict[str, Any]:
    """Keep source text for audit, including malformed, conflicting and late clocks."""
    columns = set(row.keys())

    def optional(name: str) -> str | None:
        return str(row[name]) if name in columns and row[name] is not None else None

    def instant(text: str | None) -> dt.datetime | None:
        if not text:
            return None
        try:
            value = dt.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
            return value.astimezone(dt.UTC) if value.utcoffset() is not None else None
        except (ValueError, OverflowError):
            return None

    evidence = {name: optional(name) for name in UNIVERSE_PROVENANCE_FIELDS}
    original = optional("visible_at")
    visible = instant(original)
    effective = max(date_visible_at(as_of), visible) if visible else None
    for name in UNIVERSE_TIME_FIELDS:
        raw = evidence[name]
        if raw is not None and raw.strip():
            clock = instant(raw)
            if clock is None or effective is None:
                effective = None
                break
            effective = max(effective, clock)
    return {**evidence, "source_visible_at": original, "visible_at": visible, "effective_visible_at": effective}


def read_source(
    *,
    snapshot: Path,
    weekly_events: Path | None,
    daily_events: Path | None,
    calendar_file: Path | None,
    research_start: dt.date,
    research_end: dt.date,
) -> SourceBundle:
    snapshot = Path(snapshot)
    if not snapshot.is_file():
        raise FreezeSourceError(f"snapshot file does not exist: {snapshot}")
    issues: list[Issue] = []
    rows: dict[str, list[dict[str, Any]]] = {table: [] for table in TABLE_ORDER}
    excluded = {"bars": 0, "adjust_factors": 0, "calendar": 0}

    connection = _open_sqlite(snapshot)
    try:
        tables = _sqlite_tables(connection)
        for required in ("bar", "adjust_factor", "calendar", "instrument"):
            if required not in tables:
                raise FreezeSourceError(f"snapshot is missing required table: {required}")
        for table_name, expected_columns in SOURCE_COLUMNS.items():
            if table_name not in tables:
                continue
            missing = [column for column in expected_columns if column not in tables[table_name]]
            if missing:
                raise FreezeSourceError(f"snapshot table {table_name} is missing columns: {', '.join(missing)}")

        def query(table: str) -> list[sqlite3.Row]:
            if table not in tables:
                return []
            return list(connection.execute(f"select * from {table}"))

        raw_bars = query("bar")
        for index, row in enumerate(raw_bars):
            context = _context("bars_raw", index, row)
            code = row["code"]
            if code is None or not str(code).strip():
                _issue(issues, "missing_required_field", "bars_raw", "bar.code is required", context)
                continue
            day = _parse_date(row["date"], table="bars_raw", field="date", issues=issues, context=context)
            if day is None:
                continue
            if day > research_end:
                excluded["bars"] += 1
                continue
            values = {
                "code": str(code).strip(),
                "date": day,
                "open": _parse_float(row["open"], table="bars_raw", field="open", issues=issues, context=context),
                "high": _parse_float(row["high"], table="bars_raw", field="high", issues=issues, context=context),
                "low": _parse_float(row["low"], table="bars_raw", field="low", issues=issues, context=context),
                "close": _parse_float(row["close"], table="bars_raw", field="close", issues=issues, context=context),
                "volume": _parse_float(row["volume"], table="bars_raw", field="volume", issues=issues, context=context),
                "amount": _parse_float(row["amount"], table="bars_raw", field="amount", issues=issues, context=context),
                "source": row["source"],
                "visible_at": date_visible_at(day),
            }
            rows["bars_raw"].append(values)

        raw_adjust = query("adjust_factor")
        for index, row in enumerate(raw_adjust):
            context = _context("adjust_factors", index, row)
            code = row["code"]
            if code is None or not str(code).strip():
                _issue(issues, "missing_required_field", "adjust_factors", "adjust_factor.code is required", context)
                continue
            day = _parse_date(row["date"], table="adjust_factors", field="date", issues=issues, context=context)
            if day is None:
                continue
            if day > research_end:
                excluded["adjust_factors"] += 1
                continue
            values = {
                "code": str(code).strip(),
                "date": day,
                "split_factor": _parse_float(
                    row["split_factor"], table="adjust_factors", field="split_factor", issues=issues, context=context
                ),
                "adj_open": _parse_float(
                    row["adj_open"], table="adjust_factors", field="adj_open", issues=issues, context=context
                ),
                "adj_high": _parse_float(
                    row["adj_high"], table="adjust_factors", field="adj_high", issues=issues, context=context
                ),
                "adj_low": _parse_float(
                    row["adj_low"], table="adjust_factors", field="adj_low", issues=issues, context=context
                ),
                "adj_close": _parse_float(
                    row["adj_close"], table="adjust_factors", field="adj_close", issues=issues, context=context
                ),
                "total_return_factor": _parse_float(
                    row["total_return_factor"],
                    table="adjust_factors",
                    field="total_return_factor",
                    issues=issues,
                    context=context,
                ),
                "method": row["method"],
                "visible_at": date_visible_at(day),
            }
            rows["adjust_factors"].append(values)

        raw_calendar = query("calendar")
        open_dates_all: set[dt.date] = set()
        for index, row in enumerate(raw_calendar):
            context = _context("calendar", index, row, ("date",))
            day = _parse_date(row["date"], table="calendar", field="date", issues=issues, context=context)
            if day is None:
                continue
            if day > research_end:
                excluded["calendar"] += 1
                continue
            is_open = _parse_sqlite_bool(
                row["is_open"], table="calendar", field="is_open", issues=issues, context=context
            )
            if is_open:
                open_dates_all.add(day)
            rows["calendar"].append(
                {
                    "date": day,
                    "is_open": bool(is_open) if is_open is not None else False,
                    "source": row["source"],
                    "visible_at": date_visible_at(day),
                }
            )

        for index, row in enumerate(query("instrument")):
            context = _context("instruments", index, row, ("code",))
            code = row["code"]
            if code is None or not str(code).strip():
                _issue(issues, "missing_required_field", "instruments", "instrument.code is required", context)
                continue
            first_bar = _parse_date(
                row["first_bar"], table="instruments", field="first_bar", issues=issues, context=context, required=False
            )
            last_bar = _parse_date(
                row["last_bar"], table="instruments", field="last_bar", issues=issues, context=context, required=False
            )
            rows["instruments"].append(
                {
                    "code": str(code).strip(),
                    "name": row["name"],
                    "exchange": row["exchange"],
                    "asset_class": row["asset_class"],
                    "first_bar": first_bar,
                    "last_bar": last_bar,
                    "bars": _parse_int(row["bars"], table="instruments", field="bars", issues=issues, context=context),
                    "status": row["status"],
                    "visible_at": date_visible_at(last_bar) if last_bar else None,
                }
            )

        for index, row in enumerate(query("corporate_action")):
            context = _context("corporate_actions", index, row, ("code", "ex_date"))
            code = row["code"]
            if code is None or not str(code).strip():
                _issue(
                    issues, "missing_required_field", "corporate_actions", "corporate_action.code is required", context
                )
                continue
            ex_date = _parse_date(
                row["ex_date"], table="corporate_actions", field="ex_date", issues=issues, context=context
            )
            if ex_date is None:
                continue
            if ex_date > research_end:
                continue
            rows["corporate_actions"].append(
                {
                    "code": str(code).strip(),
                    "ex_date": ex_date,
                    "type": row["type"],
                    "price_ratio": _parse_float(
                        row["price_ratio"],
                        table="corporate_actions",
                        field="price_ratio",
                        issues=issues,
                        context=context,
                    ),
                    "dividend": _parse_float(
                        row["dividend"], table="corporate_actions", field="dividend", issues=issues, context=context
                    ),
                    "cumulative_delta": _parse_float(
                        row["cumulative_delta"],
                        table="corporate_actions",
                        field="cumulative_delta",
                        issues=issues,
                        context=context,
                    ),
                    "source": row["source"],
                    "confidence": row["confidence"],
                    "visible_at": date_visible_at(ex_date),
                }
            )

        for index, row in enumerate(query("universe")):
            context = _context("universe", index, row, ("code",))
            code = row["code"]
            if code is None or not str(code).strip():
                _issue(issues, "missing_required_field", "universe", "universe.code is required", context)
                continue
            as_of = _parse_date(row["as_of"], table="universe", field="as_of", issues=issues, context=context)
            if as_of is None:
                continue
            first_bar = _parse_date(
                row["first_bar"], table="universe", field="first_bar", issues=issues, context=context, required=False
            )
            last_bar = _parse_date(
                row["last_bar"], table="universe", field="last_bar", issues=issues, context=context, required=False
            )
            eligible_from = _parse_date(
                row["eligible_from"],
                table="universe",
                field="eligible_from",
                issues=issues,
                context=context,
                required=False,
            )
            rows["universe"].append(
                {
                    "as_of": as_of,
                    "code": str(code).strip(),
                    "in_universe": bool(
                        _parse_sqlite_bool(
                            row["in_universe"], table="universe", field="in_universe", issues=issues, context=context
                        )
                    ),
                    "first_bar": first_bar,
                    "last_bar": last_bar,
                    "eligible_from": eligible_from,
                    **_universe_provenance(row, as_of),
                }
            )

        for index, row in enumerate(query("quality")):
            context = _context("quality", index, row, ("code",))
            code = row["code"]
            if code is None or not str(code).strip():
                _issue(issues, "missing_required_field", "quality", "quality.code is required", context)
                continue
            rows["quality"].append(
                {
                    "code": str(code).strip(),
                    "bars": _parse_int(row["bars"], table="quality", field="bars", issues=issues, context=context),
                    "expected_sessions": _parse_int(
                        row["expected_sessions"],
                        table="quality",
                        field="expected_sessions",
                        issues=issues,
                        context=context,
                    ),
                    "missing_sessions": _parse_int(
                        row["missing_sessions"],
                        table="quality",
                        field="missing_sessions",
                        issues=issues,
                        context=context,
                    ),
                    "missing_pct": _parse_float(
                        row["missing_pct"], table="quality", field="missing_pct", issues=issues, context=context
                    ),
                    "dividends": _parse_int(
                        row["dividends"], table="quality", field="dividends", issues=issues, context=context
                    ),
                    "splits": _parse_int(
                        row["splits"], table="quality", field="splits", issues=issues, context=context
                    ),
                    "unmatched_raw_jumps": _parse_int(
                        row["unmatched_raw_jumps"],
                        table="quality",
                        field="unmatched_raw_jumps",
                        issues=issues,
                        context=context,
                    ),
                    "max_adj_jump": _parse_float(
                        row["max_adj_jump"], table="quality", field="max_adj_jump", issues=issues, context=context
                    ),
                    "status": row["status"],
                    "gate_blockers": row["gate_blockers"],
                    "visible_at": date_visible_at(research_end),
                }
            )

        meta_rows = query("meta")
        snapshot_meta = {str(row["key"]): row["value"] for row in meta_rows}
    finally:
        connection.close()

    # Build the canonical joined adjusted-price table using the frozen price-basis rule.
    adjust_map: dict[tuple[str, dt.date], dict[str, Any]] = {}
    for factor in rows["adjust_factors"]:
        adjust_map[(factor["code"], factor["date"])] = factor
    for bar in rows["bars_raw"]:
        key = (bar["code"], bar["date"])
        adjustment = adjust_map.get(key)
        has_adjust = adjustment is not None
        adj_values = {
            "adj_open": adjustment["adj_open"] if adjustment else None,
            "adj_high": adjustment["adj_high"] if adjustment else None,
            "adj_low": adjustment["adj_low"] if adjustment else None,
            "adj_close": adjustment["adj_close"] if adjustment else None,
        }
        if has_adjust:
            effective = {
                "open": adj_values["adj_open"],
                "high": adj_values["adj_high"],
                "low": adj_values["adj_low"],
                "close": adj_values["adj_close"],
            }
        else:
            effective = {
                "open": bar["open"],
                "high": bar["high"],
                "low": bar["low"],
                "close": bar["close"],
            }
        rows["bars_adjusted"].append(
            {
                "code": bar["code"],
                "date": bar["date"],
                "raw_open": bar["open"],
                "raw_high": bar["high"],
                "raw_low": bar["low"],
                "raw_close": bar["close"],
                "raw_volume": bar["volume"],
                "raw_amount": bar["amount"],
                **adj_values,
                "has_adjust_record": has_adjust,
                **effective,
                "price_basis": PRICE_BASIS["name"],
                "visible_at": bar["visible_at"],
            }
        )

    open_dates_in_window = {day for day in open_dates_all if research_start <= day <= research_end}

    source_manifest: dict[str, Any] = {
        "snapshot": {
            "path": str(snapshot),
            "sha256": sha256_file(snapshot),
            "bytes": snapshot.stat().st_size,
            "meta": snapshot_meta,
        },
        "event_sources": {},
        "calendar_file": None,
    }

    if calendar_file is not None:
        calendar_path = Path(calendar_file)
        if not calendar_path.is_file():
            raise FreezeSourceError(f"calendar file does not exist: {calendar_path}")
        file_dates = _read_calendar_file(calendar_path, issues)
        if file_dates != open_dates_in_window:
            missing_dates = sorted(open_dates_in_window - file_dates)
            extra_dates = sorted(file_dates - open_dates_in_window)
            _issue(
                issues,
                "calendar_file_mismatch",
                "calendar",
                "calendar file open dates disagree with the snapshot calendar",
                {
                    "missing_from_file": len(missing_dates),
                    "extra_in_file": len(extra_dates),
                    "missing_samples": [day.isoformat() for day in missing_dates[:5]],
                    "extra_samples": [day.isoformat() for day in extra_dates[:5]],
                },
            )
        source_manifest["calendar_file"] = {
            "path": str(calendar_path),
            "sha256": sha256_file(calendar_path),
            "bytes": calendar_path.stat().st_size,
            "rows": len(file_dates),
        }

    event_sources: list[tuple[str, Path]] = []
    if weekly_events is not None:
        event_sources.append(("weekly_macd", Path(weekly_events)))
    if daily_events is not None:
        event_sources.append(("daily_macd", Path(daily_events)))
    if not event_sources:
        raise FreezeSourceError("at least one event source (weekly_events or daily_events) is required")

    open_dates_all_with_calendar = open_dates_in_window
    for event_set, path in event_sources:
        if not path.is_file():
            raise FreezeSourceError(f"event file does not exist: {path}")
        required_columns = WEEKLY_REQUIRED_COLUMNS if event_set == "weekly_macd" else DAILY_REQUIRED_COLUMNS
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            fieldnames = reader.fieldnames or []
            missing_columns = [column for column in required_columns if column not in fieldnames]
            if missing_columns:
                message = f"event file {path.name} is missing required columns: {', '.join(missing_columns)}"
                raise FreezeSourceError(
                    message,
                    issues=[Issue("missing_event_column", "error", "events", message, {"event_set": event_set})],
                )
            source_rows = list(reader)
        event_count_before = len(rows["events"])
        for index, raw_row in enumerate(source_rows):
            context = {"table": "events", "event_set": event_set, "row_index": index}
            code_value = raw_row.get("code")
            if code_value is None or not str(code_value).strip():
                _issue(issues, "missing_required_field", "events", "event.code is required", context)
                continue
            code = str(code_value).strip()
            context["code"] = code
            data_date = _parse_date(
                raw_row.get("data_date"),
                table="events",
                field="data_date",
                issues=issues,
                context=context,
            )
            first_decision_date = _parse_date(
                raw_row.get("first_decision_date"),
                table="events",
                field="first_decision_date",
                issues=issues,
                context=context,
            )
            allowed_any = _parse_csv_bool(
                raw_row.get("allowed_any"),
                table="events",
                field="allowed_any",
                issues=issues,
                context=context,
            )
            allowed_first = _parse_csv_bool(
                raw_row.get("allowed_first"),
                table="events",
                field="allowed_first",
                issues=issues,
                context=context,
            )
            if data_date is None or first_decision_date is None or allowed_any is None or allowed_first is None:
                continue
            last_decision_date = _parse_date(
                raw_row.get("last_decision_date"),
                table="events",
                field="last_decision_date",
                issues=issues,
                context=context,
                required=False,
            )
            allowed_dates: list[dt.date] = []
            if event_set == "weekly_macd":
                raw_allowed = str(raw_row.get("allowed_dates") or "")
                for piece in raw_allowed.split("|"):
                    piece = piece.strip()
                    if not piece:
                        continue
                    parsed = _parse_date(
                        piece,
                        table="events",
                        field="allowed_dates",
                        issues=issues,
                        context=context,
                    )
                    if parsed is not None:
                        allowed_dates.append(parsed)
                allowed_dates.sort()
            elif event_set == "daily_macd":
                allowed_dates = []

            if len(allowed_dates) != len(set(allowed_dates)):
                _issue(
                    issues,
                    "duplicate_allowed_date",
                    "events",
                    "allowed_dates contains duplicate dates",
                    {**context, "allowed_dates": [day.isoformat() for day in allowed_dates]},
                )
            if data_date > first_decision_date or (event_set == "daily_macd" and data_date != first_decision_date):
                _issue(
                    issues,
                    "event_date_order",
                    "events",
                    "event data_date must not follow first_decision_date",
                    {
                        **context,
                        "data_date": data_date.isoformat(),
                        "first_decision_date": first_decision_date.isoformat(),
                    },
                )
            if last_decision_date is not None and last_decision_date < first_decision_date:
                _issue(
                    issues,
                    "event_date_order",
                    "events",
                    "event last_decision_date precedes first_decision_date",
                    {**context, "last_decision_date": last_decision_date.isoformat()},
                )
            if first_decision_date > research_end:
                _issue(
                    issues,
                    "event_after_research_window",
                    "events",
                    "event first decision date is after the research window end",
                    {**context, "first_decision_date": first_decision_date.isoformat()},
                )
            if last_decision_date is not None and last_decision_date > research_end:
                _issue(
                    issues,
                    "event_after_research_window",
                    "events",
                    "event last decision date is after the research window end",
                    {**context, "last_decision_date": last_decision_date.isoformat()},
                )
            for allowed_day in allowed_dates:
                if allowed_day < first_decision_date:
                    _issue(
                        issues,
                        "allowed_date_before_first_decision",
                        "events",
                        "allowed date precedes first_decision_date",
                        {**context, "allowed_date": allowed_day.isoformat()},
                    )
                if last_decision_date is not None and allowed_day > last_decision_date:
                    _issue(
                        issues,
                        "allowed_date_after_last_decision",
                        "events",
                        "allowed date follows last_decision_date",
                        {**context, "allowed_date": allowed_day.isoformat()},
                    )
            if event_set == "weekly_macd":
                if bool(allowed_any) != bool(allowed_dates) or bool(allowed_first) != (
                    first_decision_date in allowed_dates
                ):
                    _issue(
                        issues,
                        "event_allowed_inconsistent",
                        "events",
                        "allowed_any/allowed_first disagree with allowed_dates",
                        {
                            **context,
                            "allowed_any": allowed_any,
                            "allowed_first": allowed_first,
                            "allowed_dates": [day.isoformat() for day in allowed_dates],
                        },
                    )
            elif bool(allowed_any) != bool(allowed_first):
                _issue(
                    issues,
                    "event_allowed_inconsistent",
                    "events",
                    "daily allowed_any/allowed_first must agree",
                    {**context, "allowed_any": allowed_any, "allowed_first": allowed_first},
                )

            source_row_text = json.dumps(
                {key: ("" if value is None else value) for key, value in sorted(raw_row.items())},
                ensure_ascii=False,
                sort_keys=True,
            )
            source_row_sha = hashlib.sha256(source_row_text.encode("utf-8")).hexdigest()
            extra = {key: value for key, value in raw_row.items() if key is not None and key not in KNOWN_EVENT_COLUMNS}
            completion_dates = [
                first_decision_date,
                *([last_decision_date] if last_decision_date else []),
                *allowed_dates,
            ]
            completion = max(completion_dates)
            event_id = f"{event_set}:{code}:{data_date.isoformat()}"
            event_row = {
                "event_set": event_set,
                "event_id": event_id,
                "code": code,
                "name": raw_row.get("name") or None,
                "sector": raw_row.get("sector") or None,
                "data_date": data_date,
                "first_decision_date": first_decision_date,
                "last_decision_date": last_decision_date,
                "days_triggered": _parse_int(
                    raw_row.get("days_triggered"),
                    table="events",
                    field="days_triggered",
                    issues=issues,
                    context=context,
                ),
                "allowed_any": bool(allowed_any),
                "allowed_first": bool(allowed_first),
                "allowed_dates": allowed_dates,
                "first_level": (raw_row.get("first_level") or "").strip() or None,
                "levels": (raw_row.get("levels") or "").strip() or None,
                "gates": (raw_row.get("gates") or "").strip() or None,
                "gate": (raw_row.get("gate") or "").strip() or None,
                "dif": _parse_float(raw_row.get("dif"), table="events", field="dif", issues=issues, context=context),
                "dea": _parse_float(raw_row.get("dea"), table="events", field="dea", issues=issues, context=context),
                "weekly_close": _parse_float(
                    raw_row.get("weekly_close"),
                    table="events",
                    field="weekly_close",
                    issues=issues,
                    context=context,
                ),
                "close": _parse_float(
                    raw_row.get("close"), table="events", field="close", issues=issues, context=context
                ),
                "oil_ambiguous": _parse_csv_bool(
                    raw_row.get("oil_ambiguous"),
                    table="events",
                    field="oil_ambiguous",
                    issues=issues,
                    context=context,
                    required=False,
                ),
                "signal_type": (raw_row.get("signal_type") or "").strip() or None,
                "period": (raw_row.get("period") or "").strip() or None,
                "extra_json": json.dumps(extra, ensure_ascii=False, sort_keys=True) if extra else None,
                "source_file": event_set,
                "source_row_sha256": source_row_sha,
                "visible_at": date_visible_at(completion),
                "first_visible_at": date_visible_at(first_decision_date),
            }
            rows["events"].append(event_row)

            decision_dates = sorted({first_decision_date, *allowed_dates})
            allowed_set = set(allowed_dates)
            for sequence, decision_date in enumerate(decision_dates, start=1):
                is_first = decision_date == first_decision_date
                is_allowed = decision_date in allowed_set or (
                    event_set == "daily_macd" and is_first and bool(allowed_any)
                )
                if decision_date not in open_dates_all_with_calendar:
                    _issue(
                        issues,
                        "decision_date_not_open",
                        "decisions",
                        "decision date is not an open calendar day in the research window",
                        {**context, "decision_date": decision_date.isoformat()},
                    )
                rows["decisions"].append(
                    {
                        "event_set": event_set,
                        "event_id": event_id,
                        "code": code,
                        "name": raw_row.get("name") or None,
                        "sector": raw_row.get("sector") or None,
                        "data_date": data_date,
                        "decision_date": decision_date,
                        "decision_seq": sequence,
                        "is_first_decision": is_first,
                        "is_allowed": bool(is_allowed),
                        "first_level": event_row["first_level"] if is_first else None,
                        "visible_at": date_visible_at(decision_date),
                    }
                )
        source_manifest["event_sources"][event_set] = {
            "path": str(path),
            "sha256": sha256_file(path),
            "bytes": path.stat().st_size,
            "rows": len(rows["events"]) - event_count_before,
        }

    if any(excluded.values()):
        _issue(
            issues,
            "future_rows_excluded",
            "snapshot",
            "rows after the research window end were excluded from the frozen dataset",
            excluded,
            severity="warning",
        )

    return SourceBundle(
        rows=rows,
        source=source_manifest,
        issues=issues,
        open_dates=open_dates_in_window,
        research_start=research_start,
        research_end=research_end,
    )
