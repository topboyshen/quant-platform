#!/usr/bin/env python3
"""Build a 40/40 Yahoo adjusted-close basis for a cross-provider check.

Eastmoney qfq is IP-blocked from this host (2026-12-10), so this is NOT an
Eastmoney qfq completion. It fetches Yahoo's `adjclose` for all 40 ETFs and
scales the raw open/high/low by the same daily factor, producing a consistent
adjusted OHLC series. The frozen v1 engine can then replay it with `--basis qfq`
(the engine only cares that the directory contains 40 qfq-format CSVs).
"""

from __future__ import annotations

import csv
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import replay as R  # noqa: E402

DEFAULT_OUT = "/home/quant/quant-runs/phase2-longhistory-20261209/inputs-yahoo"
UA = R.UA


def yahoo_symbol(code: str) -> str:
    return code + (".SS" if code[0] in ("5", "6") else ".SZ")


def fetch_one(code: str, out_path: Path) -> int:
    symbol = yahoo_symbol(code)
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        f"{urllib.parse.quote(symbol)}?interval=1d&range=15y&events=div%2Csplits"
    )
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))
    result = payload["chart"]["result"][0]
    timestamps = result.get("timestamp") or []
    quote = (result.get("indicators") or {}).get("quote") or [{}]
    quote = quote[0]
    adjclose = ((result.get("indicators") or {}).get("adjclose") or [{}])[0].get("adjclose") or []
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    volumes = quote.get("volume") or []

    rows = []
    for index, stamp in enumerate(timestamps):
        close = closes[index] if index < len(closes) else None
        adjusted = adjclose[index] if index < len(adjclose) else None
        if close is None or adjusted is None or close <= 0:
            continue
        factor = float(adjusted) / float(close)
        open_ = opens[index] if index < len(opens) else None
        high = highs[index] if index < len(highs) else None
        low = lows[index] if index < len(lows) else None
        volume = volumes[index] if index < len(volumes) else None
        day = R.dt.datetime.fromtimestamp(int(stamp), R.dt.timezone.utc).date()
        rows.append(
            (
                day.isoformat(),
                float(open_) * factor if open_ is not None else float(adjusted),
                float(high) * factor if high is not None else float(adjusted),
                float(low) * factor if low is not None else float(adjusted),
                float(adjusted),
                float(volume) if volume is not None else 0.0,
            )
        )
    rows.sort()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "open", "high", "low", "close", "volume"])
        writer.writerows(rows)
    return len(rows)


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_OUT)
    cache = out
    source = Path(R.DEFAULT_CACHE)
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "macro").mkdir(exist_ok=True)
    (cache / "bars_qfq").mkdir(exist_ok=True)

    for path in (source / "macro").glob("*.csv"):
        target = cache / "macro" / path.name
        if not target.exists():
            target.write_bytes(path.read_bytes())
    calendar = source / "calendar_qp.csv"
    if calendar.exists():
        (cache / "calendar_qp.csv").write_bytes(calendar.read_bytes())

    failures = []
    for target in R.TARGETS:
        path = cache / "bars_qfq" / f"{target.code}.csv"
        if path.exists():
            continue
        try:
            rows = fetch_one(target.code, path)
            R.log(f"yahoo {target.code} {yahoo_symbol(target.code)}: {rows} rows")
        except Exception as exc:
            failures.append(f"{target.code}:{exc}")
            R.log(f"yahoo {target.code}: FAILED {exc}")
        time.sleep(0.35)

    manifest = R.build_manifest(cache, Path(R.DEFAULT_SNAPSHOT), R.parse_date(R.DEFAULT_START), R.parse_date(R.DEFAULT_END))
    R.log(f"manifest: {len(manifest['files'])} files -> {cache / 'manifest.json'}")
    if failures:
        R.log(f"failures: {failures}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
