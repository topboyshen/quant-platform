"""On-demand, public ETF snapshots for display only. No holdings or user input in the request."""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from http.client import HTTPException
from threading import Lock
from time import monotonic
from typing import Any

from qp.market.http import FetchError, fetch
from qp.market.kline import exchange_prefixed_code
from qp.market.sources import TENCENT_QUOTE
from qp.signals.chain_base import CST
from qp.signals.universe import TARGETS

_QUOTES = {exchange_prefixed_code(target.code): target.code for target in TARGETS}
_URL = TENCENT_QUOTE + ",".join(_QUOTES)
_NUMBER = re.compile(r"[0-9]{1,8}(?:\.[0-9]{1,4})?")
_CACHE_SECONDS = 15
_MAX_AGE = dt.timedelta(seconds=120)
_LOCK = Lock()
Batch = dict[str, dict[str, Any]]
_cache: tuple[float, dt.datetime, Batch] | None = None


def _session(at: dt.datetime) -> str | None:
    if dt.time(9, 30) <= at.time() < dt.time(11, 30):
        return "am"
    if dt.time(13) <= at.time() < dt.time(15):
        return "pm"
    return None


def _fresh(at: dt.datetime, now: dt.datetime) -> bool:
    return dt.timedelta(0) <= now - at <= _MAX_AGE and _session(at) == _session(now)


def _parse(symbol: str, record: str, now: dt.datetime) -> dict[str, Any] | None:
    # The ETF feed includes the exchange both in the assignment and in field 0.
    # Require an active, traded CNY ETF and coherent prices. Never use a prior
    # close, auction indication or a zero-volume row as a current trade.
    if not re.fullmatch(r'"[^"\r\n]*"', record):
        return None
    f = record[1:-1].split("~")
    if (
        len(f) < 83
        or f[0] != ("1" if symbol.startswith("sh") else "51")
        or not f[1].strip()
        or "停牌" in record
        or f[2] != _QUOTES[symbol]
        or f[60].strip() != "A"
        or f[61] != "ETF"
        or f[82] != "CNY"
        or not re.fullmatch(r"[0-9]{14}", f[30])
        or not re.fullmatch(r"[1-9][0-9]{0,15}", f[36])
        or f[6] != f[36]
    ):
        return None
    try:
        at = dt.datetime.strptime(f[30], "%Y%m%d%H%M%S").replace(tzinfo=CST)
    except ValueError:
        return None
    fields = (f[3], f[4], f[5], f[33], f[34], f[47], f[48])
    if not _fresh(at, now) or not all(_NUMBER.fullmatch(value) for value in fields):
        return None
    price, previous, opening, high, low, upper, lower = map(Decimal, fields)
    if not (
        0 < lower <= low <= min(opening, price) and max(opening, price) <= high <= upper and lower <= previous <= upper
    ):
        return None
    return {"price": price, "previous_close": previous, "at": at}


def _fetch_batch(now: dt.datetime) -> Batch:
    try:
        response = fetch(_URL, headers={"Referer": "https://gu.qq.com/"}, timeout=3, max_bytes=128_000)
        if response.status != 200:
            return {}
        text = response.body.decode("gbk")
    except (FetchError, OSError, HTTPException, UnicodeDecodeError):
        return {}
    seen: set[str] = set()
    result: Batch = {}
    for line in text.split(";"):
        name, _, record = line.strip().partition("=")
        symbol = name.removeprefix("v_")
        if not name.startswith("v_") or symbol not in _QUOTES:
            continue
        code = _QUOTES[symbol]
        if code in seen:
            result.pop(code, None)
            continue
        seen.add(code)
        quote = _parse(symbol, record, now)
        if quote is not None:
            result[code] = quote
    return result


def read_etf_quotes(*, now: dt.datetime) -> Batch:
    """Caller verifies the exchange calendar. Failures and partial batches share the short rate limit."""
    if now.utcoffset() is None:
        raise ValueError("quote cutoff must be timezone-aware")
    now = now.astimezone(CST)
    if now.weekday() >= 5 or not _session(now):
        return {}
    global _cache
    with _LOCK:
        # One snapshot, including errors, per refresh interval. Never merge
        # an incomplete response with previous rows or renew their timestamps.
        if _cache is None or monotonic() >= _cache[0]:
            batch = _fetch_batch(now)
            _cache = (monotonic() + _CACHE_SECONDS, now, batch)
        _, fetched, cached = _cache
        if now < fetched or fetched.date() != now.date() or _session(fetched) != _session(now):
            return {}
        return {code: row.copy() for code, row in cached.items() if _fresh(row["at"], now)}
