"""Build an immutable natural research freeze snapshot for one trading day.

The continuous dual-engine job needs a verified frozen dataset whose
``research_window.end`` equals the observed natural session.  This module
assembles that dataset from the production data sources only:

* raw ETF daily bars and forward-adjusted (qfq) bars from Tencent's public
  kline endpoints for the immutable 40-ETF pool (``qp.signals.universe.TARGETS``);
* the production ``market.trading_day`` calendar (``origin="qp"``);
* daily macro closes from FRED (VIXCLS, DGS10, DCOILWTICO) used by the frozen
  weekly-MACD risk gate with prior-close alignment; the published CSV carries no
  intraday open, so the optional day-open ambiguity flag stays false;
* weekly MACD golden-cross events recomputed from the frozen adjusted bars and
  the frozen ``qp.signals.indicators`` / ``qp.signals.risk`` rules.

The research window starts at a fixed date so the continuous observation window
can compare datasets across days; the end date is the observed session.  Data
that does not reach the observed session fails closed (no snapshot, no claim).
"""

from __future__ import annotations

import bisect
import csv
import datetime as dt
import fcntl
import hashlib
import json
import math
import os
import shutil
import sqlite3
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from qp.market.http import fetch as http_fetch
from qp.market.kline import exchange_prefixed_code
from qp.research.freeze import build_frozen_dataset
from qp.research.freeze.reader import verify_frozen_dataset
from qp.research.freeze.source import sha256_file
from qp.signals.indicators import Bar, indicator_value, weekly_golden_cross
from qp.signals.macro import CRUDE_OIL_BLOCK, evaluate_risk, parse_fred_csv
from qp.signals.risk import gate_action
from qp.signals.universe import TARGETS, Target

from .errors import NaturalBuildError, NaturalSourceError

NATURAL_BUILD_VERSION = "natural-daily-freeze.v1"
DEFAULT_WINDOW_START = dt.date(2025, 7, 1)
DEFAULT_CALENDAR_START = dt.date(2024, 4, 30)
WINDOW_BARS = 280
MIN_DAILY_BARS = 65
MACRO_OBSERVATION_MAX_AGE_SEC = 7 * 86400
SOURCE_BINDING_FILE = "binding.json"
SOURCE_BINDING_FORMAT = "qp-natural-source-binding"
SOURCE_BINDING_SCHEMA_VERSION = "1.0"
TRIGGER_IDENTITY_FIELDS = (
    "role",
    "business_day",
    "timer_unit",
    "timer_service_unit",
    "timer_last_trigger",
    "service_invocation_id",
    "service_exec_start",
)
CST = dt.timezone(dt.timedelta(hours=8))
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"

TENCENT_RAW_URL = "https://web.ifzq.gtimg.cn/appstock/app/kline/kline"
# Tencent's web fqkline/get endpoint caps date-range responses at 640 rows
# and can serve stale cached ranges.  The proxy newfqkline/get endpoint
# returns fresh qfq rows counted back from an explicit end date, so qfq
# history is paged in bounded requests and still required to match raw.
TENCENT_QFQ_URL = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"
QFQ_PAGE_SIZE = 650
QFQ_MAX_PAGES = 20
FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"
FRED_SERIES = {"vix": "VIXCLS", "us_10y": "DGS10", "crude_oil": "DCOILWTICO"}
FRED_START = "2019-01-01"

WEEKLY_COLUMNS = [
    "code",
    "name",
    "sector",
    "data_date",
    "first_decision_date",
    "last_decision_date",
    "days_triggered",
    "signal_type",
    "period",
    "dif",
    "dea",
    "weekly_close",
    "first_level",
    "levels",
    "gates",
    "allowed_any",
    "allowed_first",
    "allowed_dates",
    "oil_ambiguous",
]

SNAPSHOT_SCHEMA_SQL = """
CREATE TABLE instrument(code text primary key,name text,exchange text,asset_class text,first_bar text,last_bar text,bars integer,status text);
CREATE TABLE calendar(date text primary key,is_open integer,source text);
CREATE TABLE bar(code text,date text,open real,high real,low real,close real,volume real,amount real,source text,primary key(code,date));
CREATE TABLE corporate_action(code text,ex_date text,type text,price_ratio real,dividend real,cumulative_delta real,source text,confidence text,primary key(code,ex_date,type));
CREATE TABLE adjust_factor(code text,date text,split_factor real,adj_close real,adj_open real,adj_high real,adj_low real,total_return_factor real,method text,primary key(code,date));
CREATE TABLE universe(as_of text,code text,in_universe integer,first_bar text,last_bar text,eligible_from text,primary key(as_of,code));
CREATE TABLE quality(code text primary key,bars integer,expected_sessions integer,missing_sessions integer,missing_pct real,dividends integer,splits integer,unmatched_raw_jumps integer,max_adj_jump real,status text,gate_blockers text);
CREATE TABLE meta(key text primary key,value text);
"""


@dataclass(frozen=True)
class BarValues:
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class MacroSeries:
    dates: list[dt.date]
    opens: list[float | None]
    closes: list[float]


def _response_json(response: Any) -> Any:
    json_method = getattr(response, "json", None)
    if callable(json_method):
        return json_method()
    if isinstance(response, (bytes, bytearray)):
        return json.loads(response.decode("utf-8"))
    if isinstance(response, str):
        return json.loads(response)
    return response


def _response_text(response: Any) -> str:
    body = getattr(response, "body", None)
    if isinstance(body, (bytes, bytearray)):
        return body.decode("utf-8")
    if isinstance(body, str):
        return body
    text_method = getattr(response, "text", None)
    if callable(text_method):
        return text_method()
    if isinstance(response, (bytes, bytearray)):
        return response.decode("utf-8")
    if isinstance(response, str):
        return response
    raise NaturalSourceError(f"unsupported FRED response type: {type(response).__name__}")


def _fetch_with_retry(
    fetch_fn: Callable[..., Any],
    url: str,
    *,
    source: str,
    attempts: int = 3,
    **kwargs: Any,
) -> Any:
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return fetch_fn(url, **kwargs)
        except Exception as exc:  # network/HTTP failures are source failures
            last_error = exc
            if attempt < attempts:
                time.sleep(2.0 * attempt)
    raise NaturalSourceError(f"{source} fetch failed: {type(last_error).__name__}: {last_error}") from last_error


def _kline_entries(payload: Any, *, symbol: str, key: str) -> list[Any]:
    if not isinstance(payload, Mapping):
        raise NaturalSourceError(f"tencent response is not an object for {symbol}")
    data = payload.get("data")
    entry = data.get(symbol) if isinstance(data, Mapping) else None
    rows = entry.get(key) if isinstance(entry, Mapping) else None
    if not isinstance(rows, list) or not rows:
        raise NaturalSourceError(f"tencent {key} rows missing for {symbol}")
    return rows


def _parse_kline_row(raw: Any, *, symbol: str, key: str) -> tuple[dt.date, BarValues]:
    if not isinstance(raw, (list, tuple)) or len(raw) < 6:
        raise NaturalSourceError(f"tencent {key} malformed row for {symbol}")
    try:
        day = dt.date.fromisoformat(str(raw[0])[:10])
        open_, close, high, low, volume = (float(raw[index]) for index in (1, 2, 3, 4, 5))
    except (TypeError, ValueError) as exc:
        raise NaturalSourceError(f"tencent {key} invalid values for {symbol}: {raw!r}") from exc
    if (
        not all(math.isfinite(value) for value in (open_, close, high, low, volume))
        or min(open_, close, high, low) <= 0
        or volume < 0
        or high < max(open_, close)
        or low > min(open_, close)
    ):
        raise NaturalSourceError(f"tencent {key} invalid OHLCV for {symbol}@{day}: {raw!r}")
    return day, BarValues(open=open_, high=high, low=low, close=close, volume=volume)


def _parse_kline_rows(
    payload: Any,
    *,
    symbol: str,
    key: str,
    start: dt.date,
    end: dt.date,
) -> dict[dt.date, BarValues]:
    out: dict[dt.date, BarValues] = {}
    for raw in _kline_entries(payload, symbol=symbol, key=key):
        day, values = _parse_kline_row(raw, symbol=symbol, key=key)
        if start <= day <= end:
            existing = out.get(day)
            if existing is not None and existing != values:
                raise NaturalSourceError(f"tencent {key} conflicting duplicate bar for {symbol}@{day.isoformat()}")
            out[day] = values
    if not out:
        raise NaturalSourceError(f"tencent {key} has no rows in range for {symbol}")
    return out


def _fetch_tencent_qfq(
    code: str,
    start: dt.date,
    end: dt.date,
    *,
    fetch_fn: Callable[..., Any] = http_fetch,
    raw_bars: Mapping[dt.date, BarValues] | None = None,
) -> dict[dt.date, BarValues]:
    """Fetch qfq bars newest-first in bounded count pages ending at ``end``.

    Tencent's web ``fqkline/get`` endpoint caps date-range responses at 640 rows
    (older sessions are silently dropped) and can serve stale cached ranges.
    The proxy ``newfqkline/get`` endpoint returns fresh qfq rows counted back
    from an explicit end date, so history is paged until the earliest returned
    row reaches ``start`` or history is exhausted.  Each page is checked against
    its explicit cursor cutoff, conflicting duplicate dates are rejected, and a
    page-key switch between ``qfqday`` and ``day`` is refused unless the whole
    history uses ``day`` and is provably identical to the raw bars (no dividend
    adjustment in the range).  The caller still requires the merged qfq date set
    to equal raw exactly, so any genuine qfq lag fails closed instead of
    splicing raw prices into the adjusted series.
    """

    page_size = QFQ_PAGE_SIZE
    symbol = exchange_prefixed_code(code)
    headers = {"User-Agent": UA, "Referer": "https://gu.qq.com/"}
    merged: dict[dt.date, BarValues] = {}
    page_keys: set[str] = set()
    cursor = end
    for _ in range(QFQ_MAX_PAGES):
        qfq_params = {"param": f"{symbol},day,,{cursor.isoformat()},{page_size},qfq"}
        response = _fetch_with_retry(
            fetch_fn,
            TENCENT_QFQ_URL,
            source=f"tencent qfq {code}",
            params=qfq_params,
            headers=headers,
            proxy=False,
            timeout=20,
        )
        payload = _response_json(response)
        data = payload.get("data") if isinstance(payload, Mapping) else None
        entry = data.get(symbol) if isinstance(data, Mapping) else None
        qfq_key = "qfqday" if isinstance(entry, Mapping) and entry.get("qfqday") else "day"
        rows = _kline_entries(payload, symbol=symbol, key=qfq_key)
        page_dates: list[dt.date] = []
        page_values: dict[dt.date, BarValues] = {}
        for raw in rows:
            day, values = _parse_kline_row(raw, symbol=symbol, key=qfq_key)
            previous = page_values.get(day)
            if previous is not None and previous != values:
                raise NaturalSourceError(
                    f"tencent qfq page for {code} has conflicting duplicate rows at {day.isoformat()}"
                )
            page_values[day] = values
            page_dates.append(day)
        earliest = min(page_dates)
        if any(day > cursor for day in page_dates):
            if earliest > cursor:
                raise NaturalSourceError(
                    f"tencent qfq pagination did not advance for {code}: page starts at {earliest.isoformat()} "
                    f"after cursor {cursor.isoformat()}"
                )
            offending = sorted(day for day in page_dates if day > cursor)[0]
            raise NaturalSourceError(
                f"tencent qfq page for {code} contains {offending.isoformat()} beyond page cursor {cursor.isoformat()}"
            )
        page_keys.add(qfq_key)
        if len(page_keys) > 1:
            previous_key = sorted(page_keys - {qfq_key})[0]
            offending_date = min(page_values)
            raise NaturalSourceError(
                f"tencent qfq price basis switch for {code} at {offending_date.isoformat()}: "
                f"page key {qfq_key!r} cannot be proven equivalent to earlier {previous_key!r}"
            )
        for day, values in page_values.items():
            existing = merged.get(day)
            if existing is not None and existing != values:
                raise NaturalSourceError(
                    f"tencent qfq conflicting duplicate bar for {code}@{day.isoformat()}: {existing} != {values}"
                )
            if start <= day <= end:
                merged[day] = values
        if earliest <= start or len(rows) < page_size:
            break
        next_cursor = earliest - dt.timedelta(days=1)
        if next_cursor >= cursor:
            raise NaturalSourceError(f"tencent qfq pagination did not advance for {code}")
        cursor = next_cursor
    else:
        raise NaturalSourceError(f"tencent qfq pagination exceeded {QFQ_MAX_PAGES} pages for {code}")
    if not merged:
        raise NaturalSourceError(f"tencent qfq has no rows in range for {symbol}")
    if page_keys == {"day"}:
        # The endpoint occasionally answers with key ``day`` for unadjusted ETFs.
        # Accept it only when every row is provably identical to the raw series.
        if raw_bars is None:
            raise NaturalSourceError(
                f"tencent qfq returned unadjusted 'day' rows for {code} without raw bars to prove equivalence"
            )
        for day in sorted(merged):
            raw_values = raw_bars.get(day)
            if raw_values is None or merged[day] != raw_values:
                raise NaturalSourceError(
                    f"tencent qfq unadjusted 'day' bar for {code}@{day.isoformat()} is not equivalent to raw bars"
                )
    return merged


def fetch_tencent_bars(
    code: str,
    start: dt.date,
    end: dt.date,
    *,
    fetch_fn: Callable[..., Any] = http_fetch,
) -> tuple[dict[dt.date, BarValues], dict[dt.date, BarValues]]:
    """Fetch raw and qfq daily bars for one ETF; require identical date keys."""

    symbol = exchange_prefixed_code(code)
    headers = {"User-Agent": UA, "Referer": "https://gu.qq.com/"}
    raw_params = {"param": f"{symbol},day,{start.isoformat()},{end.isoformat()},2000"}
    raw_response = _fetch_with_retry(
        fetch_fn,
        TENCENT_RAW_URL,
        source=f"tencent raw {code}",
        params=raw_params,
        headers=headers,
        proxy=False,
        timeout=20,
    )
    raw = _parse_kline_rows(_response_json(raw_response), symbol=symbol, key="day", start=start, end=end)
    qfq = _fetch_tencent_qfq(code, start, end, fetch_fn=fetch_fn, raw_bars=raw)
    if set(raw) != set(qfq):
        raw_only = sorted(set(raw) - set(qfq))[:3]
        qfq_only = sorted(set(qfq) - set(raw))[:3]
        raise NaturalSourceError(
            f"tencent raw/qfq date mismatch for {code}: raw_only={raw_only} qfq_only={qfq_only}; "
            "refusing cross-basis price fallback"
        )
    return raw, qfq


def effective_bars(
    raw: Mapping[dt.date, BarValues],
    qfq: Mapping[dt.date, BarValues],
) -> dict[dt.date, BarValues]:
    """Effective prices for the natural pipeline: require complete adjusted bars."""

    if set(raw) != set(qfq):
        raise NaturalBuildError("raw/qfq dates differ; refusing cross-basis price splice")
    out: dict[dt.date, BarValues] = {}
    for day, values in raw.items():
        adjusted = qfq[day]
        out[day] = BarValues(
            open=adjusted.open,
            high=adjusted.high,
            low=adjusted.low,
            close=adjusted.close,
            volume=values.volume,
        )
    return out


def fetch_daily_bars(
    codes: Sequence[str],
    start: dt.date,
    end: dt.date,
    *,
    fetch_fn: Callable[..., Any] = http_fetch,
) -> dict[str, tuple[dict[dt.date, BarValues], dict[dt.date, BarValues]]]:
    """Fetch all target bars; require every code to have a bar on ``end`` (fail closed)."""

    out: dict[str, tuple[dict[dt.date, BarValues], dict[dt.date, BarValues]]] = {}
    for code in codes:
        raw, qfq = fetch_tencent_bars(code, start, end, fetch_fn=fetch_fn)
        latest = max(raw)
        if latest != end:
            raise NaturalSourceError(
                f"publication lag for {code}: latest bar {latest.isoformat()} != {end.isoformat()}"
            )
        out[code] = (raw, qfq)
    return out


def fetch_macro_series(*, fetch_fn: Callable[..., Any] = http_fetch) -> dict[str, MacroSeries]:
    """Fetch FRED daily closes for VIX / US 10Y / WTI (prior-close risk alignment)."""

    out: dict[str, MacroSeries] = {}
    for name, series_id in FRED_SERIES.items():
        response = _fetch_with_retry(
            fetch_fn,
            FRED_URL,
            source=f"fred {series_id}",
            params={"id": series_id, "cosd": FRED_START},
            # FRED hangs on the Chrome-like UA from nnG8 (phase-2 replay uses curl/default UA).
            headers={"User-Agent": "Mozilla/5.0"},
            proxy=True,
            timeout=30,
        )
        text = _response_text(response)
        try:
            observations = parse_fred_csv(text, series_id)
        except ValueError as exc:
            raise NaturalSourceError(str(exc)) from exc
        if not observations:
            raise NaturalSourceError(f"fred {series_id} series empty")
        ordered = [day for day, _value in observations]
        out[name] = MacroSeries(
            dates=ordered,
            opens=[None for _ in ordered],
            closes=[value for _day, value in observations],
        )
    return out


def _last_before(dates: Sequence[dt.date], day: dt.date) -> int | None:
    index = bisect.bisect_left(dates, day) - 1
    return index if index >= 0 else None


def _value_on(dates: Sequence[dt.date], values: Sequence[Any], day: dt.date) -> Any:
    index = bisect.bisect_left(dates, day)
    if index < len(dates) and dates[index] == day:
        return values[index]
    return None


def decision_epoch(day: dt.date) -> float:
    return dt.datetime.combine(day, dt.time(15, 30), tzinfo=CST).timestamp()


def _macro_timestamp(day: dt.date) -> float:
    return dt.datetime.combine(day, dt.time.min, tzinfo=dt.UTC).timestamp()


def build_risk_days(
    decision_dates: Sequence[dt.date],
    macro: Mapping[str, MacroSeries],
    *,
    oil_proxy: str = "prior_close",
) -> dict[dt.date, dict[str, Any]]:
    """Frozen risk gate alignment: prior US close before each decision day."""

    vix = macro["vix"]
    us10y = macro["us_10y"]
    oil = macro["crude_oil"]
    out: dict[dt.date, dict[str, Any]] = {}
    for day in decision_dates:
        iv = _last_before(vix.dates, day)
        iu = _last_before(us10y.dates, day)
        io = _last_before(oil.dates, day)
        vix_value = vix.closes[iv] if iv is not None else None
        us10y_value = us10y.closes[iu] if iu is not None else None
        oil_prior = oil.closes[io] if io is not None else None
        oil_open = _value_on(oil.dates, oil.opens, day)
        oil_value = oil_open if oil_proxy == "day_open" and oil_open is not None else oil_prior
        source_timestamps: dict[str, float] = {}
        if vix_value is not None and iv is not None:
            source_timestamps["vix"] = _macro_timestamp(vix.dates[iv])
        if us10y_value is not None and iu is not None:
            source_timestamps["us_10y"] = _macro_timestamp(us10y.dates[iu])
        if oil_value is not None:
            if oil_proxy == "day_open" and oil_open is not None:
                source_timestamps["crude_oil"] = _macro_timestamp(day)
            elif io is not None:
                source_timestamps["crude_oil"] = _macro_timestamp(oil.dates[io])
        state = evaluate_risk(
            {"vix": vix_value, "us_10y": us10y_value, "crude_oil": oil_value},
            now=decision_epoch(day),
            source_timestamps=source_timestamps,
            max_source_age=MACRO_OBSERVATION_MAX_AGE_SEC,
        )
        ambiguous = (
            state["crude_oil"] is not None
            and oil_prior is not None
            and oil_open is not None
            and (oil_prior > CRUDE_OIL_BLOCK) != (oil_open > CRUDE_OIL_BLOCK)
        )
        out[day] = {
            "date": day,
            "vix": state["vix"],
            "us_10y": state["us_10y"],
            "crude_oil_prior": oil_prior,
            "crude_oil_open": oil_open,
            "crude_oil": state["crude_oil"],
            "oil_ambiguous": ambiguous,
            "level": state["level"],
            "message": state["message"],
            "triggers": list(state.get("triggers") or []),
            "missing": ",".join(state.get("missing_fields") or []),
        }
    return out


def generate_weekly_events(
    bars_by_code: Mapping[str, Mapping[dt.date, BarValues]],
    decision_dates: Sequence[dt.date],
    risk_by_date: Mapping[dt.date, Mapping[str, Any]],
    *,
    targets: Sequence[Target] = TARGETS,
    window_bars: int = WINDOW_BARS,
    min_daily_bars: int = MIN_DAILY_BARS,
) -> list[dict[str, str]]:
    """Recompute phase-2 weekly MACD golden-cross events from frozen bars."""

    series_by_code: dict[str, tuple[list[dt.date], list[Bar]]] = {}
    for code, rows in bars_by_code.items():
        ordered = sorted(rows)
        dates = list(ordered)
        bars = []
        for day in ordered:
            values = rows[day]
            bars.append(
                Bar(
                    date=day,
                    close=values.close,
                    open=values.open,
                    high=values.high,
                    low=values.low,
                    volume=values.volume,
                )
            )
        series_by_code[code] = (dates, bars)

    signal_days: list[dict[str, Any]] = []
    for day in decision_dates:
        risk = risk_by_date[day]
        for target in targets:
            series = series_by_code.get(target.code)
            if not series:
                continue
            dates, bars = series
            index = bisect.bisect_right(dates, day)
            if index == 0 or dates[index - 1] != day:
                continue
            window = bars[max(0, index - window_bars) : index]
            if len(window) < min_daily_bars:
                continue
            triggered, diag = weekly_golden_cross(window)
            if not triggered:
                continue
            gate = gate_action(str(risk["level"]), target.sector, target.name)
            signal_days.append(
                {
                    "decision_date": day.isoformat(),
                    "code": target.code,
                    "name": target.name,
                    "sector": target.sector,
                    "signal_type": "weekly_macd_golden_cross",
                    "period": "W",
                    "data_date": diag["data_date"],
                    "dif": indicator_value(diag["dif"], 6),
                    "dea": indicator_value(diag["dea"], 6),
                    "weekly_close": indicator_value(diag["weekly_close"], 6),
                    "risk_level": risk["level"],
                    "oil_ambiguous": bool(risk["oil_ambiguous"]),
                    "gate": gate,
                }
            )

    events: dict[tuple[str, str], dict[str, Any]] = {}
    order: list[tuple[str, str]] = []
    for row in signal_days:
        key = (row["code"], row["data_date"])
        event = events.get(key)
        if event is None:
            event = {
                "code": row["code"],
                "name": row["name"],
                "sector": row["sector"],
                "data_date": row["data_date"],
                "first_decision_date": row["decision_date"],
                "last_decision_date": row["decision_date"],
                "days_triggered": 0,
                "signal_type": row["signal_type"],
                "period": row["period"],
                "allowed_any": False,
                "allowed_first": None,
                "allowed_dates": [],
                "first_level": row["risk_level"],
                "levels": [],
                "gates": [],
                "dif": row["dif"],
                "dea": row["dea"],
                "weekly_close": row["weekly_close"],
                "oil_ambiguous": False,
            }
            events[key] = event
            order.append(key)
        event["last_decision_date"] = row["decision_date"]
        event["days_triggered"] += 1
        event["levels"].append(row["risk_level"])
        event["gates"].append(row["gate"])
        event["oil_ambiguous"] = event["oil_ambiguous"] or bool(row["oil_ambiguous"])
        if event["allowed_first"] is None:
            event["allowed_first"] = row["gate"] == "allowed"
        if row["gate"] == "allowed":
            event["allowed_any"] = True
            event["allowed_dates"].append(row["decision_date"])

    rows_out: list[dict[str, str]] = []
    for key in order:
        event = events[key]
        rows_out.append(
            {
                "code": event["code"],
                "name": event["name"],
                "sector": event["sector"],
                "data_date": event["data_date"],
                "first_decision_date": event["first_decision_date"],
                "last_decision_date": event["last_decision_date"],
                "days_triggered": str(event["days_triggered"]),
                "signal_type": event["signal_type"],
                "period": event["period"],
                "dif": str(event["dif"]),
                "dea": str(event["dea"]),
                "weekly_close": str(event["weekly_close"]),
                "first_level": event["first_level"],
                "levels": "|".join(dict.fromkeys(event["levels"])),
                "gates": "|".join(dict.fromkeys(event["gates"])),
                "allowed_any": "True" if event["allowed_any"] else "False",
                "allowed_first": "True" if event["allowed_first"] else "False",
                "allowed_dates": "|".join(event["allowed_dates"]),
                "oil_ambiguous": "True" if event["oil_ambiguous"] else "False",
            }
        )
    rows_out.sort(key=lambda row: (row["code"], row["data_date"]))
    return rows_out


def _write_weekly_events(path: Path, rows: Sequence[Mapping[str, str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=WEEKLY_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _write_macro(path: Path, series: MacroSeries) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "open", "close"])
        for day, open_, close in zip(series.dates, series.opens, series.closes, strict=True):
            writer.writerow([day.isoformat(), "" if open_ is None else f"{open_:.6f}", f"{close:.6f}"])


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _canonical_sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _normalize_code_version(code_version: Mapping[str, Any] | None) -> dict[str, Any]:
    if code_version is None:
        return {"natural_build": NATURAL_BUILD_VERSION}
    return json.loads(_canonical_json(dict(code_version)))


def _trigger_identity(code_version: Mapping[str, Any] | None) -> dict[str, str | None] | None:
    if not isinstance(code_version, Mapping):
        return None
    provenance = code_version.get("schedule_provenance")
    if not isinstance(provenance, Mapping):
        return None
    return {
        field: (None if provenance.get(field) is None else str(provenance.get(field)))
        for field in TRIGGER_IDENTITY_FIELDS
    }


def _code_version_without_provenance(code_version: Any) -> dict[str, Any] | None:
    if not isinstance(code_version, Mapping):
        return None
    return {key: value for key, value in code_version.items() if key != "schedule_provenance"}


def _targets_payload(targets: Sequence[Target]) -> list[dict[str, str]]:
    return [
        {"code": str(target.code), "name": str(target.name), "sector": str(target.sector)}
        for target in sorted(targets, key=lambda item: str(item.code))
    ]


def _bars_fingerprint(
    bars_by_code: Mapping[str, tuple[Mapping[dt.date, BarValues], Mapping[dt.date, BarValues]]],
) -> str | None:
    if not bars_by_code:
        return None

    def serialize(rows: Mapping[dt.date, BarValues]) -> list[list[Any]]:
        return [
            [day.isoformat(), values.open, values.high, values.low, values.close, values.volume]
            for day, values in sorted(rows.items())
        ]

    payload = [
        {"code": str(code), "raw": serialize(bars_by_code[code][0]), "qfq": serialize(bars_by_code[code][1])}
        for code in sorted(bars_by_code)
    ]
    return _canonical_sha256(payload)


def _macro_fingerprint(macro: Mapping[str, MacroSeries]) -> str | None:
    if not macro:
        return None
    payload = {
        str(name): {
            "dates": [day.isoformat() for day in series.dates],
            "opens": list(series.opens),
            "closes": list(series.closes),
        }
        for name, series in sorted(macro.items())
    }
    return _canonical_sha256(payload)


def _open_dates_digest(open_dates: Sequence[dt.date], calendar_start: dt.date, as_of: dt.date) -> str:
    days = sorted({day.isoformat() for day in open_dates if calendar_start <= day <= as_of})
    return _canonical_sha256(days)


def _build_parameters(
    *, window_start: dt.date, calendar_start: dt.date, as_of: dt.date, dataset_name: str
) -> dict[str, Any]:
    return {
        "build_version": NATURAL_BUILD_VERSION,
        "window_bars": WINDOW_BARS,
        "min_daily_bars": MIN_DAILY_BARS,
        "bar_source": TENCENT_RAW_URL,
        "adjust_source": TENCENT_QFQ_URL,
        "macro_source": FRED_URL,
        "macro_series": dict(FRED_SERIES),
        "fred_start": FRED_START,
        "oil_proxy": "prior_close",
        "dataset_name": dataset_name,
    }


def _source_binding_payload(
    *,
    as_of: dt.date,
    window_start: dt.date,
    calendar_start: dt.date,
    open_dates: Sequence[dt.date],
    targets: Sequence[Target],
    bars_by_code: Mapping[str, tuple[Mapping[dt.date, BarValues], Mapping[dt.date, BarValues]]],
    macro: Mapping[str, MacroSeries],
    code_version: Mapping[str, Any],
    dataset_name: str,
) -> dict[str, Any]:
    return {
        "format": SOURCE_BINDING_FORMAT,
        "schema_version": SOURCE_BINDING_SCHEMA_VERSION,
        "business_day": as_of.isoformat(),
        "calendar_start": calendar_start.isoformat(),
        "research_window": {"start": window_start.isoformat(), "end": as_of.isoformat()},
        "calendar_open_dates_sha256": _open_dates_digest(open_dates, calendar_start, as_of),
        "targets": _targets_payload(targets),
        "build": _build_parameters(
            window_start=window_start, calendar_start=calendar_start, as_of=as_of, dataset_name=dataset_name
        ),
        "code_version": dict(code_version),
        "trigger": _trigger_identity(code_version),
        "inputs": {
            "bars_sha256": _bars_fingerprint(bars_by_code),
            "macro_sha256": _macro_fingerprint(macro),
        },
    }


def _binding_mismatches(
    payload: Mapping[str, Any],
    *,
    as_of: dt.date,
    window_start: dt.date,
    calendar_start: dt.date,
    targets: Sequence[Target],
    code_version: Mapping[str, Any],
    dataset_name: str,
    open_dates: Sequence[dt.date] | None = None,
    bars_by_code: Mapping[str, tuple[Mapping[dt.date, BarValues], Mapping[dt.date, BarValues]]] | None = None,
    macro: Mapping[str, MacroSeries] | None = None,
) -> list[str]:
    mismatches: list[str] = []
    if payload.get("format") != SOURCE_BINDING_FORMAT or payload.get("schema_version") != SOURCE_BINDING_SCHEMA_VERSION:
        mismatches.append("binding: unsupported format")
    for key, expected in (
        ("business_day", as_of.isoformat()),
        ("calendar_start", calendar_start.isoformat()),
        ("research_window", {"start": window_start.isoformat(), "end": as_of.isoformat()}),
    ):
        if payload.get(key) != expected:
            mismatches.append(f"{key}: found {payload.get(key)!r}, expected {expected!r}")
    if payload.get("targets") != _targets_payload(targets):
        found = [item.get("code") for item in payload.get("targets") or [] if isinstance(item, Mapping)]
        expected_codes = [item["code"] for item in _targets_payload(targets)]
        mismatches.append(f"targets: found {found!r}, expected {expected_codes!r}")
    if payload.get("trigger") != _trigger_identity(code_version):
        mismatches.append(f"trigger: found {payload.get('trigger')!r}, expected {_trigger_identity(code_version)!r}")
    if _code_version_without_provenance(payload.get("code_version")) != _code_version_without_provenance(code_version):
        mismatches.append("code_version: build configuration differs from source metadata")
    expected_build = _build_parameters(
        window_start=window_start, calendar_start=calendar_start, as_of=as_of, dataset_name=dataset_name
    )
    if payload.get("build") != expected_build:
        mismatches.append("build: build parameters differ from source metadata")
    if open_dates:
        digest = _open_dates_digest(open_dates, calendar_start, as_of)
        if payload.get("calendar_open_dates_sha256") != digest:
            mismatches.append("calendar: open dates differ from source metadata")
    inputs = payload["inputs"] if isinstance(payload.get("inputs"), Mapping) else {}
    if bars_by_code:
        bars_digest = _bars_fingerprint(bars_by_code)
        if inputs.get("bars_sha256") != bars_digest:
            mismatches.append(f"inputs.bars_sha256: found {inputs.get('bars_sha256')!r}, expected {bars_digest!r}")
    if macro:
        macro_digest = _macro_fingerprint(macro)
        if inputs.get("macro_sha256") != macro_digest:
            mismatches.append(f"inputs.macro_sha256: found {inputs.get('macro_sha256')!r}, expected {macro_digest!r}")
    return mismatches


def _binding_document_digest(payload: Mapping[str, Any], files: Mapping[str, Any]) -> str:
    return _canonical_sha256({"payload": payload, "files": files})


def _required_source_files(payload: Mapping[str, Any]) -> set[str]:
    build = payload["build"] if isinstance(payload.get("build"), Mapping) else {}
    macro_series = build["macro_series"] if isinstance(build.get("macro_series"), Mapping) else {}
    return {
        "etf_master.sqlite",
        "weekly_macd_events.csv",
        *{f"macro/{name}.csv" for name in macro_series},
    }


def _load_source_binding(source_dir: Path) -> dict[str, Any]:
    path = source_dir / SOURCE_BINDING_FILE
    if not path.is_file():
        raise NaturalBuildError(f"existing natural source bundle has no binding metadata: {source_dir}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise NaturalBuildError(f"existing natural source bundle binding unreadable: {source_dir}: {exc}") from exc
    if (
        not isinstance(data, dict)
        or data.get("format") != SOURCE_BINDING_FORMAT
        or data.get("schema_version") != SOURCE_BINDING_SCHEMA_VERSION
    ):
        raise NaturalBuildError(f"existing natural source bundle binding has unsupported format: {source_dir}")
    payload = data.get("payload")
    files = data.get("files")
    if not isinstance(payload, dict) or not isinstance(files, dict) or not files:
        raise NaturalBuildError(f"existing natural source bundle binding is incomplete: {source_dir}")
    if data.get("binding_sha256") != _binding_document_digest(payload, files):
        raise NaturalBuildError(f"existing natural source bundle binding checksum mismatch: {source_dir}")
    required = _required_source_files(payload)
    listed = set(files) if all(isinstance(key, str) for key in files) else set()
    if listed != required:
        missing_entries = sorted(required - listed)
        extra_entries = sorted(listed - required)
        raise NaturalBuildError(
            f"existing natural source bundle binding file set mismatch: missing={missing_entries} extra={extra_entries}"
        )
    try:
        actual_files = {
            item.relative_to(source_dir).as_posix()
            for item in source_dir.rglob("*")
            if item.is_file() and item.relative_to(source_dir).as_posix() != SOURCE_BINDING_FILE
        }
    except OSError as exc:
        raise NaturalBuildError(f"existing natural source bundle files unreadable: {source_dir}: {exc}") from exc
    if actual_files != required:
        missing_actual = sorted(required - actual_files)
        unlisted_actual = sorted(actual_files - required)
        raise NaturalBuildError(
            f"existing natural source bundle file set mismatch: missing={missing_actual} unlisted={unlisted_actual}"
        )
    base = source_dir.resolve()
    for relative, info in sorted(files.items()):
        if not isinstance(relative, str) or not isinstance(info, dict):
            raise NaturalBuildError(f"existing natural source bundle binding file entry malformed: {source_dir}")
        file_path = source_dir / relative
        try:
            resolved = file_path.resolve()
        except OSError as exc:
            raise NaturalBuildError(f"existing natural source bundle file unresolvable: {relative}: {exc}") from exc
        if resolved != base and base not in resolved.parents:
            raise NaturalBuildError(f"existing natural source bundle binding path escapes bundle: {relative}")
        if not file_path.is_file():
            raise NaturalBuildError(f"existing natural source bundle file missing: {relative}")
        actual = sha256_file(file_path)
        if actual != info.get("sha256"):
            raise NaturalBuildError(
                f"existing natural source bundle file digest mismatch for {relative}: found {actual}, "
                f"recorded {info.get('sha256')}"
            )
    return data


@contextmanager
def _freeze_lock(root: Path, as_of: dt.date):
    root.parent.mkdir(parents=True, exist_ok=True)
    lock_path = root.parent / f".{root.name}-{as_of.isoformat()}.lock"
    with lock_path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _exchange(code: str) -> str:
    return "SH" if exchange_prefixed_code(code).startswith("sh") else "SZ"


def _write_snapshot(
    path: Path,
    *,
    as_of: dt.date,
    window_start: dt.date,
    calendar_start: dt.date,
    open_dates: set[dt.date],
    bars_by_code: Mapping[str, tuple[Mapping[dt.date, BarValues], Mapping[dt.date, BarValues]]],
    targets: Sequence[Target],
    meta: Mapping[str, str],
) -> None:
    day = calendar_start
    calendar_rows: list[tuple[str, int, str]] = []
    while day <= as_of:
        calendar_rows.append((day.isoformat(), 1 if day in open_dates else 0, "qp.market.trading_day"))
        day += dt.timedelta(days=1)

    connection = sqlite3.connect(path)
    try:
        connection.executescript(SNAPSHOT_SCHEMA_SQL)
        connection.executemany("INSERT INTO calendar VALUES (?,?,?)", calendar_rows)
        for target in targets:
            code = target.code
            if code not in bars_by_code:
                raise NaturalBuildError(f"missing bars for target {code}")
            raw, qfq = bars_by_code[code]
            if not raw:
                raise NaturalBuildError(f"empty bars for target {code}")
            if set(raw) != set(qfq):
                raise NaturalBuildError(
                    f"{code}: raw/qfq dates differ; refusing cross-basis price splice in natural snapshot"
                )
            for bar_day in sorted(raw):
                values = raw[bar_day]
                amount = values.close * values.volume * 100.0
                connection.execute(
                    "INSERT INTO bar VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        code,
                        bar_day.isoformat(),
                        values.open,
                        values.high,
                        values.low,
                        values.close,
                        values.volume,
                        amount,
                        "tencent_day",
                    ),
                )
                adjusted = qfq[bar_day]
                connection.execute(
                    "INSERT INTO adjust_factor VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        code,
                        bar_day.isoformat(),
                        1.0,
                        adjusted.close,
                        adjusted.open,
                        adjusted.high,
                        adjusted.low,
                        1.0,
                        "tencent_qfq",
                    ),
                )
            first_bar = min(raw).isoformat()
            last_bar = max(raw).isoformat()
            connection.execute(
                "INSERT INTO instrument VALUES (?,?,?,?,?,?,?,?)",
                (
                    code,
                    target.name,
                    _exchange(code),
                    "etf",
                    first_bar,
                    last_bar,
                    len(raw),
                    "active",
                ),
            )
            connection.execute(
                "INSERT INTO universe VALUES (?,?,?,?,?,?)",
                (as_of.isoformat(), code, 1, first_bar, last_bar, first_bar),
            )
            expected = sum(1 for d in open_dates if min(raw) <= d <= max(raw))
            missing = max(0, expected - len(raw))
            missing_pct = round(missing / expected * 100.0, 4) if expected else 0.0
            connection.execute(
                "INSERT INTO quality VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    code,
                    len(raw),
                    expected,
                    missing,
                    missing_pct,
                    0,
                    0,
                    0,
                    0.0,
                    "research_ready" if missing == 0 else "missing_bars",
                    "natural_tencent_qfq;point_in_time_universe_not_available",
                ),
            )
        for key, value in sorted(meta.items()):
            connection.execute("INSERT INTO meta VALUES (?,?)", (key, value))
        connection.commit()
    finally:
        connection.close()


def _make_readonly(root: Path) -> None:
    for item in sorted(root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        os.chmod(item, 0o444 if item.is_file() else 0o555)
    os.chmod(root, 0o555)


def _cleanup(path: Path) -> None:
    if not path.exists():
        return
    for item in [path, *path.rglob("*")]:
        try:
            os.chmod(item, 0o755 if item.is_dir() else 0o644)
        except OSError:
            pass
    shutil.rmtree(path, ignore_errors=True)


def _read_source_meta(source_dir: Path) -> dict[str, str]:
    snapshot = source_dir / "etf_master.sqlite"
    try:
        connection = sqlite3.connect(snapshot.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            rows = connection.execute("SELECT key, value FROM meta").fetchall()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise NaturalBuildError(f"existing natural source bundle metadata unreadable: {source_dir}: {exc}") from exc
    return {str(key): str(value) for key, value in rows}


def _validate_source_meta(
    meta: Mapping[str, str], *, as_of: dt.date, window_start: dt.date, calendar_start: dt.date
) -> None:
    expected = {
        "snapshot_id": f"natural-etf-{as_of.isoformat()}",
        "window_start": window_start.isoformat(),
        "calendar_start": calendar_start.isoformat(),
        "data_cutoff": as_of.isoformat(),
    }
    mismatches = [
        f"{key}: found {meta.get(key)!r}, expected {value!r}"
        for key, value in expected.items()
        if str(meta.get(key) or "") != value
    ]
    if mismatches:
        raise NaturalBuildError("existing natural source bundle parameters mismatch: " + "; ".join(mismatches))


def _source_events_count(source_dir: Path, meta: Mapping[str, str] | None = None) -> int:
    meta = _read_source_meta(source_dir) if meta is None else meta
    raw = str(meta.get("events_count") or "").strip()
    events_path = source_dir / "weekly_macd_events.csv"
    try:
        with events_path.open(encoding="utf-8-sig", newline="") as handle:
            rows = sum(1 for _ in csv.reader(handle))
    except OSError as exc:
        raise NaturalBuildError(f"existing natural source bundle events unreadable: {source_dir}: {exc}") from exc
    actual = max(0, rows - 1)
    if raw.isdigit():
        expected = int(raw)
        if actual != expected:
            raise NaturalBuildError(
                f"existing natural source bundle event count mismatch: metadata={expected}, file={actual}"
            )
        return expected
    return actual


def _dataset_summary(
    path: Path,
    *,
    as_of: dt.date,
    window_start: dt.date,
    calendar_start: dt.date,
    targets: Sequence[Target] = TARGETS,
    code_version: Mapping[str, Any] | None = None,
    dataset_name: str = "natural",
    open_dates: Sequence[dt.date] | None = None,
    bars_by_code: Mapping[str, tuple[Mapping[dt.date, BarValues], Mapping[dt.date, BarValues]]] | None = None,
    macro: Mapping[str, MacroSeries] | None = None,
) -> dict[str, Any]:
    report = verify_frozen_dataset(path)
    if not report.get("ok"):
        raise NaturalBuildError(f"existing natural frozen dataset failed verification: {report.get('errors')}")
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    window = (manifest.get("parameters") or {}).get("research_window") or {}
    mismatches: list[str] = []
    for key, expected in (("start", window_start.isoformat()), ("end", as_of.isoformat())):
        if str(window.get(key) or "") != expected:
            mismatches.append(f"research_window.{key}: found {window.get(key)!r}, expected {expected!r}")
    snapshot_meta = ((manifest.get("source") or {}).get("snapshot") or {}).get("meta")
    if not isinstance(snapshot_meta, dict):
        mismatches.append("source.snapshot.meta: missing")
    else:
        for key, expected in (
            ("window_start", window_start.isoformat()),
            ("calendar_start", calendar_start.isoformat()),
            ("data_cutoff", as_of.isoformat()),
        ):
            if str(snapshot_meta.get(key) or "") != expected:
                mismatches.append(
                    f"source.snapshot.meta.{key}: found {snapshot_meta.get(key)!r}, expected {expected!r}"
                )
        binding_raw = snapshot_meta.get("natural_source_binding")
        binding_payload: dict[str, Any] | None = None
        if not isinstance(binding_raw, str) or not binding_raw.strip():
            mismatches.append("source binding: missing from snapshot metadata")
        else:
            try:
                parsed_binding = json.loads(binding_raw)
            except ValueError as exc:
                mismatches.append(f"source binding: unreadable: {exc}")
            else:
                if not isinstance(parsed_binding, dict):
                    mismatches.append("source binding: not an object")
                else:
                    binding_payload = parsed_binding
                    if snapshot_meta.get("natural_source_binding_sha256") != _canonical_sha256(parsed_binding):
                        mismatches.append("source binding: checksum mismatch")
                    requested_code_version = _normalize_code_version(code_version)
                    mismatches.extend(
                        _binding_mismatches(
                            parsed_binding,
                            as_of=as_of,
                            window_start=window_start,
                            calendar_start=calendar_start,
                            targets=targets,
                            code_version=requested_code_version,
                            dataset_name=dataset_name,
                            open_dates=open_dates,
                            bars_by_code=bars_by_code,
                            macro=macro,
                        )
                    )
    if mismatches:
        raise NaturalBuildError("existing natural frozen dataset parameters mismatch: " + "; ".join(mismatches))
    events = int(((manifest.get("tables") or {}).get("events") or {}).get("rows") or 0)
    source_dir = path.parent.parent / "sources" / as_of.isoformat()
    if source_dir.is_dir():
        source_meta = _read_source_meta(source_dir)
        _validate_source_meta(source_meta, as_of=as_of, window_start=window_start, calendar_start=calendar_start)
        try:
            source_binding = _load_source_binding(source_dir)
        except NaturalBuildError as exc:
            raise NaturalBuildError(f"existing natural frozen dataset parameters mismatch: {exc}") from exc
        if binding_payload is not None and source_binding.get("payload") != binding_payload:
            raise NaturalBuildError(
                "existing natural frozen dataset parameters mismatch: source bundle binding differs from manifest"
            )
        source_events = _source_events_count(source_dir, source_meta)
        if source_events != events:
            raise NaturalBuildError(
                "existing natural frozen dataset parameters mismatch: source event count "
                f"{source_events} differs from frozen manifest {events}"
            )
        events = source_events
    return {
        "ok": True,
        "reused": True,
        "dataset_id": manifest["dataset_id"],
        "content_sha256": manifest["content_sha256"],
        "manifest_sha256": report["manifest_sha256"],
        "path": str(path),
        "as_of": as_of.isoformat(),
        "window_start": window_start.isoformat(),
        "tables": {name: info["rows"] for name, info in manifest["tables"].items()},
        "events": events,
        "warnings": [item["code"] for item in manifest["checks"]["warnings"]],
    }


def run_daily_freeze(
    *,
    as_of: dt.date,
    root: Path | str,
    open_dates: Sequence[dt.date],
    bars_by_code: Mapping[str, tuple[Mapping[dt.date, BarValues], Mapping[dt.date, BarValues]]],
    macro: Mapping[str, MacroSeries],
    window_start: dt.date = DEFAULT_WINDOW_START,
    calendar_start: dt.date = DEFAULT_CALENDAR_START,
    targets: Sequence[Target] = TARGETS,
    code_version: Mapping[str, Any] | None = None,
    dataset_name: str = "natural",
) -> dict[str, Any]:
    """Write the immutable source bundle and frozen dataset for ``as_of``."""

    root = Path(root)
    if (
        not isinstance(as_of, dt.date)
        or not isinstance(window_start, dt.date)
        or not isinstance(calendar_start, dt.date)
    ):
        raise NaturalBuildError("as_of, window_start and calendar_start must be dates")
    if calendar_start > window_start or window_start > as_of:
        raise NaturalBuildError("require calendar_start <= window_start <= as_of")
    with _freeze_lock(root, as_of):
        return _run_daily_freeze_locked(
            as_of=as_of,
            root=root,
            open_dates=open_dates,
            bars_by_code=bars_by_code,
            macro=macro,
            window_start=window_start,
            calendar_start=calendar_start,
            targets=targets,
            code_version=code_version,
            dataset_name=dataset_name,
        )


def _run_daily_freeze_locked(
    *,
    as_of: dt.date,
    root: Path,
    open_dates: Sequence[dt.date],
    bars_by_code: Mapping[str, tuple[Mapping[dt.date, BarValues], Mapping[dt.date, BarValues]]],
    macro: Mapping[str, MacroSeries],
    window_start: dt.date,
    calendar_start: dt.date,
    targets: Sequence[Target],
    code_version: Mapping[str, Any] | None,
    dataset_name: str,
) -> dict[str, Any]:
    effective_code_version = _normalize_code_version(code_version)
    dataset_dir = root / "datasets" / as_of.isoformat()
    if dataset_dir.exists() or dataset_dir.is_symlink():
        return _dataset_summary(
            dataset_dir,
            as_of=as_of,
            window_start=window_start,
            calendar_start=calendar_start,
            targets=targets,
            code_version=effective_code_version,
            dataset_name=dataset_name,
            open_dates=None if not open_dates else open_dates,
            bars_by_code=bars_by_code or None,
            macro=macro or None,
        )

    open_set = {day for day in open_dates if calendar_start <= day <= as_of}
    if as_of not in open_set:
        raise NaturalBuildError(f"{as_of.isoformat()} is not an explicit open calendar date")
    decision_dates = [day for day in sorted(open_set) if day >= window_start]

    source_dir = root / "sources" / as_of.isoformat()
    source_dir.parent.mkdir(parents=True, exist_ok=True)
    dataset_dir.parent.mkdir(parents=True, exist_ok=True)
    events_count = 0
    if source_dir.exists() or source_dir.is_symlink():
        if not (source_dir / "etf_master.sqlite").is_file() or not (source_dir / "weekly_macd_events.csv").is_file():
            raise NaturalBuildError(f"existing natural source bundle is incomplete: {source_dir}")
        source_meta = _read_source_meta(source_dir)
        _validate_source_meta(source_meta, as_of=as_of, window_start=window_start, calendar_start=calendar_start)
        try:
            source_binding = _load_source_binding(source_dir)
        except NaturalBuildError as exc:
            raise NaturalBuildError(f"existing natural source bundle parameters mismatch: {exc}") from exc
        binding_payload = source_binding["payload"]
        mismatches = _binding_mismatches(
            binding_payload,
            as_of=as_of,
            window_start=window_start,
            calendar_start=calendar_start,
            targets=targets,
            code_version=effective_code_version,
            dataset_name=dataset_name,
            open_dates=sorted(open_set),
            bars_by_code=bars_by_code or None,
            macro=macro or None,
        )
        try:
            meta_binding_payload = json.loads(str(source_meta.get("natural_source_binding") or ""))
        except ValueError:
            meta_binding_payload = None
        if meta_binding_payload != binding_payload:
            mismatches.append("source binding: snapshot metadata differs from binding.json")
        if source_meta.get("natural_source_binding_sha256") != _canonical_sha256(binding_payload):
            mismatches.append("source binding: snapshot metadata checksum mismatch")
        if mismatches:
            raise NaturalBuildError("existing natural source bundle parameters mismatch: " + "; ".join(mismatches))
        stored_code_version = binding_payload.get("code_version")
        if not isinstance(stored_code_version, dict):
            raise NaturalBuildError("existing natural source bundle parameters mismatch: code_version missing")
        # Rebuild with the originally bound code_version/trigger identity: a
        # credential-less source bundle can never acquire a fresh timer identity.
        effective_code_version = stored_code_version
        events_count = _source_events_count(source_dir, source_meta)
    else:
        temporary = source_dir.parent / f".{source_dir.name}.tmp-{uuid.uuid4().hex}"
        try:
            temporary.mkdir()
            macro_dir = temporary / "macro"
            macro_dir.mkdir()
            macro_meta: dict[str, str] = {}
            for name, series in sorted(macro.items()):
                macro_path = macro_dir / f"{name}.csv"
                _write_macro(macro_path, series)
                macro_meta[f"macro_{name}_sha256"] = sha256_file(macro_path)
            risk_by_date = build_risk_days(decision_dates, macro)
            adjusted_bars = {code: effective_bars(pair[0], pair[1]) for code, pair in bars_by_code.items()}
            events = generate_weekly_events(adjusted_bars, decision_dates, risk_by_date, targets=targets)
            events_count = len(events)
            events_path = temporary / "weekly_macd_events.csv"
            _write_weekly_events(events_path, events)
            binding_payload = _source_binding_payload(
                as_of=as_of,
                window_start=window_start,
                calendar_start=calendar_start,
                open_dates=sorted(open_set),
                targets=targets,
                bars_by_code=bars_by_code,
                macro=macro,
                code_version=effective_code_version,
                dataset_name=dataset_name,
            )
            meta = {
                "snapshot_id": f"natural-etf-{as_of.isoformat()}",
                "build_version": NATURAL_BUILD_VERSION,
                "window_start": window_start.isoformat(),
                "calendar_start": calendar_start.isoformat(),
                "data_cutoff": as_of.isoformat(),
                "bar_source": TENCENT_RAW_URL,
                "adjust_source": TENCENT_QFQ_URL,
                "macro_source": FRED_URL,
                "macro_series": json.dumps(FRED_SERIES, sort_keys=True),
                "oil_proxy": "prior_close",
                "events_count": str(len(events)),
                "decision_days": str(len(decision_dates)),
                "natural_source_binding": _canonical_json(binding_payload),
                "natural_source_binding_sha256": _canonical_sha256(binding_payload),
                **macro_meta,
            }
            snapshot_path = temporary / "etf_master.sqlite"
            _write_snapshot(
                snapshot_path,
                as_of=as_of,
                window_start=window_start,
                calendar_start=calendar_start,
                open_dates=open_set,
                bars_by_code=bars_by_code,
                targets=targets,
                meta=meta,
            )
            source_files: dict[str, dict[str, Any]] = {
                "etf_master.sqlite": {
                    "sha256": sha256_file(snapshot_path),
                    "bytes": snapshot_path.stat().st_size,
                },
                "weekly_macd_events.csv": {
                    "sha256": sha256_file(events_path),
                    "bytes": events_path.stat().st_size,
                },
            }
            for name in sorted(macro):
                relative = f"macro/{name}.csv"
                macro_path = temporary / relative
                source_files[relative] = {"sha256": sha256_file(macro_path), "bytes": macro_path.stat().st_size}
            binding_doc = {
                "format": SOURCE_BINDING_FORMAT,
                "schema_version": SOURCE_BINDING_SCHEMA_VERSION,
                "binding_sha256": _binding_document_digest(binding_payload, source_files),
                "payload": binding_payload,
                "files": source_files,
            }
            (temporary / SOURCE_BINDING_FILE).write_text(
                json.dumps(binding_doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n",
                encoding="utf-8",
            )
            _make_readonly(temporary)
            os.rename(temporary, source_dir)
        except Exception:
            _cleanup(temporary)
            raise

    try:
        dataset = build_frozen_dataset(
            snapshot=source_dir / "etf_master.sqlite",
            weekly_events=source_dir / "weekly_macd_events.csv",
            daily_events=None,
            calendar_file=None,
            out_dir=dataset_dir,
            research_start=window_start,
            research_end=as_of,
            dataset_name=dataset_name,
            code_version=effective_code_version,
        )
    except Exception as exc:
        if isinstance(exc, NaturalBuildError):
            raise
        raise NaturalBuildError(f"frozen dataset build failed: {type(exc).__name__}: {exc}") from exc
    manifest = dataset.manifest
    return {
        "ok": True,
        "reused": False,
        "dataset_id": manifest["dataset_id"],
        "content_sha256": manifest["content_sha256"],
        "manifest_sha256": dataset.manifest_sha256,
        "path": str(dataset.path),
        "source_path": str(source_dir),
        "as_of": as_of.isoformat(),
        "window_start": window_start.isoformat(),
        "tables": {name: info["rows"] for name, info in manifest["tables"].items()},
        "events": events_count,
        "warnings": [item["code"] for item in manifest["checks"]["warnings"]],
    }
