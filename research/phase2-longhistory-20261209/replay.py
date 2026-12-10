#!/usr/bin/env python3
"""Phase-2 Track A/B long-history replay engine (READ-ONLY research).

Status: PREP. The full-history run is gated on explicit user authorization; see
``PROTOCOL.md``. This script reuses the frozen production rule functions instead of
reimplementing them:

- ``qp.signals.indicators.weekly_golden_cross``
- ``qp.signals.risk.gate_action``
- ``qp.signals.macro.evaluate_risk``

Subcommands
-----------
fetch      Download macro histories (Yahoo + FRED) and Eastmoney qfq/raw ETF histories.
validate   Reproduce M4 production fixtures and check macro alignment.
run        Replay the frozen v1 rules over a date window and write evidence tables.
selftest   Offline checks of helpers and the snapshot anchor.

All writes go to ``--cache`` / ``--out``; the snapshot is opened read-only.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import datetime as dt
import hashlib
import json
import math
import sqlite3
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND = REPO_ROOT / "app" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from qp.signals.indicators import (  # noqa: E402
    MIN_WEEKLY_BARS,
    Bar,
    weekly_bars,
    weekly_golden_cross,
)
from qp.signals.macro import (  # noqa: E402
    CRUDE_OIL_BLOCK,
    US10Y_BLOCK,
    VIX_CRITICAL,
    evaluate_risk,
)
from qp.signals.risk import gate_action  # noqa: E402
from qp.signals.universe import (  # noqa: E402
    DAILY_BREAKOUT_ENABLED,
    TARGETS,
    WEEKLY_MACD_ENABLED,
)

WINDOW_BARS = 280
SENSITIVITY_WINDOWS = (250, 320)
DEFAULT_START = "2020-01-02"
DEFAULT_END = "2026-11-13"
DEFAULT_SNAPSHOT = "/home/quant/quant-runs/etf-training-20261124/inputs/etf_master.sqlite"
DEFAULT_CACHE = "/home/quant/quant-runs/phase2-longhistory-20261209/inputs"
SNAPSHOT_SHA256 = "2a6071dccb5d6b7a0c1fe7c267e2dd5a77bbbb5e20f7a6ad94286e496aad6121"
BENCHMARK_CODE = "510300"
CST = dt.timezone(dt.timedelta(hours=8))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"

YAHOO_SYMBOLS = {"vix": "^VIX", "us_10y": "^TNX", "crude_oil": "CL=F"}
FRED_SERIES = {"vix": "VIXCLS", "us_10y": "DGS10", "crude_oil": "DCOILWTICO"}
EASTMONEY_URL = "http://push2his.eastmoney.com/api/qt/stock/kline/get"
EASTMONEY_FIELDS1 = "f1,f2,f3,f4,f5,f6"
EASTMONEY_FIELDS2 = "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"


# --------------------------------------------------------------------------- small helpers
def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_date(text: str) -> dt.date:
    return dt.date.fromisoformat(str(text)[:10])


def decision_epoch(day: dt.date) -> float:
    return dt.datetime.combine(day, dt.time(15, 30), tzinfo=CST).timestamp()


def git_head(repo: Path) -> str:
    try:
        result = subprocess.run(
            ["git", "-c", "safe.directory=*", "-C", str(repo), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout.strip()
    except Exception:
        return ""


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def write_csv(path: Path, rows: list[dict], columns: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def http_bytes(
    url: str,
    timeout: int = 30,
    attempts: int = 3,
    headers: dict[str, str] | None = None,
) -> bytes:
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            request = urllib.request.Request(url, headers=headers or {"User-Agent": UA})
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(request, timeout=timeout) as response:
                return response.read()
        except Exception as exc:  # network is the only expected failure here
            last_error = exc
            if attempt < attempts:
                time.sleep(2.0 * attempt)
    raise RuntimeError(f"fetch failed: {url}: {last_error}") from last_error


def curl_bytes(url: str, timeout: int = 60) -> bytes:
    """Use curl for hosts that hang Python's urllib from this WSL host.

    On 2026-12-09 ``fred.stlouisfed.org`` timed out for urllib (both the plain
    and no-proxy opener paths) while ``curl`` returned the same CSV in ~1.3 s.
    This is a transport workaround only; the parsed rows are identical.
    """
    # FRED hangs for a Chrome-like UA from this host (tested 2026-12-09); curl's
    # default UA and HTTP/1.1 both return the CSV in ~1.2 s.
    result = subprocess.run(
        ["curl", "--http1.1", "--silent", "--show-error", "--max-time", str(timeout), url],
        check=True,
        capture_output=True,
    )
    return result.stdout


# --------------------------------------------------------------------------- fetch
def fetch_yahoo_daily(symbol: str, out_path: Path) -> int:
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        f"{urllib.parse.quote(symbol, safe='')}?interval=1d&range=15y"
    )
    payload = json.loads(http_bytes(url).decode("utf-8"))
    result = payload["chart"]["result"][0]
    timestamps = result.get("timestamp") or []
    quote = (result.get("indicators") or {}).get("quote") or [{}]
    quote = quote[0]
    opens = quote.get("open") or []
    closes = quote.get("close") or []
    rows: list[tuple[str, float | None, float | None]] = []
    for index, stamp in enumerate(timestamps):
        close = closes[index] if index < len(closes) else None
        if close is None:
            continue
        day = dt.datetime.fromtimestamp(int(stamp), dt.timezone.utc).date()
        open_ = opens[index] if index < len(opens) else None
        rows.append((day.isoformat(), open_, float(close)))
    rows.sort()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "open", "close"])
        for row in rows:
            writer.writerow([row[0], "" if row[1] is None else f"{row[1]:.6f}", f"{row[2]:.6f}"])
    return len(rows)


def fetch_fred(series_id: str, out_path: Path) -> int:
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={urllib.parse.quote(series_id)}&cosd=2019-01-01"
    text = curl_bytes(url).decode("utf-8")
    reader = csv.DictReader(text.splitlines())
    rows: list[tuple[str, float]] = []
    for row in reader:
        day = str(row.get("observation_date") or "").strip()
        value = str(row.get(series_id) or "").strip()
        if not day or not value or value == ".":
            continue
        rows.append((day, float(value)))
    rows.sort()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "close"])
        writer.writerows(rows)
    return len(rows)


def eastmoney_secid(code: str) -> str:
    return f"1.{code}" if code[0] in ("5", "6") else f"0.{code}"


def fetch_eastmoney_history(code: str, fqt: int, out_path: Path) -> int:
    # Keep the comma-separated field lists literal; Eastmoney closes the connection on
    # some encoded variants. A Referer is required by the same endpoint in qp itself.
    url = (
        f"{EASTMONEY_URL}?secid={eastmoney_secid(code)}"
        f"&fields1={EASTMONEY_FIELDS1}&fields2={EASTMONEY_FIELDS2}"
        f"&klt=101&fqt={fqt}&end=20500101&lmt=10000"
    )
    payload = json.loads(
        http_bytes(
            url,
            attempts=4,
            headers={"User-Agent": UA, "Referer": "http://quote.eastmoney.com/"},
        ).decode("utf-8")
    )
    klines = (payload.get("data") or {}).get("klines") or []
    if len(klines) < MIN_WEEKLY_BARS * 5:
        raise RuntimeError(f"eastmoney {code} fqt={fqt}: insufficient rows ({len(klines)})")
    rows: list[tuple[str, float, float, float, float, float]] = []
    for line in klines:
        parts = str(line).split(",")
        if len(parts) < 6:
            continue
        day, open_, close, high, low, volume = parts[0], parts[1], parts[2], parts[3], parts[4], parts[5]
        rows.append((day, float(open_), float(high), float(low), float(close), float(volume)))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "open", "high", "low", "close", "volume"])
        writer.writerows(rows)
    return len(rows)


def export_calendar(snapshot_path: Path, out_path: Path, start: dt.date, end: dt.date) -> int:
    connection = sqlite3.connect(f"file:{snapshot_path}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "select date from calendar where is_open=1 and date between ? and ? order by date",
            (start.isoformat(), end.isoformat()),
        ).fetchall()
    finally:
        connection.close()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date"])
        writer.writerows(rows)
    return len(rows)


def build_manifest(
    cache: Path,
    snapshot_path: Path,
    start: dt.date,
    end: dt.date,
    eastmoney_failures: list[str] | None = None,
) -> dict:
    files = {}
    for path in sorted(cache.rglob("*")):
        if path.is_file() and path.name != "manifest.json":
            files[str(path.relative_to(cache))] = {
                "bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            }
    manifest = {
        "created_at": dt.datetime.now(CST).isoformat(timespec="seconds"),
        "repo_head": git_head(REPO_ROOT),
        "snapshot_path": str(snapshot_path),
        "snapshot_sha256": sha256_file(snapshot_path) if snapshot_path.exists() else "",
        "expected_snapshot_sha256": SNAPSHOT_SHA256,
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "eastmoney_failures": eastmoney_failures or [],
        "eastmoney_codes_qfq": len(list((cache / "bars_qfq").glob("*.csv"))),
        "eastmoney_codes_raw": len(list((cache / "bars_raw").glob("*.csv"))),
        "files": files,
    }
    write_json(cache / "manifest.json", manifest)
    return manifest


def cmd_fetch(args) -> int:
    cache = Path(args.cache)
    snapshot = Path(args.snapshot)
    start = parse_date(args.start)
    end = parse_date(args.end)
    cache.mkdir(parents=True, exist_ok=True)

    for field, symbol in YAHOO_SYMBOLS.items():
        out = cache / "macro" / f"yahoo_{field}.csv"
        if out.exists() and not args.force:
            log(f"skip existing {out}")
            continue
        rows = fetch_yahoo_daily(symbol, out)
        log(f"yahoo {symbol}: {rows} rows -> {out}")
        time.sleep(0.4)

    for field, series_id in FRED_SERIES.items():
        out = cache / "macro" / f"fred_{field}.csv"
        if out.exists() and not args.force:
            log(f"skip existing {out}")
            continue
        rows = fetch_fred(series_id, out)
        log(f"fred {series_id}: {rows} rows -> {out}")
        time.sleep(0.4)

    failed: list[str] = []
    if not args.skip_eastmoney:
        codes = [target.code for target in TARGETS]
        if args.codes:
            wanted = {item.strip() for item in args.codes.split(",") if item.strip()}
            codes = [code for code in codes if code in wanted]
        for code in codes:
            for fqt, folder in ((1, "bars_qfq"), (0, "bars_raw")):
                out = cache / folder / f"{code}.csv"
                if out.exists() and not args.force:
                    continue
                try:
                    rows = fetch_eastmoney_history(code, fqt, out)
                    log(f"eastmoney {code} fqt={fqt}: {rows} rows")
                except Exception as exc:
                    failed.append(f"{code}:fqt={fqt}:{exc}")
                    log(f"eastmoney {code} fqt={fqt}: FAILED ({exc}); continue")
                time.sleep(0.8)

    rows = export_calendar(snapshot, cache / "calendar_qp.csv", start, end)
    log(f"calendar: {rows} open days -> {cache / 'calendar_qp.csv'}")
    manifest = build_manifest(cache, snapshot, start, end, failed)
    log(f"manifest: {len(manifest['files'])} files, snapshot_sha256={manifest['snapshot_sha256']}")
    if failed:
        log(f"eastmoney failures ({len(failed)}); rerun `fetch` later to resume the cross-check sample")
        for item in failed:
            log(f"  {item}")
        if args.strict:
            return 1
    return 0


# --------------------------------------------------------------------------- data loading
@dataclass
class Bars:
    dates: list[dt.date]
    bars: list[Bar]


@dataclass
class MacroSeries:
    dates: list[dt.date]
    closes: list[float]
    opens: list[float | None]


def load_snapshot_bars(snapshot_path: Path, basis: str) -> dict[str, Bars]:
    if basis == "adj":
        sql = """
            select b.code, b.date,
                   coalesce(a.adj_open, b.open), coalesce(a.adj_high, b.high),
                   coalesce(a.adj_low, b.low), coalesce(a.adj_close, b.close),
                   b.volume
            from bar b
            left join adjust_factor a on a.code = b.code and a.date = b.date
            order by b.code, b.date
        """
    elif basis == "raw":
        sql = "select code, date, open, high, low, close, volume from bar order by code, date"
    else:
        raise ValueError(f"unsupported basis: {basis}")

    connection = sqlite3.connect(f"file:{snapshot_path}?mode=ro", uri=True)
    try:
        rows = connection.execute(sql).fetchall()
    finally:
        connection.close()

    out: dict[str, Bars] = {}
    for code, day, open_, high, low, close, volume in rows:
        series = out.setdefault(code, Bars([], []))
        series.dates.append(parse_date(day))
        series.bars.append(
            Bar(
                date=parse_date(day),
                close=float(close),
                open=float(open_) if open_ is not None else None,
                high=float(high) if high is not None else None,
                low=float(low) if low is not None else None,
                volume=float(volume) if volume is not None else None,
            )
        )
    return out


def load_csv_bars(path: Path) -> Bars:
    dates: list[dt.date] = []
    bars: list[Bar] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            day = parse_date(row["date"])
            dates.append(day)
            bars.append(
                Bar(
                    date=day,
                    close=float(row["close"]),
                    open=float(row["open"]) if row.get("open") else None,
                    high=float(row["high"]) if row.get("high") else None,
                    low=float(row["low"]) if row.get("low") else None,
                    volume=float(row["volume"]) if row.get("volume") else None,
                )
            )
    return Bars(dates, bars)


def load_calendar(path: Path) -> list[dt.date]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return [parse_date(row["date"]) for row in csv.DictReader(handle)]


def load_macro(path: Path) -> MacroSeries:
    dates: list[dt.date] = []
    closes: list[float] = []
    opens: list[float | None] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            value = row.get("close")
            if value in (None, "", "."):
                continue
            dates.append(parse_date(row["date"]))
            closes.append(float(value))
            open_text = row.get("open")
            opens.append(float(open_text) if open_text not in (None, "") else None)
    order = sorted(range(len(dates)), key=lambda index: dates[index])
    return MacroSeries(
        dates=[dates[index] for index in order],
        closes=[closes[index] for index in order],
        opens=[opens[index] for index in order],
    )


def last_before(dates: list[dt.date], day: dt.date) -> int | None:
    index = bisect.bisect_left(dates, day) - 1
    return index if index >= 0 else None


def value_on(dates: list[dt.date], values: list, day: dt.date):
    index = bisect.bisect_left(dates, day)
    if index < len(dates) and dates[index] == day:
        return values[index]
    return None


# --------------------------------------------------------------------------- risk + replay
def build_risk_days(
    decision_dates: list[dt.date],
    macro: dict[str, MacroSeries],
    oil_proxy: str,
) -> dict[dt.date, dict]:
    vix = macro["vix"]
    us10y = macro["us_10y"]
    oil = macro["crude_oil"]
    out: dict[dt.date, dict] = {}
    for day in decision_dates:
        iv = last_before(vix.dates, day)
        iu = last_before(us10y.dates, day)
        io = last_before(oil.dates, day)
        vix_value = vix.closes[iv] if iv is not None else None
        us10y_value = us10y.closes[iu] if iu is not None else None
        oil_prior = oil.closes[io] if io is not None else None
        oil_open = value_on(oil.dates, oil.opens, day)
        oil_value = oil_open if oil_proxy == "day_open" and oil_open is not None else oil_prior
        state = evaluate_risk(
            {"vix": vix_value, "us_10y": us10y_value, "crude_oil": oil_value},
            now=decision_epoch(day),
        )
        ambiguous = (
            oil_prior is not None
            and oil_open is not None
            and (oil_prior > CRUDE_OIL_BLOCK) != (oil_open > CRUDE_OIL_BLOCK)
        )
        out[day] = {
            "date": day,
            "vix": vix_value,
            "vix_date": vix.dates[iv].isoformat() if iv is not None else "",
            "us_10y": us10y_value,
            "us10y_date": us10y.dates[iu].isoformat() if iu is not None else "",
            "crude_oil_prior": oil_prior,
            "crude_prior_date": oil.dates[io].isoformat() if io is not None else "",
            "crude_oil_open": oil_open,
            "crude_oil": oil_value,
            "oil_ambiguous": ambiguous,
            "level": state["level"],
            "missing": ",".join(state.get("missing_fields") or []),
        }
    return out


def replay_window(
    decision_dates: list[dt.date],
    bars_by_code: dict[str, Bars],
    risk_by_date: dict[dt.date, dict],
    window: int = WINDOW_BARS,
) -> tuple[list[dict], Counter]:
    signal_days: list[dict] = []
    stats: Counter = Counter()
    for day in decision_dates:
        risk = risk_by_date[day]
        for target in TARGETS:
            series = bars_by_code.get(target.code)
            if series is None or not series.dates:
                stats["missing_series"] += 1
                continue
            index = bisect.bisect_right(series.dates, day)
            if index == 0:
                stats["not_listed"] += 1
                continue
            if series.dates[index - 1] != day:
                stats["data_failed"] += 1
                continue
            stats["data_ok"] += 1
            window_bars = series.bars[max(0, index - window) : index]
            if len(window_bars) < 65:
                stats["insufficient_bars"] += 1
                continue
            triggered, diag = weekly_golden_cross(window_bars)
            if not triggered:
                stats["no_trigger"] += 1
                continue
            gate = gate_action(risk["level"], target.sector, target.name)
            stats["trigger_allowed" if gate == "allowed" else "trigger_blocked"] += 1
            signal_days.append(
                {
                    "decision_date": day.isoformat(),
                    "code": target.code,
                    "name": target.name,
                    "sector": target.sector,
                    "signal_type": "weekly_macd_golden_cross",
                    "period": "W",
                    "data_date": diag["data_date"],
                    "dif": round(float(diag["dif"]), 6),
                    "dea": round(float(diag["dea"]), 6),
                    "weekly_close": round(float(diag["weekly_close"]), 6),
                    "risk_level": risk["level"],
                    "vix": risk["vix"],
                    "us_10y": risk["us_10y"],
                    "crude_oil": risk["crude_oil"],
                    "oil_ambiguous": risk["oil_ambiguous"],
                    "gate": gate,
                }
            )
    return signal_days, stats


def aggregate_events(signal_days: list[dict]) -> list[dict]:
    events: dict[tuple[str, str], dict] = {}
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

    rows = []
    for key in order:
        event = events[key]
        rows.append(
            {
                **event,
                "levels": "|".join(dict.fromkeys(event["levels"])),
                "gates": "|".join(dict.fromkeys(event["gates"])),
                "allowed_dates": "|".join(event["allowed_dates"]),
            }
        )
    return rows


def build_price_maps(bars_by_code: dict[str, Bars]) -> dict[str, dict[str, dict[dt.date, float]]]:
    maps: dict[str, dict[str, dict[dt.date, float]]] = {}
    for code, series in bars_by_code.items():
        open_map: dict[dt.date, float] = {}
        close_map: dict[dt.date, float] = {}
        for bar in series.bars:
            if bar.open is not None and bar.open > 0:
                open_map[bar.date] = float(bar.open)
            if bar.close is not None and bar.close > 0:
                close_map[bar.date] = float(bar.close)
        maps[code] = {"open": open_map, "close": close_map}
    return maps


def simulate(entry_price: float, exit_price: float, notional: float = 1_000_000.0) -> dict | None:
    buy_price = entry_price * (1 + 0.0005)
    shares = math.floor(notional / buy_price / 100.0) * 100
    if shares <= 0:
        return None
    buy_amount = shares * buy_price
    buy_fee = max(5.0, buy_amount * 0.0003)
    cash = notional - buy_amount - buy_fee
    sell_price = exit_price * (1 - 0.0005)
    sell_amount = shares * sell_price
    sell_fee = max(5.0, sell_amount * 0.0003)
    final = cash + sell_amount - sell_fee
    return {
        "shares": shares,
        "buy_amount": round(buy_amount, 2),
        "buy_fee": round(buy_fee, 2),
        "sell_amount": round(sell_amount, 2),
        "sell_fee": round(sell_fee, 2),
        "net_return": final / notional - 1.0,
    }


def compute_counterfactual(
    events: list[dict],
    calendar: list[dt.date],
    prices: dict[str, dict[str, dict[dt.date, float]]],
) -> list[dict]:
    rows: list[dict] = []
    benchmark = prices.get(BENCHMARK_CODE)
    for event in events:
        if not event["allowed_any"]:
            continue
        first_allowed = min(parse_date(item) for item in event["allowed_dates"].split("|") if item)
        entry_index = bisect.bisect_right(calendar, first_allowed)
        exit_index = entry_index + 19
        row = {
            "code": event["code"],
            "name": event["name"],
            "sector": event["sector"],
            "data_date": event["data_date"],
            "first_allowed_date": first_allowed.isoformat(),
            "entry_date": "",
            "exit_date": "",
            "status": "pending",
            "net_return": "",
            "benchmark_net_return": "",
            "excess_return": "",
            "oil_ambiguous": event["oil_ambiguous"],
        }
        if entry_index >= len(calendar) or exit_index >= len(calendar):
            rows.append(row)
            continue
        entry_date = calendar[entry_index]
        exit_date = calendar[exit_index]
        row["entry_date"] = entry_date.isoformat()
        row["exit_date"] = exit_date.isoformat()
        code_prices = prices.get(event["code"])
        if not code_prices:
            rows.append(row)
            continue
        entry_price = code_prices["open"].get(entry_date)
        exit_price = code_prices["close"].get(exit_date)
        if entry_price is None or exit_price is None:
            row["status"] = "missing_price"
            rows.append(row)
            continue
        result = simulate(entry_price, exit_price)
        if result is None:
            row["status"] = "unfillable"
            rows.append(row)
            continue
        row.update(
            {
                "status": "matured",
                "entry_price": round(entry_price, 6),
                "exit_price": round(exit_price, 6),
                "net_return": round(result["net_return"], 6),
                "shares": result["shares"],
                "buy_amount": result["buy_amount"],
                "buy_fee": result["buy_fee"],
                "sell_amount": result["sell_amount"],
                "sell_fee": result["sell_fee"],
            }
        )
        if benchmark:
            bench_entry = benchmark["open"].get(entry_date)
            bench_exit = benchmark["close"].get(exit_date)
            if bench_entry and bench_exit:
                bench = simulate(bench_entry, bench_exit)
                if bench:
                    row["benchmark_net_return"] = round(bench["net_return"], 6)
                    row["excess_return"] = round(result["net_return"] - bench["net_return"], 6)
        rows.append(row)
    return rows


# --------------------------------------------------------------------------- summary
def year_of(day_text: str) -> int:
    return parse_date(day_text).year


def merge_episodes(dates: list[dt.date], calendar_index: dict[dt.date, int]) -> int:
    if not dates:
        return 0
    ordered = sorted(dates)
    episodes = 1
    previous = ordered[0]
    for current in ordered[1:]:
        gap = calendar_index.get(current, 0) - calendar_index.get(previous, 0)
        if gap >= 20:
            episodes += 1
        previous = current
    return episodes


def summarize(
    *,
    decision_dates: list[dt.date],
    risk_by_date: dict[dt.date, dict],
    signal_days: list[dict],
    events: list[dict],
    counterfactual: list[dict],
    data_stats: Counter,
    first_eligible: dict[str, dt.date | None],
    start: dt.date,
    end: dt.date,
    window: int,
    oil_proxy: str,
) -> dict:
    calendar_index = {day: index for index, day in enumerate(decision_dates)}
    years = list(range(start.year, end.year + 1))
    risk_levels = ["ok", "growth_blocked", "critical", "warning"]
    summary: dict = {
        "window": {"start": start.isoformat(), "end": end.isoformat(), "window_bars": window, "oil_proxy": oil_proxy},
        "decision_days": len(decision_dates),
        "rule_constants": {
            "vix_critical": VIX_CRITICAL,
            "us10y_block": US10Y_BLOCK,
            "crude_oil_block": CRUDE_OIL_BLOCK,
            "weekly_macd_enabled": WEEKLY_MACD_ENABLED,
            "daily_breakout_enabled": DAILY_BREAKOUT_ENABLED,
            "min_weekly_bars": MIN_WEEKLY_BARS,
        },
        "data_quality": {
            "pool_day_slots": len(decision_dates) * len(TARGETS),
            "not_listed": data_stats.get("not_listed", 0),
            "listed_slots": len(decision_dates) * len(TARGETS) - data_stats.get("not_listed", 0),
            "data_ok": data_stats.get("data_ok", 0),
            "data_failed": data_stats.get("data_failed", 0),
            "coverage": round(
                data_stats.get("data_ok", 0)
                / max(1, len(decision_dates) * len(TARGETS) - data_stats.get("not_listed", 0)),
                6,
            ),
            "missing_series": data_stats.get("missing_series", 0),
            "insufficient_bars": data_stats.get("insufficient_bars", 0),
            "macro_missing_days": sum(1 for risk in risk_by_date.values() if risk["missing"]),
            "oil_ambiguous_days": sum(1 for risk in risk_by_date.values() if risk["oil_ambiguous"]),
        },
        "by_year": {},
    }

    for year in years:
        year_days = [day for day in decision_dates if day.year == year]
        if not year_days:
            continue
        level_counts = Counter(risk_by_date[day]["level"] for day in year_days)
        year_events = [event for event in events if year_of(event["first_decision_date"]) == year]
        allowed_events = [event for event in year_events if event["allowed_any"]]
        allowed_first_events = [event for event in year_events if event["allowed_first"]]
        allowed_dates = [parse_date(item) for event in allowed_events for item in event["allowed_dates"].split("|") if item]
        weeks = {(day.isocalendar().year, day.isocalendar().week) for day in allowed_dates}
        episodes = 0
        by_code: dict[str, list[dt.date]] = defaultdict(list)
        for event in allowed_events:
            by_code[event["code"]].append(parse_date(event["first_decision_date"]))
        for code_dates in by_code.values():
            episodes += merge_episodes(code_dates, calendar_index)
        sector_counts = Counter(event["sector"] for event in allowed_events)
        summary["by_year"][str(year)] = {
            "decision_days": len(year_days),
            "risk_days": {level: level_counts.get(level, 0) for level in risk_levels},
            "window_open_days": level_counts.get("ok", 0) + level_counts.get("growth_blocked", 0),
            "events_total": len(year_events),
            "events_allowed_any": len(allowed_events),
            "events_allowed_first": len(allowed_first_events),
            "allowed_weeks": len(weeks),
            "allowed_episodes": episodes,
            "allowed_by_sector": dict(sorted(sector_counts.items())),
            "eligible_codes_at_year_end": sum(
                1
                for eligible in first_eligible.values()
                if eligible is not None and eligible.year <= year
            ),
        }

    total_events = len(events)
    allowed_events = [event for event in events if event["allowed_any"]]
    summary["overall"] = {
        "events_total": total_events,
        "events_allowed_any": len(allowed_events),
        "events_allowed_first": sum(1 for event in events if event["allowed_first"]),
        "events_by_sector": dict(sorted(Counter(event["sector"] for event in events).items())),
        "allowed_by_sector": dict(sorted(Counter(event["sector"] for event in allowed_events).items())),
        "allowed_by_code": dict(sorted(Counter(event["code"] for event in allowed_events).items())),
        "counterfactual_matured": sum(1 for row in counterfactual if row["status"] == "matured"),
        "counterfactual_pending": sum(1 for row in counterfactual if row["status"] != "matured"),
    }
    if allowed_events:
        matured = [row for row in counterfactual if row["status"] == "matured"]
        if matured:
            returns = [float(row["net_return"]) for row in matured]
            summary["overall"]["counterfactual_net_return_mean"] = round(sum(returns) / len(returns), 6)
            summary["overall"]["counterfactual_net_return_median"] = round(sorted(returns)[len(returns) // 2], 6)
    return summary


def build_decomposition(
    events: list[dict],
    first_eligible: dict[str, dt.date | None],
) -> tuple[list[dict], list[dict]]:
    cross_counts: dict[tuple[str, int], dict] = {}
    for event in events:
        year = year_of(event["first_decision_date"])
        key = (event["code"], year)
        row = cross_counts.setdefault(
            key,
            {
                "code": event["code"],
                "name": event["name"],
                "sector": event["sector"],
                "year": year,
                "events": 0,
                "allowed_any": 0,
                "first_event": event["data_date"],
                "last_event": event["data_date"],
            },
        )
        row["events"] += 1
        row["allowed_any"] += 1 if event["allowed_any"] else 0
        row["last_event"] = event["data_date"]
    for code, eligible in first_eligible.items():
        target = next((item for item in TARGETS if item.code == code), None)
        if target is None:
            continue
        for year in range(2020, 2027):
            row = cross_counts.setdefault(
                (code, year),
                {
                    "code": code,
                    "name": target.name,
                    "sector": target.sector,
                    "year": year,
                    "events": 0,
                    "allowed_any": 0,
                    "first_event": "",
                    "last_event": "",
                },
            )
            row["first_eligible"] = eligible.isoformat() if eligible else ""
    clusters: dict[tuple[int, int], dict] = {}
    for event in events:
        day = parse_date(event["first_decision_date"])
        iso = day.isocalendar()
        key = (iso.year, iso.week)
        row = clusters.setdefault(
            key,
            {
                "iso_year": iso.year,
                "iso_week": iso.week,
                "week_start": (day - dt.timedelta(days=day.weekday())).isoformat(),
                "events": 0,
                "allowed_any": 0,
                "codes": set(),
                "sectors": set(),
            },
        )
        row["events"] += 1
        row["allowed_any"] += 1 if event["allowed_any"] else 0
        row["codes"].add(event["code"])
        row["sectors"].add(event["sector"])
    cluster_rows = []
    for key in sorted(clusters):
        row = clusters[key]
        cluster_rows.append(
            {
                **row,
                "codes": "|".join(sorted(row["codes"])),
                "sectors": "|".join(sorted(row["sectors"])),
            }
        )
    return [cross_counts[key] for key in sorted(cross_counts)], cluster_rows


def first_eligible_dates(bars_by_code: dict[str, Bars]) -> dict[str, dt.date | None]:
    out: dict[str, dt.date | None] = {}
    for code, series in bars_by_code.items():
        weekly = weekly_bars(series.bars)
        out[code] = weekly[MIN_WEEKLY_BARS - 1].date if len(weekly) >= MIN_WEEKLY_BARS else None
    return out


# --------------------------------------------------------------------------- report
def render_report(summary: dict, output_path: Path) -> None:
    lines: list[str] = []
    window = summary["window"]
    lines.append("# 阶段二 A/B 长历史回放 · 自动汇总（草稿）\n")
    lines.append(
        f"> 窗口 {window['start']}..{window['end']}，{summary['decision_days']} 个决策日，"
        f"窗口 {window['window_bars']} 根，原油口径 `{window['oil_proxy']}`。"
        "本文件只汇总回放表格，解释性结论需在授权后另行撰写。\n"
    )
    constants = summary["rule_constants"]
    lines.append(
        f"> 冻结常量：VIX>{constants['vix_critical']} critical；US10Y>={constants['us10y_block']} "
        f"或原油>{constants['crude_oil_block']} growth_blocked；周线 MACD="
        f"{constants['weekly_macd_enabled']}；日线放量={constants['daily_breakout_enabled']}。\n"
    )
    quality = summary["data_quality"]
    lines.append("## 数据质量\n")
    lines.append("| 项 | 值 |\n|---|---|")
    for key in (
        "pool_day_slots",
        "not_listed",
        "listed_slots",
        "data_ok",
        "data_failed",
        "coverage",
        "macro_missing_days",
        "oil_ambiguous_days",
    ):
        lines.append(f"| {key} | {quality[key]} |")
    lines.append("")

    lines.append("## 按年\n")
    lines.append(
        "| 年 | 决策日 | ok | growth_blocked | critical | warning | 窗口开 | 事件 | allowed(any) | allowed(first) | allowed 周 | episode | 年末可用标的 |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for year, row in summary["by_year"].items():
        risk = row["risk_days"]
        lines.append(
            f"| {year} | {row['decision_days']} | {risk['ok']} | {risk['growth_blocked']} | "
            f"{risk['critical']} | {risk['warning']} | {row['window_open_days']} | "
            f"{row['events_total']} | {row['events_allowed_any']} | {row['events_allowed_first']} | "
            f"{row['allowed_weeks']} | {row['allowed_episodes']} | {row['eligible_codes_at_year_end']} |"
        )
    lines.append("")

    overall = summary["overall"]
    lines.append("## 合计\n")
    lines.append("| 项 | 值 |\n|---|---:|")
    for key in ("events_total", "events_allowed_any", "events_allowed_first", "counterfactual_matured", "counterfactual_pending"):
        lines.append(f"| {key} | {overall[key]} |")
    lines.append("")
    lines.append("## allowed 事件按板块\n")
    lines.append("| 板块 | 事件数 |\n|---|---:|")
    for sector, count in overall["allowed_by_sector"].items():
        lines.append(f"| {sector} | {count} |")
    lines.append("")
    lines.append("> 本表不构成策略验证，也不计入 `signals.go_live_gate` 的 live 样本。\n")
    output_path.write_text("\n".join(lines), encoding="utf-8")


# --------------------------------------------------------------------------- validate
#: The four post-close M4 EOD fixtures named by PROTOCOL.md §8. The 2026-08/09/10
#: exports are legacy runs (pre-market timing, daily volume breakout enabled, weekly
#: label on the in-progress week), so they are not valid replay targets. Timestamp
#: formats are inconsistent across exports (11-12 drops the ``T...Z`` suffix), which
#: is why this list is explicit rather than inferred.
M4_VALIDATION_DATES = ("2026-11-09", "2026-11-10", "2026-11-11", "2026-11-12")


def m4_fixture_dates(fixture_root: Path) -> list[Path]:
    out = []
    for name in M4_VALIDATION_DATES:
        path = fixture_root / name
        if (path / "trend_signals.json").is_file():
            out.append(path)
    return out


def fixture_signal_details(path: Path) -> dict[tuple[str, str], dict]:
    rows = json.loads((path / "trend_signals.json").read_text(encoding="utf-8"))
    out = {}
    for row in rows:
        if row.get("signal_type") != "weekly_macd_golden_cross":
            continue
        detail = row.get("detail") or {}
        key = (row["code"], str(detail.get("data_date") or row.get("data_date")))
        out[key] = {
            "dif": detail.get("dif"),
            "dea": detail.get("dea"),
            "weekly_close": detail.get("weekly_close"),
        }
    return out


def fixture_signals(path: Path) -> set[tuple[str, str]]:
    return set(fixture_signal_details(path))


def replay_one_date_details(
    snapshot_path: Path, day: dt.date, window: int = WINDOW_BARS
) -> dict[tuple[str, str], dict]:
    bars_by_code = load_snapshot_bars(snapshot_path, "adj")
    hits: dict[tuple[str, str], dict] = {}
    for target in TARGETS:
        series = bars_by_code.get(target.code)
        if series is None:
            continue
        index = bisect.bisect_right(series.dates, day)
        if index == 0 or series.dates[index - 1] != day:
            continue
        window_bars = series.bars[max(0, index - window) : index]
        triggered, diag = weekly_golden_cross(window_bars)
        if triggered:
            hits[(target.code, str(diag["data_date"]))] = {
                "dif": round(float(diag["dif"]), 4),
                "dea": round(float(diag["dea"]), 4),
                "weekly_close": round(float(diag["weekly_close"]), 4),
            }
    return hits


def replay_one_date(snapshot_path: Path, day: dt.date, window: int = WINDOW_BARS) -> set[tuple[str, str]]:
    return set(replay_one_date_details(snapshot_path, day, window))


def cmd_validate(args) -> int:
    cache = Path(args.cache)
    snapshot = Path(args.snapshot)
    fixture_root = REPO_ROOT / "app" / "backend" / "tests" / "fixtures" / "m4"
    results = {"snapshot_sha256": sha256_file(snapshot), "fixtures": [], "macro": []}

    for path in m4_fixture_dates(fixture_root):
        day = parse_date(path.name)
        expected_details = fixture_signal_details(path)
        got_details = replay_one_date_details(snapshot, day, args.window)
        expected = set(expected_details)
        got = set(got_details)
        detail_checks = []
        for key in sorted(expected & got):
            for field in ("dif", "dea", "weekly_close"):
                expected_value = expected_details[key].get(field)
                if expected_value is None:
                    continue
                detail_checks.append(
                    {
                        "key": f"{key[0]}@{key[1]}",
                        "field": field,
                        "expected": expected_value,
                        "replay": got_details[key][field],
                        "abs_diff": abs(float(expected_value) - float(got_details[key][field])),
                    }
                )
        max_diff = max((item["abs_diff"] for item in detail_checks), default=0.0)
        detail_match = max_diff <= 1e-4
        match = expected == got and detail_match
        results["fixtures"].append(
            {
                "date": path.name,
                "expected": sorted(expected),
                "replay": sorted(got),
                "set_match": expected == got,
                "detail_max_abs_diff": max_diff,
                "detail_match": detail_match,
                "match": match,
                "details": detail_checks,
            }
        )
        log(
            f"fixture {path.name}: {'MATCH' if match else 'DIFF'} "
            f"set={expected == got} detail_max_abs_diff={max_diff:.6g} "
            f"expected={sorted(expected)} replay={sorted(got)}"
        )

    macro_paths = {
        "vix": cache / "macro" / "yahoo_vix.csv",
        "us_10y": cache / "macro" / "yahoo_us_10y.csv",
        "crude_oil": cache / "macro" / "yahoo_crude_oil.csv",
    }
    if all(path.exists() for path in macro_paths.values()):
        macro = {name: load_macro(path) for name, path in macro_paths.items()}
        for path in m4_fixture_dates(fixture_root):
            day = parse_date(path.name)
            risk_rows = json.loads((path / "risk_snapshot.json").read_text(encoding="utf-8"))
            if not risk_rows:
                continue
            fixture_values = risk_rows[0].get("values") or {}
            iv = last_before(macro["vix"].dates, day)
            iu = last_before(macro["us_10y"].dates, day)
            io = last_before(macro["crude_oil"].dates, day)
            aligned = {
                "vix": macro["vix"].closes[iv] if iv is not None else None,
                "us_10y": macro["us_10y"].closes[iu] if iu is not None else None,
                "crude_oil": macro["crude_oil"].closes[io] if io is not None else None,
            }
            diffs = {
                name: (
                    abs(float(fixture_values[name]) - float(aligned[name]))
                    if fixture_values.get(name) is not None and aligned.get(name) is not None
                    else None
                )
                for name in ("vix", "us_10y", "crude_oil")
            }
            results["macro"].append({"date": path.name, "fixture": fixture_values, "aligned": aligned, "abs_diff": diffs})
            log(f"macro {path.name}: {diffs}")
    else:
        log("macro cache missing; run `fetch` first to validate macro alignment")

    write_json(cache / "validation.json", results)
    fixtures_ok = all(item["match"] for item in results["fixtures"]) if results["fixtures"] else False
    macro_ok = True
    for item in results["macro"]:
        diffs = item["abs_diff"]
        if diffs.get("vix") is not None and diffs["vix"] > 0.01:
            macro_ok = False
        if diffs.get("us_10y") is not None and diffs["us_10y"] > 0.01:
            macro_ok = False
        if diffs.get("crude_oil") is not None and diffs["crude_oil"] > 1.5:
            macro_ok = False
    log(f"validation: fixtures={'PASS' if fixtures_ok else 'FAIL'} macro={'PASS' if macro_ok else 'FAIL'}")
    return 0 if fixtures_ok and macro_ok else 1


# --------------------------------------------------------------------------- crosscheck
def _signal_keys(signal_days: list[dict]) -> tuple[set[tuple[str, str]], set[tuple[str, str, str]]]:
    events = {(row["code"], row["data_date"]) for row in signal_days}
    days = {(row["decision_date"], row["code"], row["data_date"]) for row in signal_days}
    return events, days


def cmd_crosscheck(args) -> int:
    """Compare snapshot triggers against the Eastmoney qfq/raw sample.

    This is a data-basis sensitivity check for Track B; it does not change the
    primary snapshot-basis replay.
    """
    cache = Path(args.cache)
    snapshot = Path(args.snapshot)
    start = parse_date(args.start)
    end = parse_date(args.end)
    calendar = load_calendar(cache / "calendar_qp.csv")
    decision_dates = [day for day in calendar if start <= day <= end]
    macro = {
        "vix": load_macro(cache / "macro" / "yahoo_vix.csv"),
        "us_10y": load_macro(cache / "macro" / "yahoo_us_10y.csv"),
        "crude_oil": load_macro(cache / "macro" / "yahoo_crude_oil.csv"),
    }
    risk_by_date = build_risk_days(decision_dates, macro, args.oil_proxy)

    qfq_codes = sorted(path.stem for path in (cache / "bars_qfq").glob("*.csv"))
    if not qfq_codes:
        log("no Eastmoney qfq files; run `fetch` first")
        return 2
    snapshot_bars = load_snapshot_bars(snapshot, "adj")
    subset = {code: snapshot_bars[code] for code in qfq_codes if code in snapshot_bars}
    snapshot_signals, _ = replay_window(decision_dates, subset, risk_by_date, args.window)
    eastmoney_bars = {code: load_csv_bars(cache / "bars_qfq" / f"{code}.csv") for code in qfq_codes}
    eastmoney_signals, _ = replay_window(decision_dates, eastmoney_bars, risk_by_date, args.window)
    snapshot_events, snapshot_days = _signal_keys(snapshot_signals)
    eastmoney_events, eastmoney_days = _signal_keys(eastmoney_signals)

    result: dict = {
        "window": {"start": start.isoformat(), "end": end.isoformat(), "window_bars": args.window},
        "codes_qfq": qfq_codes,
        "qfq": {
            "snapshot_events": len(snapshot_events),
            "eastmoney_events": len(eastmoney_events),
            "events_only_snapshot": sorted(f"{code}@{data_date}" for code, data_date in snapshot_events - eastmoney_events),
            "events_only_eastmoney": sorted(f"{code}@{data_date}" for code, data_date in eastmoney_events - snapshot_events),
            "day_mismatches": sorted(
                f"{day}:{code}@{data_date}" for day, code, data_date in snapshot_days ^ eastmoney_days
            )[:100],
            "day_mismatch_count": len(snapshot_days ^ eastmoney_days),
        },
    }

    raw_codes = sorted(path.stem for path in (cache / "bars_raw").glob("*.csv"))
    common_raw = sorted(set(qfq_codes) & set(raw_codes))
    if common_raw:
        snapshot_raw = load_snapshot_bars(snapshot, "raw")
        raw_subset = {code: snapshot_raw[code] for code in common_raw if code in snapshot_raw}
        raw_snapshot_signals, _ = replay_window(decision_dates, raw_subset, risk_by_date, args.window)
        raw_eastmoney_bars = {code: load_csv_bars(cache / "bars_raw" / f"{code}.csv") for code in common_raw}
        raw_eastmoney_signals, _ = replay_window(decision_dates, raw_eastmoney_bars, risk_by_date, args.window)
        raw_snapshot_events, raw_snapshot_days = _signal_keys(raw_snapshot_signals)
        raw_eastmoney_events, raw_eastmoney_days = _signal_keys(raw_eastmoney_signals)
        result["raw"] = {
            "codes": common_raw,
            "snapshot_events": len(raw_snapshot_events),
            "eastmoney_events": len(raw_eastmoney_events),
            "events_only_snapshot": sorted(
                f"{code}@{data_date}" for code, data_date in raw_snapshot_events - raw_eastmoney_events
            ),
            "events_only_eastmoney": sorted(
                f"{code}@{data_date}" for code, data_date in raw_eastmoney_events - raw_snapshot_events
            ),
            "day_mismatch_count": len(raw_snapshot_days ^ raw_eastmoney_days),
        }

    out_path = Path(args.out) if args.out else cache / "eastmoney_check.json"
    write_json(out_path, result)
    log(
        f"crosscheck qfq codes={len(qfq_codes)} snapshot_events={len(snapshot_events)} "
        f"eastmoney_events={len(eastmoney_events)} day_mismatches={result['qfq']['day_mismatch_count']}"
    )
    log(f"crosscheck -> {out_path}")
    return 0


# --------------------------------------------------------------------------- run
def cmd_run(args) -> int:
    snapshot = Path(args.snapshot)
    cache = Path(args.cache)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    start = parse_date(args.start)
    end = parse_date(args.end)

    required = [
        cache / "calendar_qp.csv",
        cache / "macro" / "yahoo_vix.csv",
        cache / "macro" / "yahoo_us_10y.csv",
        cache / "macro" / "yahoo_crude_oil.csv",
    ]
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        log("missing inputs; run `python3 replay.py fetch` first:")
        for path in missing:
            log(f"  {path}")
        return 2

    actual_hash = sha256_file(snapshot)
    if args.require_snapshot_hash and actual_hash != SNAPSHOT_SHA256:
        log(f"snapshot hash mismatch: {actual_hash} != {SNAPSHOT_SHA256}")
        return 2

    calendar = load_calendar(cache / "calendar_qp.csv")
    decision_dates = [day for day in calendar if start <= day <= end]
    macro = {
        "vix": load_macro(cache / "macro" / "yahoo_vix.csv"),
        "us_10y": load_macro(cache / "macro" / "yahoo_us_10y.csv"),
        "crude_oil": load_macro(cache / "macro" / "yahoo_crude_oil.csv"),
    }
    if args.basis == "qfq":
        missing_codes = [
            target.code
            for target in TARGETS
            if not (cache / "bars_qfq" / f"{target.code}.csv").exists()
        ]
        if missing_codes:
            log(f"qfq basis requires all 40 codes; missing {len(missing_codes)}: {','.join(missing_codes)}")
            log("run `fetch` later to fill the Eastmoney sample, or use --basis adj")
            return 2
        bars_by_code = {
            target.code: load_csv_bars(cache / "bars_qfq" / f"{target.code}.csv") for target in TARGETS
        }
    else:
        bars_by_code = load_snapshot_bars(snapshot, args.basis)
    first_eligible = first_eligible_dates(bars_by_code)
    risk_by_date = build_risk_days(decision_dates, macro, args.oil_proxy)
    signal_days, data_stats = replay_window(decision_dates, bars_by_code, risk_by_date, args.window)
    events = aggregate_events(signal_days)
    prices = build_price_maps(bars_by_code)
    counterfactual = compute_counterfactual(events, decision_dates, prices)
    summary = summarize(
        decision_dates=decision_dates,
        risk_by_date=risk_by_date,
        signal_days=signal_days,
        events=events,
        counterfactual=counterfactual,
        data_stats=data_stats,
        first_eligible=first_eligible,
        start=start,
        end=end,
        window=args.window,
        oil_proxy=args.oil_proxy,
    )

    if args.sensitivity:
        baseline = {(row["code"], row["data_date"]) for row in events if row["allowed_any"]}
        sensitivity = {"baseline": {"window": args.window, "allowed_events": len(baseline)}}
        for window in SENSITIVITY_WINDOWS:
            alt_signals, _ = replay_window(decision_dates, bars_by_code, risk_by_date, window)
            alt_events = aggregate_events(alt_signals)
            alt = {(row["code"], row["data_date"]) for row in alt_events if row["allowed_any"]}
            sensitivity[f"window_{window}"] = {
                "allowed_events": len(alt),
                "added": sorted(f"{code}@{data_date}" for code, data_date in alt - baseline),
                "removed": sorted(f"{code}@{data_date}" for code, data_date in baseline - alt),
            }
        raw_bars = load_snapshot_bars(snapshot, "raw")
        raw_signals, _ = replay_window(decision_dates, raw_bars, risk_by_date, args.window)
        raw_events = aggregate_events(raw_signals)
        raw_allowed = {(row["code"], row["data_date"]) for row in raw_events if row["allowed_any"]}
        sensitivity["basis_raw"] = {
            "allowed_events": len(raw_allowed),
            "added": sorted(f"{code}@{data_date}" for code, data_date in raw_allowed - baseline),
            "removed": sorted(f"{code}@{data_date}" for code, data_date in baseline - raw_allowed),
        }
        summary["sensitivity"] = sensitivity

    cross_counts, clusters = build_decomposition(events, first_eligible)
    signal_columns = [
        "decision_date", "code", "name", "sector", "signal_type", "period", "data_date",
        "dif", "dea", "weekly_close", "risk_level", "vix", "us_10y", "crude_oil",
        "oil_ambiguous", "gate",
    ]
    event_columns = [
        "code", "name", "sector", "data_date", "first_decision_date", "last_decision_date",
        "days_triggered", "allowed_any", "allowed_first", "allowed_dates", "first_level",
        "levels", "gates", "dif", "dea", "weekly_close", "oil_ambiguous",
    ]
    risk_columns = [
        "date", "vix", "vix_date", "us_10y", "us10y_date", "crude_oil", "crude_oil_prior",
        "crude_prior_date", "crude_oil_open", "oil_ambiguous", "level", "missing",
    ]
    counterfactual_columns = [
        "code", "name", "sector", "data_date", "first_allowed_date", "entry_date", "exit_date",
        "status", "entry_price", "exit_price", "net_return", "benchmark_net_return",
        "excess_return", "shares", "buy_amount", "buy_fee", "sell_amount", "sell_fee",
        "oil_ambiguous",
    ]
    write_csv(out_dir / "risk_days.csv", list(risk_by_date.values()), risk_columns)
    write_csv(out_dir / "signal_days.csv", signal_days, signal_columns)
    write_csv(out_dir / "events.csv", events, event_columns)
    write_csv(out_dir / "counterfactual.csv", counterfactual, counterfactual_columns)
    write_csv(
        out_dir / "cross_counts.csv",
        cross_counts,
        ["code", "name", "sector", "year", "events", "allowed_any", "first_event", "last_event", "first_eligible"],
    )
    write_csv(
        out_dir / "clusters.csv",
        clusters,
        ["iso_year", "iso_week", "week_start", "events", "allowed_any", "codes", "sectors"],
    )
    summary["data_anchor"] = {
        "bars_basis": args.basis,
        "snapshot_path": str(snapshot),
        "snapshot_sha256": actual_hash,
        "repo_head": git_head(REPO_ROOT),
        "bars_manifest_sha256": (
            sha256_file(cache / "manifest.json") if (cache / "manifest.json").exists() else ""
        ),
        "calendar_sha256": sha256_file(cache / "calendar_qp.csv"),
        "macro_sha256": {
            name: sha256_file(cache / "macro" / f"yahoo_{name}.csv") for name in ("vix", "us_10y", "crude_oil")
        },
        "protocol_sha256": sha256_file(Path(__file__).with_name("PROTOCOL.md")),
    }
    write_json(out_dir / "summary.json", summary)
    render_report(summary, out_dir / "report.md")
    log(f"run complete: {len(signal_days)} signal-days, {len(events)} events, {len(counterfactual)} counterfactual rows")
    log(f"outputs: {out_dir}")
    return 0


# --------------------------------------------------------------------------- selftest
def cmd_selftest(args) -> int:
    assert dt.date(2026, 11, 13) > dt.date(2026, 11, 12)
    assert last_before([dt.date(2026, 11, 6), dt.date(2026, 11, 9)], dt.date(2026, 11, 9)) == 0
    assert last_before([dt.date(2026, 11, 9)], dt.date(2026, 11, 9)) is None
    result = simulate(1.0, 1.1)
    assert result is not None and result["net_return"] > 0
    snapshot = Path(args.snapshot)
    if snapshot.exists():
        actual = sha256_file(snapshot)
        log(f"snapshot sha256: {actual}")
        assert actual == SNAPSHOT_SHA256, "snapshot anchor mismatch"
    log("selftest: PASS")
    return 0


# --------------------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase-2 Track A/B long-history replay (read-only)")
    sub = parser.add_subparsers(dest="command", required=True)

    fetch = sub.add_parser("fetch", help="download macro + Eastmoney histories")
    fetch.add_argument("--cache", default=DEFAULT_CACHE)
    fetch.add_argument("--snapshot", default=DEFAULT_SNAPSHOT)
    fetch.add_argument("--start", default=DEFAULT_START)
    fetch.add_argument("--end", default=DEFAULT_END)
    fetch.add_argument("--force", action="store_true")
    fetch.add_argument("--skip-eastmoney", action="store_true")
    fetch.add_argument("--codes", default="", help="comma-separated subset for Eastmoney cross-check")
    fetch.add_argument("--strict", action="store_true", help="fail if any Eastmoney history is missing")
    fetch.set_defaults(func=cmd_fetch)

    validate = sub.add_parser("validate", help="reproduce M4 fixtures and macro alignment")
    validate.add_argument("--cache", default=DEFAULT_CACHE)
    validate.add_argument("--snapshot", default=DEFAULT_SNAPSHOT)
    validate.add_argument("--window", type=int, default=WINDOW_BARS)
    validate.set_defaults(func=cmd_validate)

    cross = sub.add_parser("crosscheck", help="compare snapshot vs Eastmoney qfq/raw trigger sets")
    cross.add_argument("--cache", default=DEFAULT_CACHE)
    cross.add_argument("--snapshot", default=DEFAULT_SNAPSHOT)
    cross.add_argument("--start", default=DEFAULT_START)
    cross.add_argument("--end", default=DEFAULT_END)
    cross.add_argument("--window", type=int, default=WINDOW_BARS)
    cross.add_argument("--oil-proxy", choices=["prior_close", "day_open"], default="prior_close")
    cross.add_argument("--out", default="")
    cross.set_defaults(func=cmd_crosscheck)

    run = sub.add_parser("run", help="replay frozen v1 over a date window")
    run.add_argument("--cache", default=DEFAULT_CACHE)
    run.add_argument("--snapshot", default=DEFAULT_SNAPSHOT)
    run.add_argument("--out", required=True)
    run.add_argument("--start", default=DEFAULT_START)
    run.add_argument("--end", default=DEFAULT_END)
    run.add_argument("--window", type=int, default=WINDOW_BARS)
    run.add_argument(
        "--basis",
        choices=["adj", "raw", "qfq"],
        default="adj",
        help="adj/raw = frozen snapshot; qfq = Eastmoney front-adjusted (requires all 40)",
    )
    run.add_argument("--oil-proxy", choices=["prior_close", "day_open"], default="prior_close")
    run.add_argument("--sensitivity", action="store_true")
    run.add_argument("--require-snapshot-hash", action="store_true", default=True)
    run.set_defaults(func=cmd_run)

    selftest = sub.add_parser("selftest", help="offline helper checks")
    selftest.add_argument("--snapshot", default=DEFAULT_SNAPSHOT)
    selftest.set_defaults(func=cmd_selftest)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
