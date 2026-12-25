"""Canonical table schemas, price-basis and visibility policies.

The freeze layer owns the frozen input protocol.  Field definitions, price
conventions and visibility timestamps are shared inputs; the independent
research engines must implement their own candidate screening, fills, cash
ledger and return calculations.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from typing import Any

import pyarrow as pa

FORMAT_VERSION = "qp-research-freeze"
LEGACY_SCHEMA_VERSION = "1.0"
SCHEMA_VERSION = "1.1"

TIMEZONE_NAME = "Asia/Shanghai"
MARKET_CLOSE_HOUR = 15
UTC = dt.UTC
CST = dt.timezone(dt.timedelta(hours=8))

PRICE_BASIS = {
    "name": "adjusted_total_return_with_raw_fallback",
    "description": (
        "The snapshot's adjust_factor values are total-return-adjusted prices. "
        "When an adjust_factor row exists for (code, date), bars_adjusted.open/high/low/close "
        "use adj_open/adj_high/adj_low/adj_close exactly, including NULLs; a missing adjusted "
        "field never falls back to the raw field. When no adjust_factor row exists for "
        "(code, date), the effective price fields fall back to the raw bar OHLC."
    ),
    "rule": (
        "if adjust_factor row exists for (code, date): use adj_* values including NULL; "
        "else use bar.open/high/low/close"
    ),
    "effective_columns": ["open", "high", "low", "close"],
}

VISIBILITY_POLICY = {
    "timezone": TIMEZONE_NAME,
    "market_close": "15:00",
    "universe": (
        "Point-in-time reads require an explicit timezone-aware visible_at. "
        "The cutoff also covers the snapshot close and all publication, availability and collection times."
    ),
    "rule": (
        "Daily observations become visible at 15:00 Asia/Shanghai on their trade/effective date, "
        "stored as UTC timestamps. A weekly/daily event's first decision is visible at 15:00 "
        "Asia/Shanghai on first_decision_date (first_visible_at); the full aggregated event row "
        "(including later allowed_dates and last_decision_date) becomes visible at 15:00 on its "
        "latest affected date (visible_at). Point-in-time decisions live in the decisions table "
        "with one row per decision date and its own visible_at."
    ),
}

EVENT_SET_DESCRIPTIONS = {
    "weekly_macd": "Phase-2 weekly MACD event table (events.csv).",
    "daily_macd": "Phase-4 C4 daily MACD event table (daily_macd_events.csv).",
}


# Values used in table output; tests and readers rely on these names.
@dataclasses.dataclass(frozen=True)
class ColumnDef:
    name: str
    arrow_type: pa.DataType
    nullable: bool = True
    description: str = ""


@dataclasses.dataclass(frozen=True)
class TableSchema:
    name: str
    columns: tuple[ColumnDef, ...]
    primary_key: tuple[str, ...]
    description: str = ""

    def arrow_schema(self) -> pa.Schema:
        return pa.schema(
            [pa.field(column.name, column.arrow_type, nullable=column.nullable) for column in self.columns]
        )

    def manifest_definition(self) -> dict[str, Any]:
        return {
            "description": self.description,
            "primary_key": list(self.primary_key),
            "columns": {
                column.name: {
                    "type": str(column.arrow_type),
                    "nullable": column.nullable,
                    "description": column.description,
                }
                for column in self.columns
            },
        }


STRING = pa.string()
DATE = pa.date32()
TIMESTAMP = pa.timestamp("us", tz="UTC")
FLOAT = pa.float64()
INT = pa.int64()
BOOL = pa.bool_()
DATE_LIST = pa.list_(pa.date32())


def _columns(*items: tuple[Any, ...]) -> tuple[ColumnDef, ...]:
    return tuple(ColumnDef(*item) for item in items)


TABLE_SCHEMAS: dict[str, TableSchema] = {
    "instruments": TableSchema(
        name="instruments",
        columns=_columns(
            ("code", STRING, False, "Frozen ETF code (six digits)."),
            ("name", STRING, True, "Instrument display name."),
            ("exchange", STRING, True, "Exchange code from the snapshot."),
            ("asset_class", STRING, True, "Snapshot asset class."),
            ("first_bar", DATE, True, "First raw bar date in the source snapshot."),
            ("last_bar", DATE, True, "Last in-window bar date for the instrument."),
            ("bars", INT, True, "In-window bar count recorded by the snapshot."),
            ("status", STRING, True, "Snapshot instrument status."),
            ("visible_at", TIMESTAMP, True, "When the snapshot metadata is visible (last_bar close)."),
        ),
        primary_key=("code",),
        description="Instrument master rows from the frozen snapshot.",
    ),
    "calendar": TableSchema(
        name="calendar",
        columns=_columns(
            ("date", DATE, False, "Calendar date."),
            ("is_open", BOOL, False, "True for an open trading day."),
            ("source", STRING, True, "Calendar source label."),
            ("visible_at", TIMESTAMP, True, "Calendar day close visibility timestamp."),
        ),
        primary_key=("date",),
        description="Trading calendar rows preserved from the frozen snapshot.",
    ),
    "corporate_actions": TableSchema(
        name="corporate_actions",
        columns=_columns(
            ("code", STRING, False, "ETF code."),
            ("ex_date", DATE, False, "Ex-dividend/split effective date."),
            ("type", STRING, False, "Corporate action type."),
            ("price_ratio", FLOAT, True, "Price ratio when supplied."),
            ("dividend", FLOAT, True, "Dividend amount when supplied."),
            ("cumulative_delta", FLOAT, True, "Cumulative adjustment delta."),
            ("source", STRING, True, "Corporate action source."),
            ("confidence", STRING, True, "Source confidence label."),
            ("visible_at", TIMESTAMP, True, "Ex-date close visibility timestamp."),
        ),
        primary_key=("code", "ex_date", "type"),
        description="Corporate actions preserved from the frozen snapshot.",
    ),
    "universe": TableSchema(
        name="universe",
        columns=_columns(
            ("as_of", DATE, False, "Snapshot universe as-of date."),
            ("code", STRING, False, "ETF code."),
            ("in_universe", BOOL, False, "Whether the code is in the frozen pool."),
            ("first_bar", DATE, True, "First available bar date."),
            ("last_bar", DATE, True, "Last available bar date."),
            ("eligible_from", DATE, True, "Historical eligibility start date recorded by the snapshot."),
            ("visible_at", TIMESTAMP, True, "Universe as-of close visibility timestamp."),
        ),
        primary_key=("as_of", "code"),
        description=(
            "Frozen ETF pool and historical eligibility fields. The current snapshot records a "
            "single as_of date; older universe changes are not present and survivorship bias is "
            "preserved as a disclosed limitation."
        ),
    ),
    "quality": TableSchema(
        name="quality",
        columns=_columns(
            ("code", STRING, False, "ETF code."),
            ("bars", INT, True, "Bar count recorded by snapshot quality."),
            ("expected_sessions", INT, True, "Expected session count."),
            ("missing_sessions", INT, True, "Missing session count."),
            ("missing_pct", FLOAT, True, "Missing session percentage."),
            ("dividends", INT, True, "Dividend event count."),
            ("splits", INT, True, "Split event count."),
            ("unmatched_raw_jumps", INT, True, "Unmatched raw jump count."),
            ("max_adj_jump", FLOAT, True, "Maximum adjusted jump."),
            ("status", STRING, True, "Quality status."),
            ("gate_blockers", STRING, True, "Semicolon-separated quality blockers."),
            ("visible_at", TIMESTAMP, True, "Research-window end visibility timestamp."),
        ),
        primary_key=("code",),
        description="Snapshot quality rows preserved for audit.",
    ),
    "bars_raw": TableSchema(
        name="bars_raw",
        columns=_columns(
            ("code", STRING, False, "ETF code."),
            ("date", DATE, False, "Trade date."),
            ("open", FLOAT, True, "Raw unadjusted open."),
            ("high", FLOAT, True, "Raw unadjusted high."),
            ("low", FLOAT, True, "Raw unadjusted low."),
            ("close", FLOAT, True, "Raw unadjusted close."),
            ("volume", FLOAT, True, "Raw daily volume."),
            ("amount", FLOAT, True, "Raw daily turnover amount."),
            ("source", STRING, True, "Raw bar source label."),
            ("visible_at", TIMESTAMP, True, "Trade date 15:00 Asia/Shanghai visibility timestamp."),
        ),
        primary_key=("code", "date"),
        description="Raw unadjusted daily bars within the declared research window end.",
    ),
    "adjust_factors": TableSchema(
        name="adjust_factors",
        columns=_columns(
            ("code", STRING, False, "ETF code."),
            ("date", DATE, False, "Trade date."),
            ("split_factor", FLOAT, True, "Split factor."),
            ("adj_open", FLOAT, True, "Adjusted open; NULL is preserved, never raw-filled per field."),
            ("adj_high", FLOAT, True, "Adjusted high; NULL is preserved."),
            ("adj_low", FLOAT, True, "Adjusted low; NULL is preserved."),
            ("adj_close", FLOAT, True, "Adjusted close; NULL is preserved."),
            ("total_return_factor", FLOAT, True, "Total-return factor."),
            ("method", STRING, True, "Adjustment method label."),
            ("visible_at", TIMESTAMP, True, "Trade date 15:00 Asia/Shanghai visibility timestamp."),
        ),
        primary_key=("code", "date"),
        description="Adjusted price records preserved from the frozen snapshot.",
    ),
    "bars_adjusted": TableSchema(
        name="bars_adjusted",
        columns=_columns(
            ("code", STRING, False, "ETF code."),
            ("date", DATE, False, "Trade date."),
            ("raw_open", FLOAT, True, "Raw open."),
            ("raw_high", FLOAT, True, "Raw high."),
            ("raw_low", FLOAT, True, "Raw low."),
            ("raw_close", FLOAT, True, "Raw close."),
            ("raw_volume", FLOAT, True, "Raw volume."),
            ("raw_amount", FLOAT, True, "Raw amount."),
            ("adj_open", FLOAT, True, "Adjusted open from adjust_factors."),
            ("adj_high", FLOAT, True, "Adjusted high from adjust_factors."),
            ("adj_low", FLOAT, True, "Adjusted low from adjust_factors."),
            ("adj_close", FLOAT, True, "Adjusted close from adjust_factors."),
            ("has_adjust_record", BOOL, False, "Whether an adjust_factor row exists for (code, date)."),
            ("open", FLOAT, True, "Effective open under the frozen price-basis rule."),
            ("high", FLOAT, True, "Effective high under the frozen price-basis rule."),
            ("low", FLOAT, True, "Effective low under the frozen price-basis rule."),
            ("close", FLOAT, True, "Effective close under the frozen price-basis rule."),
            ("price_basis", STRING, False, "Name of the price-basis rule."),
            ("visible_at", TIMESTAMP, True, "Trade date 15:00 Asia/Shanghai visibility timestamp."),
        ),
        primary_key=("code", "date"),
        description=(
            "Canonical joined table carrying raw prices, adjusted prices, record presence and "
            "effective prices under the frozen price-basis convention."
        ),
    ),
    "events": TableSchema(
        name="events",
        columns=_columns(
            ("event_set", STRING, False, "Event source: weekly_macd or daily_macd."),
            ("event_id", STRING, False, "Deterministic key event_set:code:data_date."),
            ("code", STRING, False, "ETF code."),
            ("name", STRING, True, "Instrument name."),
            ("sector", STRING, True, "Sector label."),
            ("data_date", DATE, False, "Signal bar/week label date."),
            ("first_decision_date", DATE, False, "First observation/decision date."),
            ("last_decision_date", DATE, True, "Last observation/decision date."),
            ("days_triggered", INT, True, "Number of triggered decision days."),
            ("allowed_any", BOOL, False, "Whether any observation was allowed."),
            ("allowed_first", BOOL, False, "Whether the first observation was allowed."),
            ("allowed_dates", DATE_LIST, False, "Allowed decision dates from the source event table."),
            ("first_level", STRING, True, "Risk level at first decision."),
            ("levels", STRING, True, "Weekly levels sequence."),
            ("gates", STRING, True, "Weekly gates sequence."),
            ("gate", STRING, True, "Daily gate result."),
            ("dif", FLOAT, True, "MACD DIF at the signal."),
            ("dea", FLOAT, True, "MACD DEA at the signal."),
            ("weekly_close", FLOAT, True, "Weekly close for weekly events."),
            ("close", FLOAT, True, "Daily close for daily events."),
            ("oil_ambiguous", BOOL, True, "Weekly oil-proxy ambiguity flag."),
            ("signal_type", STRING, True, "Daily signal type."),
            ("period", STRING, True, "Daily signal period."),
            ("extra_json", STRING, True, "Unmapped source columns as canonical JSON."),
            ("source_file", STRING, False, "Logical source name: weekly_macd or daily_macd."),
            ("source_row_sha256", STRING, False, "SHA-256 of the canonical source row."),
            ("visible_at", TIMESTAMP, True, "Visibility of the full aggregated event row."),
            ("first_visible_at", TIMESTAMP, True, "Visibility of the first decision."),
        ),
        primary_key=("event_set", "code", "data_date"),
        description=(
            "Frozen event rows from phase-2 weekly and phase-4 daily event tables. Full rows "
            "include later allowed_dates, so visible_at reflects completion; first_visible_at is "
            "the first decision visibility."
        ),
    ),
    "decisions": TableSchema(
        name="decisions",
        columns=_columns(
            ("event_set", STRING, False, "Event source: weekly_macd or daily_macd."),
            ("event_id", STRING, False, "Parent event key."),
            ("code", STRING, False, "ETF code."),
            ("name", STRING, True, "Instrument name."),
            ("sector", STRING, True, "Sector label."),
            ("data_date", DATE, False, "Signal bar/week label date."),
            ("decision_date", DATE, False, "Decision date."),
            ("decision_seq", INT, False, "One-based order of this decision date within the event."),
            ("is_first_decision", BOOL, False, "True for first_decision_date."),
            ("is_allowed", BOOL, False, "Whether this decision date was allowed."),
            ("first_level", STRING, True, "First-decision risk level (NULL on later rows)."),
            ("visible_at", TIMESTAMP, True, "Decision date 15:00 Asia/Shanghai visibility timestamp."),
        ),
        primary_key=("event_set", "event_id", "decision_date"),
        description="Point-in-time decision rows derived from frozen event fields.",
    ),
}

# Retain the original schema verbatim for immutable 1.0 bundles. A version
# mismatch must never be resolved by inferring the schema from the file.
LEGACY_TABLE_SCHEMAS = TABLE_SCHEMAS.copy()
UNIVERSE_SOURCE_FIELDS = ("source", "source_name", "source_id", "provider", "vendor", "upstream_source")
UNIVERSE_VERSION_FIELDS = (
    "source_version",
    "snapshot_version",
    "snapshot_id",
    "source_snapshot",
    "source_revision",
    "revision",
    "version",
)
UNIVERSE_PUBLICATION_FIELDS = ("published_at",)
UNIVERSE_AVAILABILITY_FIELDS = ("available_at", "source_available_at")
UNIVERSE_COLLECTION_FIELDS = ("collected_at", "ingested_at", "observed_at", "fetched_at")
UNIVERSE_TIME_FIELDS = UNIVERSE_PUBLICATION_FIELDS + UNIVERSE_AVAILABILITY_FIELDS + UNIVERSE_COLLECTION_FIELDS
UNIVERSE_PROVENANCE_FIELDS = UNIVERSE_SOURCE_FIELDS + UNIVERSE_VERSION_FIELDS + UNIVERSE_TIME_FIELDS

TABLE_SCHEMAS["universe"] = dataclasses.replace(
    LEGACY_TABLE_SCHEMAS["universe"],
    description="ETF membership history. Missing or late upstream evidence cannot establish a point-in-time pool.",
    columns=LEGACY_TABLE_SCHEMAS["universe"].columns[:-1]
    + _columns(
        ("visible_at", TIMESTAMP, True, "Explicit visibility instant in UTC, unknown if missing or invalid."),
        ("source_visible_at", STRING, True, "Original visible_at value before timestamp parsing."),
        ("effective_visible_at", TIMESTAMP, True, "Latest of snapshot close and all attested visibility clocks."),
        *((name, STRING, True, f"Original optional universe.{name} value.") for name in UNIVERSE_PROVENANCE_FIELDS),
    ),
)
TABLE_ORDER: tuple[str, ...] = tuple(TABLE_SCHEMAS)


def date_visible_at(day: dt.date) -> dt.datetime:
    """Return 15:00 Asia/Shanghai on ``day`` as an aware UTC datetime."""

    local = dt.datetime(day.year, day.month, day.day, MARKET_CLOSE_HOUR, 0, 0, tzinfo=CST)
    return local.astimezone(UTC)


def normalize_as_of(value: Any) -> dt.datetime | None:
    """Normalize an as-of cutoff to an aware UTC datetime.

    A bare date (or date-only ISO string) means 15:00 Asia/Shanghai on that
    date, matching the frozen market-close visibility policy.  Naive datetimes
    are treated as Asia/Shanghai local time.
    """

    if value is None:
        return None
    if isinstance(value, dt.datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=CST)
        return value.astimezone(UTC)
    if isinstance(value, dt.date):
        return date_visible_at(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if len(text) == 8 and text.isdigit():
            return date_visible_at(dt.date(int(text[:4]), int(text[4:6]), int(text[6:8])))
        if len(text) == 10:
            return date_visible_at(dt.date.fromisoformat(text))
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=CST)
        return parsed.astimezone(UTC)
    raise TypeError(f"unsupported as_of value: {type(value)!r}")


def field_definitions(schemas: dict[str, TableSchema] = TABLE_SCHEMAS) -> dict[str, Any]:
    return {name: schemas[name].manifest_definition() for name in TABLE_ORDER}
