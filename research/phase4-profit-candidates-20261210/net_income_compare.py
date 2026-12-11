#!/usr/bin/env python3
"""Phase-4 candidate net-income comparison (read-only).

C1 = all v1 allowed weekly-MACD events (281), decision = first allowed date.
C2 = C1 subset with first_level=critical (44), same decision date.
C3 = initially blocked weekly-MACD events (305), decision = first_decision_date.
The 260 never-allowed events are reported only as a retrospective count.
C4 (daily MACD) is out of scope this round and does not block C1-C3.

Phase 4 funds whole lots and commission from cash, with the frozen phase-3
cost parameters, week-clustering and bootstrap routines.

Money scale adds a portfolio-level capacity count that phase 3 did not have:
one 300,000 CNY position at a time, earliest available entry first. Events
overlapping an open position are skipped, so concurrent signals across the 40
ETFs are not counted as separate full-size trades.

Read-only: does not modify events.csv, the snapshot, v1 rules, or phase-3 files.

Usage:
    python3 net_income_compare.py selfcheck
    python3 net_income_compare.py analyze --out /path/result.json --confirm-analysis
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import math
import sqlite3
import statistics
import sys
from bisect import bisect_right
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
PHASE3 = REPO_ROOT / "research" / "phase3-quality-20261210"
if str(PHASE3) not in sys.path:
    sys.path.insert(0, str(PHASE3))

import quality_analysis as qa  # noqa: E402

DEFAULT_EVENTS = qa.DEFAULT_EVENTS
DEFAULT_SNAPSHOT = qa.DEFAULT_SNAPSHOT
EXPECTED_SNAPSHOT_SHA256 = qa.EXPECTED_SNAPSHOT_SHA256
EXPECTED_EVENTS_SHA256 = "bd5b2d47e56bce9f1a632faa2f63c8a32ebef0fe337eaf91a491e1ab5b2a591e"
EXPECTED_ROWS = 541
EXPECTED_ALLOWED = 281
EXPECTED_FIRST_BLOCKED = 305
EXPECTED_NEVER_ALLOWED = 260
C3_DEFINITION = "allowed_first=False weekly MACD events; decision=first_decision_date"
EXPECTED_CRITICAL_ALLOWED = 44

HORIZON = 20
NOTIONAL = 300_000.0
MONTHLY_TARGET = 30_000.0
ANNUAL_TARGET = MONTHLY_TARGET * 12
FULL_YEARS = (2020, 2021, 2022, 2023, 2024, 2025)
PARTIAL_YEAR = 2026
MIN_CLUSTERS = {"C1": 30, "C2": 12, "C3": 12}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_rows(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def load_bars(connection: sqlite3.Connection) -> dict[str, dict[dt.date, qa.Bar]]:
    """Retain incomplete bars for per-leg execution and valuation checks."""
    codes = sorted({target.code for target in qa.TARGETS} | {qa.BENCHMARK_CODE})
    placeholders = ",".join("?" for _ in codes)
    query = f"""
        select b.code, b.date,
               case when a.code is null then b.open else a.adj_open end,
               case when a.code is null then b.high else a.adj_high end,
               case when a.code is null then b.low else a.adj_low end,
               case when a.code is null then b.close else a.adj_close end,
               b.volume
        from bar b
        left join adjust_factor a on a.code = b.code and a.date = b.date
        where b.code in ({placeholders}) and b.date between ? and ?
        order by b.code, b.date
    """
    bars: dict[str, dict[dt.date, qa.Bar]] = defaultdict(dict)
    for code, stamp, *fields in connection.execute(query, (*codes, qa.BAR_START, qa.BAR_END)):
        day = qa.parse_date(stamp)
        # NaN is never tradable. Missing fields unrelated to a fill cannot cancel it.
        bars[code][day] = qa.Bar(day, *(float(x) if x is not None else math.nan for x in fields))
    return bars


def event_from_row(row: dict, decision_date: dt.date, allowed_first: bool) -> qa.Event:
    # Phase 3 uses first_allowed_date as its entry and clustering anchor.
    # For the C3 counterfactual that anchor is the first *blocked* decision.
    return qa.Event(
        code=str(row["code"]).strip(),
        name=str(row.get("name", "")).strip(),
        sector=str(row.get("sector", "")).strip(),
        data_date=qa.parse_date(row["data_date"]),
        first_decision_date=qa.parse_date(row["first_decision_date"]),
        allowed_dates=(decision_date,),
        first_level=str(row.get("first_level", "")).strip(),
        allowed_first=allowed_first,
    )


def event_flag(row: dict, field: str) -> bool:
    value = str(row.get(field, "")).strip().lower()
    if value not in {"true", "false"}:
        raise ValueError(f"invalid {field}: {row['code']}@{row['data_date']}")
    return value == "true"


def build_candidates(rows: list[dict]) -> dict[str, list[qa.Event]]:
    c1 = []
    c3 = []
    for row in rows:
        first_day = qa.parse_date(row["first_decision_date"])
        allowed_first = event_flag(row, "allowed_first")
        if not allowed_first:
            c3.append(event_from_row(row, first_day, allowed_first))

        # An initially blocked event can subsequently enter C1/C2 at a later date.
        dates = sorted(qa.parse_date(item) for item in str(row.get("allowed_dates", "")).split("|") if item.strip())
        if event_flag(row, "allowed_any") != bool(dates):
            raise ValueError(f"allowed_any disagrees with allowed_dates: {row['code']}@{row['data_date']}")
        if (dates and dates[0] < first_day) or allowed_first != (first_day in dates):
            raise ValueError(f"allowed_first disagrees with allowed_dates: {row['code']}@{row['data_date']}")
        if dates:
            c1.append(event_from_row(row, dates[0], allowed_first))
    c2 = [event for event in c1 if event.first_level == "critical"]
    return {"C1": c1, "C2": c2, "C3": c3}


def weekly_protocol(rows: list[dict]) -> dict:
    return {
        "version": "phase4.first-decision.v2",
        "C3": C3_DEFINITION,
        "execution_notional": qa.NOTIONAL,
        "entry_sizing": "whole lots funded including slippage and buy commission",
        "capacity_exit": "release funds only on a verified T+20 sale; no delayed fills",
        "mdd_valuation": "all holding-period closes must be finite and positive",
        "historical_C3": {
            "definition": "allowed_any=False; retrospective only, excluded from candidate tests",
            "n_events": sum(not event_flag(row, "allowed_any") for row in rows),
        },
    }


def write_analysis(path: Path, output: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        json.dump(output, handle, ensure_ascii=False, indent=2, default=str)


def tradable(bar: qa.Bar | None, field: str) -> bool:
    return bar is not None and all(
        value is not None and 0 < value < math.inf for value in (bar.volume, getattr(bar, field))
    )


def _buy(open_price: float, cost: qa.CostModel) -> tuple[int, float] | None:
    """Buy the largest whole-lot position fully funded after slippage and commission."""
    price = open_price * (1 + cost.slippage)
    if not 0 < price < math.inf or qa.NOTIONAL / price > 2**53:
        # Reject quotes too small to represent share counts in the float ledger.
        return None
    # Size in decimal so a fully funded last lot is neither lost to rounding
    # nor paid for with borrowed cash. Both commission bounds must be met.
    capital = Decimal(str(qa.NOTIONAL))
    lot = Decimal(str(open_price)) * (1 + Decimal(str(cost.slippage))) * qa.LOT
    lots = min(
        (capital - Decimal(str(cost.min_commission))) // lot,
        capital // (lot * (1 + Decimal(str(cost.commission_rate)))),
    )
    if lots < 1:
        return None
    shares = int(lots) * qa.LOT
    # Retain the phase-3 floating point ledger for previously affordable trades.
    amount = price * shares
    cash = qa.NOTIONAL - amount - max(cost.min_commission, amount * cost.commission_rate)
    return shares, max(0.0, cash)


def _net_return(position: tuple[int, float], close: float, cost: qa.CostModel) -> float:
    shares, cash = position
    amount = shares * (close * (1 - cost.slippage))
    if not math.isfinite(amount):
        raise ValueError("non-finite sale proceeds")
    fee = max(cost.min_commission, amount * cost.commission_rate)
    return (cash + amount - fee) / qa.NOTIONAL - 1


def _verified_mdd(series, calendar, entry_index, exit_index, opening) -> float | None:
    """A missing valuation invalidates the path, even when both fills are known."""
    for day in calendar[entry_index : exit_index + 1]:
        bar = series.get(day)
        if bar is None or bar.close is None or not 0 < bar.close < math.inf:
            return None
    return qa.mdd_for(series, calendar, entry_index, exit_index, opening)


def horizon_result(event, calendar, bars, cost) -> qa.HorizonResult:
    """Determine admission from the entry quote before consulting the exit."""
    item = qa.HorizonResult(event, HORIZON, cost.name, "pending")
    entry_index = bisect_right(calendar, event.first_allowed_date)
    if entry_index >= len(calendar):
        return item
    item.entry_date = calendar[entry_index]
    exit_index = entry_index + HORIZON - 1
    if exit_index < len(calendar):
        item.exit_date = calendar[exit_index]

    series = bars.get(event.code, {})
    entry = series.get(item.entry_date)
    position = _buy(entry.open, cost) if tradable(entry, "open") else None
    if position is None:
        item.status = "missing_price" if entry is None else "unfillable"
        return item
    item.entry_price = entry.open
    if item.exit_date is None:
        return item
    exit_bar = series.get(item.exit_date)
    if not tradable(exit_bar, "close"):
        item.status = "missing_price" if exit_bar is None else "unfillable"
        return item

    item.status = "matured"
    item.exit_price = exit_bar.close
    item.gross = exit_bar.close / entry.open - 1
    item.net = _net_return(position, exit_bar.close, cost)
    item.mdd = _verified_mdd(series, calendar, entry_index, exit_index, entry.open)

    # Phase 4 tests absolute returns. Only the auxiliary excess needs a benchmark.
    benchmark = bars.get(qa.BENCHMARK_CODE, {})
    start, end = benchmark.get(item.entry_date), benchmark.get(item.exit_date)
    if tradable(start, "open") and tradable(end, "close"):
        holding = _buy(start.open, cost)
        if holding is not None:
            item.benchmark_net = _net_return(holding, end.close, cost)
            item.excess = item.net - item.benchmark_net
            item.benchmark_mdd = _verified_mdd(benchmark, calendar, entry_index, exit_index, start.open)
    return item


def compute_horizon(events: list[qa.Event], calendar, bars, cost):
    return [horizon_result(event, calendar, bars, cost) for event in events]


def cluster_values(results, cost_name: str) -> list[dict]:
    clusters = qa.cluster_results(results, HORIZON, cost_name)
    return [cluster for cluster in clusters if cluster["net"] is not None]


def leave_one_year_out(clusters: list[dict]) -> dict:
    by_year: dict[int, list[float]] = defaultdict(list)
    for cluster in clusters:
        by_year[cluster["year"]].append(cluster["net"])
    out = {}
    for year in sorted(by_year):
        remaining = [value for other, values in by_year.items() if other != year for value in values]
        out[str(year)] = statistics.mean(remaining) if remaining else None
    return out


def capacity_slots(results) -> list[qa.HorizonResult]:
    """Release capital only after an observed exit. No delayed fills are modelled."""
    entries = [item for item in results if item.entry_date is not None and item.entry_price is not None]
    entries.sort(key=lambda item: (item.entry_date, item.event.code, item.event.data_date))
    selected = []
    last_exit = None
    for item in entries:
        if last_exit is None or item.entry_date > last_exit:
            selected.append(item)
            if item.exit_date is None or item.net is None:
                # A planned T+20 date alone does not put sale proceeds back in cash.
                break
            last_exit = item.exit_date
    return selected


def capacity_count(results) -> dict:
    selected = capacity_slots(results)
    per_year = Counter(item.entry_date.year for item in selected)
    years = {str(year): per_year.get(year, 0) for year in (*FULL_YEARS, PARTIAL_YEAR)}
    full_values = [per_year.get(year, 0) for year in FULL_YEARS]
    return {
        "rule": "one 300k position at a time; earliest entry first; skip signals while a position is open",
        "n_matured_events": sum(item.status == "matured" for item in results),
        "n_unpriced_selected": sum(item.net is None for item in selected),
        "n_pending_selected": sum(item.status == "pending" for item in selected),
        "n_selected": len(selected),
        "per_year": years,
        "full_year_median": statistics.median(full_values),
        "full_year_mean": statistics.mean(full_values),
        "full_year_min": min(full_values),
        "full_year_max": max(full_values),
        "partial_2026_note": "2026 calendar ends 2026-11-13; excluded from full-year median",
    }


def capacity_compounding(results, *, include_partial=True) -> dict:
    """An unresolved position leaves returns unknown from its entry year onward."""
    selected = capacity_slots(results)
    unresolved = selected[-1] if selected and selected[-1].net is None else None
    per_year: dict[int, list[float | None]] = defaultdict(list)
    for item in selected:
        per_year[item.entry_date.year].append(item.net)
    years = {}
    compound = 1.0
    for year in (*FULL_YEARS, PARTIAL_YEAR) if include_partial else FULL_YEARS:
        values = per_year.get(year, [])
        tied_up = unresolved is not None and unresolved.entry_date.year <= year
        product = None if tied_up else math.prod(1.0 + value for value in values)
        years[str(year)] = {
            "n_trades": len(values),
            "compounded_return": product - 1.0 if product is not None else None,
            "profit_300k": (product - 1.0) * NOTIONAL if product is not None else None,
        }
        if year in FULL_YEARS:
            compound = compound * product if compound is not None and product is not None else None
    return {
        "rule": "compound selected trade net returns within each year; one 300k position at a time",
        "years": years,
        "compound_2020_2025": compound - 1.0 if compound is not None else None,
        "annualized_2020_2025": compound ** (1.0 / len(FULL_YEARS)) - 1.0 if compound is not None else None,
        "profit_300k_2020_2025": (compound - 1.0) * NOTIONAL if compound is not None else None,
        "n_selected": len(selected),
    }


def holm(entries: dict[str, float | None], alpha: float = 0.05) -> dict:
    ordered = sorted(entries.items(), key=lambda item: item[1] if item[1] is not None else math.inf)
    total = len(entries)
    adjusted_so_far = 0.0
    out = {}
    for rank, (name, p_value) in enumerate(ordered, start=1):
        if p_value is None:
            out[name] = {
                "p_two_sided": None,
                "rank": None,
                "holm_threshold": None,
                "holm_adjusted_p": None,
                "reject": False,
            }
            continue
        threshold = alpha / (total - rank + 1)
        adjusted = min(1.0, p_value * (total - rank + 1))
        adjusted_so_far = max(adjusted_so_far, adjusted)
        out[name] = {
            "p_two_sided": p_value,
            "rank": rank,
            "holm_threshold": threshold,
            "holm_adjusted_p": adjusted_so_far,
            "reject": adjusted_so_far <= alpha,
        }
    return out


def summarize(name: str, events: list[qa.Event], calendar, bars) -> dict:
    primary = compute_horizon(events, calendar, bars, qa.PRIMARY_COST)
    double = compute_horizon(events, calendar, bars, qa.DOUBLE_COST)
    clusters = cluster_values(primary, "primary")
    double_clusters = cluster_values(double, "double")
    values = [cluster["net"] for cluster in clusters]
    double_values = [cluster["net"] for cluster in double_clusters]

    mean_boot = qa.bootstrap_stat(values, statistics.mean)
    median_boot = qa.bootstrap_stat(values, statistics.median)
    double_mean_boot = qa.bootstrap_stat(double_values, statistics.mean)
    double_median_boot = qa.bootstrap_stat(double_values, statistics.median)
    loo = leave_one_year_out(clusters)
    capacity = capacity_count(primary)
    single_amount = median_boot["value"] * NOTIONAL if values else None
    annual_amount = capacity["full_year_median"] * single_amount if single_amount is not None else None
    years_with_sample = sorted({cluster["year"] for cluster in clusters})

    return {
        "definition": {
            "C1": "v1 allowed_any=True weekly MACD events; decision=first allowed date",
            "C2": "C1 subset with first_level=critical; decision=first allowed date",
            "C3": C3_DEFINITION,
        }[name],
        "n_events": len(events),
        "n_matured": sum(1 for item in primary if item.status == "matured"),
        "n_pending": sum(1 for item in primary if item.status == "pending"),
        "n_missing_price": sum(1 for item in primary if item.status == "missing_price"),
        "n_unfillable": sum(1 for item in primary if item.status == "unfillable"),
        "n_missing_benchmark": sum(item.net is not None and item.benchmark_net is None for item in primary),
        "n_clusters": len(clusters),
        "years_with_sample": years_with_sample,
        "n_years": len(years_with_sample),
        "year_clusters": {str(year): sum(1 for c in clusters if c["year"] == year) for year in years_with_sample},
        "primary": {
            "mean_net": mean_boot["value"],
            "mean_ci_low": mean_boot["ci_low"],
            "mean_ci_high": mean_boot["ci_high"],
            "p_two_sided_mean": mean_boot["p_two_sided"],
            "median_net": median_boot["value"],
            "median_ci_low": median_boot["ci_low"],
            "median_ci_high": median_boot["ci_high"],
        },
        "double_cost": {
            "mean_net": double_mean_boot["value"],
            "mean_ci_low": double_mean_boot["ci_low"],
            "mean_ci_high": double_mean_boot["ci_high"],
            "p_two_sided_mean": double_mean_boot["p_two_sided"],
            "median_net": double_median_boot["value"],
            "median_ci_low": double_median_boot["ci_low"],
            "median_ci_high": double_median_boot["ci_high"],
        },
        "leave_one_year_out_mean": loo,
        "leave_one_year_out_all_positive": bool(loo) and all(value is not None and value > 0 for value in loo.values()),
        "capacity": capacity,
        "compounding": capacity_compounding(primary),
        "money": {
            "single_amount_from_median": single_amount,
            "annual_count_full_year_median": capacity["full_year_median"],
            "annual_amount": annual_amount,
            "annual_target": ANNUAL_TARGET,
            "coverage_ratio": annual_amount / ANNUAL_TARGET if annual_amount is not None else None,
        },
        "sample_ok": len(clusters) >= MIN_CLUSTERS[name] and len(years_with_sample) >= 3,
        "positive_ok": bool(values) and mean_boot["value"] > 0 and median_boot["value"] > 0,
        "double_positive_ok": bool(double_values) and double_mean_boot["value"] > 0 and double_median_boot["value"] > 0,
    }


def cmd_selfcheck(args) -> int:
    print(f"events_sha256: {sha256_file(args.events)}")
    print(f"snapshot_sha256: {sha256_file(args.snapshot)}")
    rows = load_rows(args.events)
    candidates = build_candidates(rows)
    allowed, critical_allowed, first_blocked = (candidates[key] for key in ("C1", "C2", "C3"))
    historical = weekly_protocol(rows)["historical_C3"]
    print(f"rows: {len(rows)}")
    print(f"allowed: {len(allowed)}")
    print(f"first_blocked: {len(first_blocked)}")
    print(f"never_allowed (retrospective): {historical['n_events']}")
    print(f"critical_allowed: {len(critical_allowed)}")
    print(f"blocked_first_level: {dict(Counter(event.first_level for event in first_blocked))}")
    checks = [
        (sha256_file(args.snapshot) == EXPECTED_SNAPSHOT_SHA256, "snapshot hash"),
        (sha256_file(args.events) == EXPECTED_EVENTS_SHA256, "events hash"),
        (len(rows) == EXPECTED_ROWS, "rows 541"),
        (len(allowed) == EXPECTED_ALLOWED, "allowed 281"),
        (len(first_blocked) == EXPECTED_FIRST_BLOCKED, "first blocked 305"),
        (historical["n_events"] == EXPECTED_NEVER_ALLOWED, "never allowed 260"),
        (len(critical_allowed) == EXPECTED_CRITICAL_ALLOWED, "critical allowed 44"),
    ]
    for ok, label in checks:
        print(f"check {label}: {'OK' if ok else 'FAIL'}")
    return 0 if all(ok for ok, _ in checks) else 1


def cmd_analyze(args) -> int:
    if not args.confirm_analysis:
        print("refusing to run without --confirm-analysis", file=sys.stderr)
        return 2
    if args.out.exists():
        raise SystemExit(f"output already exists: {args.out}")
    rows = load_rows(args.events)
    if sha256_file(args.snapshot) != EXPECTED_SNAPSHOT_SHA256:
        raise SystemExit("snapshot hash mismatch")
    if sha256_file(args.events) != EXPECTED_EVENTS_SHA256:
        raise SystemExit("events hash mismatch")

    candidates = build_candidates(rows)
    expected = {"C1": EXPECTED_ALLOWED, "C2": EXPECTED_CRITICAL_ALLOWED, "C3": EXPECTED_FIRST_BLOCKED}
    for name, events in candidates.items():
        if len(events) != expected[name]:
            raise SystemExit(f"{name} event count {len(events)} != {expected[name]}")

    connection = sqlite3.connect(f"file:{args.snapshot}?mode=ro", uri=True)
    try:
        calendar = qa.load_calendar(connection)
        bars = load_bars(connection)
    finally:
        connection.close()

    summaries = {name: summarize(name, events, calendar, bars) for name, events in candidates.items()}
    holm_result = holm({name: summary["primary"]["p_two_sided_mean"] for name, summary in summaries.items()})
    for name, summary in summaries.items():
        summary["holm"] = holm_result[name]
        summary["worth_v2_hypothesis"] = bool(
            summary["positive_ok"]
            and summary["double_positive_ok"]
            and summary["sample_ok"]
            and summary["leave_one_year_out_all_positive"]
            and holm_result[name]["reject"]
        )

    output = {
        "meta": {
            "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "weekly_protocol": weekly_protocol(rows),
            "phase3_protocol_sha256": qa.EXPECTED_PROTOCOL_SHA256,
            "events_path": str(args.events),
            "events_sha256": sha256_file(args.events),
            "snapshot_path": str(args.snapshot),
            "snapshot_sha256": sha256_file(args.snapshot),
            "horizon": HORIZON,
            "bootstrap_n": qa.BOOTSTRAP_N,
            "bootstrap_seed": qa.SEED,
            "notional_per_trade": NOTIONAL,
            "annual_target": ANNUAL_TARGET,
            "costs": [
                {"name": qa.PRIMARY_COST.name, **qa.dataclasses.asdict(qa.PRIMARY_COST)},
                {"name": qa.DOUBLE_COST.name, **qa.dataclasses.asdict(qa.DOUBLE_COST)},
            ],
            "multiple_testing_family": ["C1", "C2", "C3"],
            "multiple_testing_note": "C4 excluded this round by user instruction; family is C1-C3 only",
        },
        "candidates": summaries,
    }
    write_analysis(args.out, output)
    print(f"analysis written to {args.out}")
    print_console(summaries, holm_result)
    return 0


def pct(value) -> str:
    return "n/a" if value is None else f"{value * 100:+.4f}%"


def money(value) -> str:
    return "n/a" if value is None else f"{value:+,.0f}"


def pvalue(value) -> str:
    return "n/a" if value is None else f"{value:.4f}"


def coverage(value) -> str:
    return "n/a" if value is None else f"{value:.1%}"


def print_console(summaries: dict, holm_result: dict) -> None:
    print(f"C3: {C3_DEFINITION}")
    print("\nT+20 net return after costs (week clusters, adj snapshot)")
    print(
        f"{'cand':4} {'events':>6} {'mat':>5} {'clusters':>8} {'mean':>10} {'median':>10} "
        f"{'mean2x':>10} {'med2x':>10} {'p':>7} {'holm':>5}"
    )
    for name, summary in summaries.items():
        print(
            f"{name:4} {summary['n_events']:>6} {summary['n_matured']:>5} {summary['n_clusters']:>8} "
            f"{pct(summary['primary']['mean_net']):>10} {pct(summary['primary']['median_net']):>10} "
            f"{pct(summary['double_cost']['mean_net']):>10} {pct(summary['double_cost']['median_net']):>10} "
            f"{pvalue(summary['primary']['p_two_sided_mean']):>7} {str(holm_result[name]['reject']):>5}"
        )
    print("\nMoney scale: 300,000 per full position, one position at a time")
    print(f"{'cand':4} {'yr_med':>6} {'per-year counts':>24} {'single':>10} {'annual':>12} {'vs 360k':>8}")
    for name, summary in summaries.items():
        counts = ",".join(str(summary["capacity"]["per_year"][str(year)]) for year in (*FULL_YEARS, PARTIAL_YEAR))
        print(
            f"{name:4} {summary['capacity']['full_year_median']:>6} {counts:>24} "
            f"{money(summary['money']['single_amount_from_median']):>10} "
            f"{money(summary['money']['annual_amount']):>12} "
            f"{coverage(summary['money']['coverage_ratio']):>8}"
        )
    print("\nCriteria")
    for name, summary in summaries.items():
        print(
            f"{name}: positive={summary['positive_ok']} double={summary['double_positive_ok']} "
            f"sample={summary['sample_ok']} loo={summary['leave_one_year_out_all_positive']} "
            f"holm={summary['holm']['reject']} worth_v2={summary['worth_v2_hypothesis']}"
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Phase-4 candidate net-income comparison (read-only)")
    sub = parser.add_subparsers(dest="command")
    for name in ("selfcheck", "analyze"):
        command = sub.add_parser(name)
        command.add_argument("--events", type=Path, default=DEFAULT_EVENTS)
        command.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)
        if name == "analyze":
            command.add_argument("--out", type=Path, required=True)
            command.add_argument("--confirm-analysis", action="store_true")
    parser.set_defaults(command="selfcheck")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "events"):
        args = argparse.Namespace(command="selfcheck", events=DEFAULT_EVENTS, snapshot=DEFAULT_SNAPSHOT)
    if args.command == "selfcheck":
        return cmd_selfcheck(args)
    return cmd_analyze(args)


if __name__ == "__main__":
    raise SystemExit(main())
