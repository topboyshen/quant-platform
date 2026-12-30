#!/usr/bin/env python3
"""Host-side exact-date four-index close probe (no Docker dependency).

The legacy probe ran inside ``radar-quantdinger-backend``.  That container is
gone, so the cache updater can no longer reach it.  This host probe uses the
same Sina daily endpoint as the qp scorer fallback and returns the existing
``INDEX_CLOSE_JSON=`` contract.
"""
from __future__ import annotations

import json
import math
import re
import sys
import urllib.request
from datetime import date
from typing import Iterable

REQUIRED_SYMBOLS = ("sh000001", "sh000300", "sz399001", "sz399006")
OUTPUT_PREFIX = "INDEX_CLOSE_JSON="
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36"


def _positive_close(value: object) -> float:
    # Validate the provider's JSON type before conversion: float(True) is 1.0.
    error = "close must be finite and positive at four decimal places"
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(error)
    if isinstance(value, str) and not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        raise ValueError(error)
    try:
        close = round(float(value), 4)
    except (OverflowError, ValueError) as exc:
        raise ValueError(error) from exc
    if not math.isfinite(close) or close <= 0:
        raise ValueError(error)
    return close


def _fetch_rows(symbol: str) -> list[dict]:
    url = (f"https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_{symbol}="
           f"/CN_MarketDataService.getKLineData?symbol={symbol}&scale=240&ma=no&datalen=10")
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(request, timeout=15) as response:
        raw = response.read().decode()
    start, end = raw.find("(["), raw.rfind("])")
    if start < 0 or end < 0 or end <= start:
        raise RuntimeError(f"{symbol}: Sina JSONP envelope missing")
    rows = json.loads(raw[start + 1:end + 1])
    if not isinstance(rows, list):
        raise RuntimeError(f"{symbol}: Sina result is not a list")
    return [row for row in rows if isinstance(row, dict)]


def _exact_close(symbol: str, expected_as_of: str,
                 rows: Iterable[dict] | None = None) -> dict:
    for row in rows if rows is not None else _fetch_rows(symbol):
        if row.get("day") != expected_as_of:
            continue
        return {"symbol": symbol, "close": _positive_close(row.get("close")),
                "trade_date": expected_as_of, "source": "sina"}
    raise RuntimeError(f"{symbol}: {expected_as_of} Sina close unavailable")


def collect_closes(expected_as_of: str, *,
                   fetch_rows=None) -> dict:
    target = date.fromisoformat(expected_as_of)
    if target.isoformat() != expected_as_of:
        raise ValueError("expected_as_of must be canonical ISO date")
    closes = [_exact_close(symbol, expected_as_of,
                           fetch_rows(symbol) if fetch_rows else None)
              for symbol in REQUIRED_SYMBOLS]
    return {"expected_as_of": expected_as_of, "source": "sina", "closes": closes}


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        raise SystemExit("usage: index_close_host_probe.py YYYY-MM-DD")
    payload = collect_closes(args[0])
    sys.stdout.write(OUTPUT_PREFIX + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
