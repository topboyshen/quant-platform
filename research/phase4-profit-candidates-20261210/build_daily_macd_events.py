#!/usr/bin/env python3
"""Build the C4 daily-MACD event table (read-only; NO returns).

Definition is locked in ``C4-DEFINITION.md``:
- 40-ETF frozen pool, snapshot ``adj_close``;
- daily MACD(12,26,9), first-value EMA seed (``qp.signals.indicators.macd``);
- last 280 daily bars up to each decision date, minimum 65 bars;
- golden cross: prev DIF <= DEA and current DIF > DEA;
- event = (code, daily bar date), one per code per day;
- risk level joined from phase-2 ``risk_days.csv``; gate via ``qp.signals.risk.gate_action``.

This script writes only an event table and count summaries. It does not compute
entry/exit prices, returns, excess, win rates, CIs, or MDD.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import datetime as dt
import hashlib
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
BACKEND = REPO_ROOT / "app" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from qp.signals.indicators import macd  # noqa: E402
from qp.signals.risk import gate_action  # noqa: E402
from qp.signals.universe import TARGETS  # noqa: E402

DEFAULT_SNAPSHOT = Path("/home/quant/quant-runs/etf-training-20261124/inputs/etf_master.sqlite")
DEFAULT_RISK_DAYS = Path("/home/quant/quant-runs/phase2-longhistory-20261209/run-20261209/risk_days.csv")
DEFAULT_OUT = Path("/home/quant/quant-runs/phase4-profit-candidates-20261210")
EXPECTED_SNAPSHOT_SHA256 = "2a6071dccb5d6b7a0c1fe7c267e2dd5a77bbbb5e20f7a6ad94286e496aad6121"
START = dt.date(2020, 1, 2)
END = dt.date(2026, 11, 13)
BAR_START = "2018-01-01"
BAR_END = "2026-12-31"
WINDOW_BARS = 280
MIN_BARS = 65
FAST, SLOW, SIGNAL = 12, 26, 9
SIGNAL_TYPE = "daily_macd_golden_cross"
PERIOD = "D"
CSV_COLUMNS = [
    "code", "name", "sector", "data_date", "first_decision_date", "last_decision_date",
    "days_triggered", "signal_type", "period", "dif", "dea", "close",
    "first_level", "gate", "allowed_any", "allowed_first",
]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_date(text: str) -> dt.date:
    return dt.date.fromisoformat(str(text)[:10])


def load_calendar(connection: sqlite3.Connection) -> list[dt.date]:
    rows = connection.execute(
        "select date from calendar where is_open=1 and date between ? and ? order by date",
        (START.isoformat(), END.isoformat()),
    ).fetchall()
    return [parse_date(row[0]) for row in rows]


def load_bars(connection: sqlite3.Connection) -> dict[str, list[tuple[dt.date, float]]]:
    codes = sorted({target.code for target in TARGETS})
    placeholders = ",".join("?" for _ in codes)
    query = f"""
        select b.code, b.date, coalesce(a.adj_close, b.close)
        from bar b
        left join adjust_factor a on a.code = b.code and a.date = b.date
        where b.code in ({placeholders}) and b.date between ? and ?
        order by b.code, b.date
    """
    rows = connection.execute(query, (*codes, BAR_START, BAR_END)).fetchall()
    bars: dict[str, list[tuple[dt.date, float]]] = defaultdict(list)
    for code, day, close in rows:
        bars[code].append((parse_date(day), float(close)))
    return bars


def load_risk_days(path: Path) -> dict[dt.date, str]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return {parse_date(row["date"]): str(row["level"]).strip() for row in csv.DictReader(handle)}


def build_events(
    bars: dict[str, list[tuple[dt.date, float]]],
    calendar: list[dt.date],
    risk_levels: dict[dt.date, str],
    *,
    window_bars: int,
    min_bars: int,
) -> tuple[list[dict], dict]:
    watchlist = {target.code: target for target in TARGETS}
    events: list[dict] = []
    stats: Counter = Counter()
    dates_by_code = {code: [day for day, _ in series] for code, series in bars.items()}

    for day in calendar:
        level = risk_levels.get(day)
        if level is None:
            raise RuntimeError(f"risk level missing for {day}")
        for code, target in watchlist.items():
            series = bars.get(code, [])
            dates = dates_by_code.get(code, [])
            index = bisect.bisect_right(dates, day)
            if index == 0:
                stats["not_listed"] += 1
                continue
            if dates[index - 1] != day:
                stats["data_failed"] += 1
                continue
            stats["data_ok"] += 1
            window = series[max(0, index - window_bars) : index]
            if len(window) < min_bars:
                stats["insufficient_bars"] += 1
                continue
            closes = [close for _, close in window]
            dif, dea = macd(closes, fast=FAST, slow=SLOW, signal=SIGNAL)
            if len(dif) < 2 or len(dea) < 2:
                stats["insufficient_bars"] += 1
                continue
            if not (dif[-2] <= dea[-2] and dif[-1] > dea[-1]):
                continue
            gate = gate_action(level, target.sector, target.name)
            allowed = gate == "allowed"
            stats["events_total"] += 1
            stats["events_allowed" if allowed else "events_blocked"] += 1
            events.append(
                {
                    "code": code,
                    "name": target.name,
                    "sector": target.sector,
                    "data_date": day.isoformat(),
                    "first_decision_date": day.isoformat(),
                    "last_decision_date": day.isoformat(),
                    "days_triggered": 1,
                    "signal_type": SIGNAL_TYPE,
                    "period": PERIOD,
                    "dif": round(float(dif[-1]), 6),
                    "dea": round(float(dea[-1]), 6),
                    "close": round(float(window[-1][1]), 6),
                    "first_level": level,
                    "gate": gate,
                    "allowed_any": allowed,
                    "allowed_first": allowed,
                }
            )
    return events, dict(stats)


def summarize(
    events: list[dict],
    stats: dict,
    calendar: list[dt.date],
    window_bars: int,
    min_bars: int,
) -> dict:
    by_year = Counter(row["data_date"][:4] for row in events)
    by_level = Counter(row["first_level"] for row in events)
    by_sector = Counter(row["sector"] for row in events)
    by_code = Counter(row["code"] for row in events)
    by_gate = Counter(row["gate"] for row in events)
    dates = sorted({row["data_date"] for row in events})
    duplicate_keys = len(events) - len({(row["code"], row["data_date"]) for row in events})
    return {
        "definition": "C4 daily MACD golden cross; see C4-DEFINITION.md",
        "window": {"start": START.isoformat(), "end": END.isoformat(), "bars": window_bars, "min_bars": min_bars},
        "macd": {"fast": FAST, "slow": SLOW, "signal": SIGNAL, "seed": "first_value (adjust=False)"},
        "counts": {
            "events_total": len(events),
            "events_allowed": sum(1 for row in events if row["allowed_any"]),
            "events_blocked": sum(1 for row in events if not row["allowed_any"]),
            "unique_codes": len(by_code),
            "unique_dates": len(dates),
            "first_date": dates[0] if dates else None,
            "last_date": dates[-1] if dates else None,
            "duplicate_event_keys": duplicate_keys,
            "by_year": dict(sorted(by_year.items())),
            "by_first_level": dict(sorted(by_level.items())),
            "by_gate": dict(sorted(by_gate.items())),
            "by_sector": dict(sorted(by_sector.items())),
            "by_code": dict(sorted(by_code.items())),
        },
        "data_quality": {
            "decision_days": len(calendar),
            "code_day_slots": len(calendar) * len(TARGETS),
            **stats,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build C4 daily-MACD event table (no returns)")
    parser.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)
    parser.add_argument("--risk-days", type=Path, default=DEFAULT_RISK_DAYS)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--window", type=int, default=WINDOW_BARS)
    parser.add_argument("--min-bars", type=int, default=MIN_BARS)
    args = parser.parse_args(argv)

    snapshot_sha = sha256_file(args.snapshot)
    if snapshot_sha != EXPECTED_SNAPSHOT_SHA256:
        print(f"snapshot hash mismatch: {snapshot_sha} != {EXPECTED_SNAPSHOT_SHA256}", file=sys.stderr)
        return 2
    risk_sha = sha256_file(args.risk_days)

    connection = sqlite3.connect(f"file:{args.snapshot}?mode=ro", uri=True)
    try:
        calendar = load_calendar(connection)
        bars = load_bars(connection)
    finally:
        connection.close()
    if len(calendar) != 1663:
        print(f"calendar open days mismatch: {len(calendar)} != 1663", file=sys.stderr)
        return 2

    risk_levels = load_risk_days(args.risk_days)
    if set(risk_levels) != set(calendar):
        missing = sorted(set(calendar) - set(risk_levels))
        extra = sorted(set(risk_levels) - set(calendar))
        print(f"risk_days/calendar mismatch: missing={len(missing)} extra={len(extra)}", file=sys.stderr)
        return 2

    events, stats = build_events(
        bars, calendar, risk_levels, window_bars=args.window, min_bars=args.min_bars
    )
    summary = summarize(events, stats, calendar, args.window, args.min_bars)

    args.out.mkdir(parents=True, exist_ok=True)
    csv_path = args.out / "daily_macd_events.csv"
    summary_path = args.out / "daily_macd_events_summary.json"
    manifest_path = args.out / "daily_macd_events_manifest.json"

    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in events:
            writer.writerow(row)

    summary["inputs"] = {
        "snapshot_path": str(args.snapshot),
        "snapshot_sha256": snapshot_sha,
        "risk_days_path": str(args.risk_days),
        "risk_days_sha256": risk_sha,
        "calendar_open_days": len(calendar),
    }
    summary["outputs"] = {
        "events_csv": str(csv_path),
        "events_csv_sha256": sha256_file(csv_path),
        "events_csv_rows": len(events),
    }
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest = {
        "definition": "C4-DEFINITION.md",
        "inputs": summary["inputs"],
        "outputs": {
            **summary["outputs"],
            "summary_json": str(summary_path),
            "summary_json_sha256": sha256_file(summary_path),
        },
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    print("C4 daily-MACD event table built (no returns)")
    print(f"snapshot_sha256: {snapshot_sha}")
    print(f"risk_days_sha256: {risk_sha}")
    print(f"calendar_open_days: {len(calendar)}")
    print(f"events_total: {summary['counts']['events_total']}")
    print(f"events_allowed: {summary['counts']['events_allowed']}")
    print(f"events_blocked: {summary['counts']['events_blocked']}")
    print(f"by_first_level: {summary['counts']['by_first_level']}")
    print(f"unique_codes: {summary['counts']['unique_codes']}")
    print(f"unique_dates: {summary['counts']['unique_dates']}")
    print(f"data_quality: {summary['data_quality']}")
    print(f"events_csv_sha256: {summary['outputs']['events_csv_sha256']}")
    print(f"output: {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
