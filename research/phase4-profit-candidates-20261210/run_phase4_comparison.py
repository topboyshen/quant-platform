#!/usr/bin/env python3
"""Phase-4 four-candidate net-income comparison (read-only).

Implements COMPARISON.md:
- C1: v1 allowed weekly-MACD events (281), decision = first allowed date.
- C2: C1 subset with first_level=critical (44), same decision date.
- C3: blocked weekly-MACD events (260), decision = first_decision_date.
- C4: allowed daily-MACD events (1,070) from daily_macd_events.csv.

Primary metric: T+20 week-cluster mean/median net return after costs.
Bootstrap: week-cluster block, 10,000 draws, seed 20261210; p for mean net = 0.
Holm family: C1-C4, alpha=0.05.

This script computes returns only when explicitly run with --confirm-analysis.
It does not modify phase-2/3 files, the snapshot, v1 rules, or production state.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
PHASE3 = REPO_ROOT / "research" / "phase3-quality-20261210"
if str(PHASE3) not in sys.path:
    sys.path.insert(0, str(PHASE3))

import quality_analysis as qa  # noqa: E402

DEFAULT_C4 = Path("/home/quant/quant-runs/phase4-profit-candidates-20261210/daily_macd_events.csv")
DEFAULT_OUT = Path("/home/quant/quant-runs/phase4-profit-candidates-20261210/phase4_comparison.json")
EXPECTED_EVENTS_SHA256 = "bd5b2d47e56bce9f1a632faa2f63c8a32ebef0fe337eaf91a491e1ab5b2a591e"
EXPECTED_C4_SHA256 = "d6b684455db58412f6e56424e312c21fd288ac2b391ad752f12980b7d29b236f"
EXPECTED_COUNTS = {"C1": 281, "C2": 44, "C3": 260, "C4": 1070}
MIN_CLUSTERS = {"C1": 30, "C2": 12, "C3": 12, "C4": 12}
HORIZON = 20
NOTIONAL = 300_000.0
MONTHLY_TARGET = 30_000.0
ANNUAL_TARGET = MONTHLY_TARGET * 12
FULL_YEARS = (2020, 2021, 2022, 2023, 2024, 2025)
PARTIAL_YEAR = 2026
FAMILY = ("C1", "C2", "C3", "C4")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_rows(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def is_true(value) -> bool:
    return str(value).strip().lower() == "true"


def build_candidates(events_rows: list[dict], c4_rows: list[dict]) -> dict[str, list[qa.Event]]:
    c1: list[qa.Event] = []
    c3: list[qa.Event] = []
    for row in events_rows:
        allowed = is_true(row.get("allowed_any"))
        if allowed:
            allowed_dates = tuple(
                sorted(qa.parse_date(item) for item in str(row.get("allowed_dates", "")).split("|") if item.strip())
            )
            if not allowed_dates:
                raise ValueError(f"allowed event without allowed_dates: {row['code']}@{row['data_date']}")
            decision = allowed_dates[0]
        else:
            decision = qa.parse_date(row["first_decision_date"])
            allowed_dates = (decision,)
        event = qa.Event(
            code=str(row["code"]).strip(),
            name=str(row.get("name", "")).strip(),
            sector=str(row.get("sector", "")).strip(),
            data_date=qa.parse_date(row["data_date"]),
            first_decision_date=qa.parse_date(row["first_decision_date"]),
            allowed_dates=allowed_dates,
            first_level=str(row.get("first_level", "")).strip(),
            allowed_first=is_true(row.get("allowed_first")),
        )
        (c1 if allowed else c3).append(event)

    c2 = [event for event in c1 if event.first_level == "critical"]

    c4: list[qa.Event] = []
    for row in c4_rows:
        if not is_true(row.get("allowed_any")):
            continue
        decision = qa.parse_date(row["data_date"])
        c4.append(
            qa.Event(
                code=str(row["code"]).strip(),
                name=str(row.get("name", "")).strip(),
                sector=str(row.get("sector", "")).strip(),
                data_date=decision,
                first_decision_date=qa.parse_date(row.get("first_decision_date") or row["data_date"]),
                allowed_dates=(decision,),
                first_level=str(row.get("first_level", "")).strip(),
                allowed_first=is_true(row.get("allowed_first")),
            )
        )
    return {"C1": c1, "C2": c2, "C3": c3, "C4": c4}


def decision_week(event: qa.Event) -> tuple[str, int, int]:
    day = event.first_allowed_date
    iso = day.isocalendar()
    return (event.code, iso.year, iso.week)


def nonoverlap_counts(results, calendar) -> dict:
    selected = qa.nonoverlap_results(results, HORIZON, "primary", calendar)
    per_year = Counter(item.entry_date.year for item in selected if item.entry_date is not None)
    full = [per_year.get(year, 0) for year in FULL_YEARS]
    return {
        "n_selected": len(selected),
        "per_year": {str(year): per_year.get(year, 0) for year in (*FULL_YEARS, PARTIAL_YEAR)},
        "full_year_median": statistics.median(full) if full else None,
        "full_year_mean": statistics.mean(full) if full else None,
    }


def capacity_counts(results) -> dict:
    matured = [item for item in results if item.status == "matured" and item.entry_date is not None]
    matured.sort(key=lambda item: (item.entry_date, item.event.code, item.event.data_date))
    selected = []
    last_exit = None
    for item in matured:
        if last_exit is None or item.entry_date > last_exit:
            selected.append(item)
            last_exit = item.exit_date
    per_year = Counter(item.entry_date.year for item in selected)
    full = [per_year.get(year, 0) for year in FULL_YEARS]
    return {
        "rule": "one 300k position at a time; earliest entry first; skip signals while a position is open",
        "n_selected": len(selected),
        "per_year": {str(year): per_year.get(year, 0) for year in (*FULL_YEARS, PARTIAL_YEAR)},
        "full_year_median": statistics.median(full) if full else None,
    }


def capacity_compounding(results) -> dict:
    """Compound the net returns of the capacity-selected trades year by year."""
    matured = [
        item
        for item in results
        if item.status == "matured" and item.net is not None and item.entry_date is not None
    ]
    matured.sort(key=lambda item: (item.entry_date, item.event.code, item.event.data_date))
    selected = []
    last_exit = None
    for item in matured:
        if last_exit is None or item.entry_date > last_exit:
            selected.append(item)
            last_exit = item.exit_date
    per_year: dict[int, list[float]] = defaultdict(list)
    for item in selected:
        per_year[item.entry_date.year].append(item.net)
    years = {}
    compound = 1.0
    for year in FULL_YEARS:
        values = per_year.get(year, [])
        if values:
            product = 1.0
            for value in values:
                product *= 1.0 + value
            years[str(year)] = {
                "n_trades": len(values),
                "compounded_return": product - 1.0,
                "profit_300k": (product - 1.0) * NOTIONAL,
            }
            compound *= product
        else:
            years[str(year)] = {"n_trades": 0, "compounded_return": 0.0, "profit_300k": 0.0}
    return {
        "rule": "compound selected trade net returns within each year; one 300k position at a time",
        "years": years,
        "compound_2020_2025": compound - 1.0,
        "annualized_2020_2025": compound ** (1.0 / len(FULL_YEARS)) - 1.0,
        "profit_300k_2020_2025": (compound - 1.0) * NOTIONAL,
        "n_selected": len(selected),
    }


def leave_one_year_out(clusters: list[dict]) -> dict:
    by_year: dict[int, list[float]] = defaultdict(list)
    for cluster in clusters:
        if cluster["net"] is not None:
            by_year[cluster["year"]].append(cluster["net"])
    out = {}
    for year in sorted(by_year):
        remaining = [value for other, values in by_year.items() if other != year for value in values]
        out[str(year)] = statistics.mean(remaining) if remaining else None
    return out


def summarize(name: str, events: list[qa.Event], calendar, bars) -> dict:
    benchmark = bars.get(qa.BENCHMARK_CODE, {})
    primary_results = [qa.horizon_result(event, HORIZON, calendar, bars, benchmark, qa.PRIMARY_COST) for event in events]
    double_results = [qa.horizon_result(event, HORIZON, calendar, bars, benchmark, qa.DOUBLE_COST) for event in events]

    clusters = [cluster for cluster in qa.cluster_results(primary_results, HORIZON, "primary") if cluster["net"] is not None]
    double_clusters = [cluster for cluster in qa.cluster_results(double_results, HORIZON, "double") if cluster["net"] is not None]
    net_values = [cluster["net"] for cluster in clusters]
    excess_values = [cluster["excess"] for cluster in clusters if cluster["excess"] is not None]
    double_net_values = [cluster["net"] for cluster in double_clusters]

    net_mean = qa.bootstrap_stat(net_values, statistics.mean)
    net_median = qa.bootstrap_stat(net_values, statistics.median)
    excess_mean = qa.bootstrap_stat(excess_values, statistics.mean)
    excess_median = qa.bootstrap_stat(excess_values, statistics.median)
    double_mean = qa.bootstrap_stat(double_net_values, statistics.mean)
    double_median = qa.bootstrap_stat(double_net_values, statistics.median)
    loo = leave_one_year_out(clusters)
    years = sorted({cluster["year"] for cluster in clusters})
    mdd_values = [item.mdd for item in primary_results if item.mdd is not None and item.status == "matured"]

    nonoverlap = nonoverlap_counts(primary_results, calendar)
    capacity = capacity_counts(primary_results)
    compounding = capacity_compounding(primary_results)
    single_amount = net_median["value"] * NOTIONAL if net_median["value"] is not None else None
    annual_nonoverlap = (
        nonoverlap["full_year_median"] * single_amount
        if nonoverlap["full_year_median"] is not None and single_amount is not None
        else None
    )
    annual_capacity = (
        capacity["full_year_median"] * single_amount
        if capacity["full_year_median"] is not None and single_amount is not None
        else None
    )

    return {
        "n_events": len(events),
        "n_matured": sum(1 for item in primary_results if item.status == "matured"),
        "n_pending": sum(1 for item in primary_results if item.status == "pending"),
        "n_missing_price": sum(1 for item in primary_results if item.status == "missing_price"),
        "n_clusters": len(clusters),
        "years_with_sample": years,
        "year_clusters": {str(year): sum(1 for cluster in clusters if cluster["year"] == year) for year in years},
        "primary": {
            "mean_net": net_mean["value"],
            "mean_net_ci_low": net_mean["ci_low"],
            "mean_net_ci_high": net_mean["ci_high"],
            "p_two_sided_mean_net": net_mean["p_two_sided"],
            "median_net": net_median["value"],
            "median_net_ci_low": net_median["ci_low"],
            "median_net_ci_high": net_median["ci_high"],
            "net_win_rate": sum(1 for value in net_values if value > 0) / len(net_values) if net_values else None,
        },
        "auxiliary": {
            "mean_excess": excess_mean["value"],
            "mean_excess_ci_low": excess_mean["ci_low"],
            "mean_excess_ci_high": excess_mean["ci_high"],
            "median_excess": excess_median["value"],
            "excess_win_rate": sum(1 for value in excess_values if value > 0) / len(excess_values) if excess_values else None,
            "mdd_mean": statistics.mean(mdd_values) if mdd_values else None,
            "mdd_median": statistics.median(mdd_values) if mdd_values else None,
        },
        "double_cost": {
            "mean_net": double_mean["value"],
            "median_net": double_median["value"],
            "mean_net_ci_low": double_mean["ci_low"],
            "mean_net_ci_high": double_mean["ci_high"],
        },
        "leave_one_year_out_mean": loo,
        "leave_one_year_out_all_positive": all(value is not None and value > 0 for value in loo.values()),
        "nonoverlap_20": nonoverlap,
        "capacity": capacity,
        "compounding": compounding,
        "money": {
            "single_amount_from_median": single_amount,
            "annual_amount_nonoverlap": annual_nonoverlap,
            "coverage_nonoverlap": (annual_nonoverlap / ANNUAL_TARGET) if annual_nonoverlap is not None else None,
            "annual_amount_capacity": annual_capacity,
            "coverage_capacity": (annual_capacity / ANNUAL_TARGET) if annual_capacity is not None else None,
            "monthly_target": MONTHLY_TARGET,
            "annual_target": ANNUAL_TARGET,
        },
        "sample_ok": len(clusters) >= MIN_CLUSTERS[name] and len(years) >= 3,
        "positive_ok": net_mean["value"] > 0 and net_median["value"] > 0,
        "double_positive_ok": double_mean["value"] > 0 and double_median["value"] > 0,
    }


def overlap_matrix(candidates: dict[str, list[qa.Event]]) -> dict:
    keys = {name: {decision_week(event) for event in events} for name, events in candidates.items()}
    out = {}
    for i, left in enumerate(FAMILY):
        for right in FAMILY[i + 1 :]:
            out[f"{left}&{right}"] = len(keys[left] & keys[right])
    return out


def pct(value) -> str:
    return "n/a" if value is None else f"{value * 100:+.4f}%"


def money(value) -> str:
    return "n/a" if value is None else f"{value:+,.0f}"


def print_summary(candidates: dict, holm: dict) -> None:
    print("\nT+20 week-cluster net return after costs (snapshot adj)")
    print(f"{'cand':4} {'events':>6} {'mat':>5} {'clusters':>8} {'mean':>11} {'median':>11} "
          f"{'mean2x':>11} {'med2x':>11} {'p':>7} {'holm':>5} {'worth':>5}")
    for name in FAMILY:
        row = candidates[name]
        print(
            f"{name:4} {row['n_events']:>6} {row['n_matured']:>5} {row['n_clusters']:>8} "
            f"{pct(row['primary']['mean_net']):>11} {pct(row['primary']['median_net']):>11} "
            f"{pct(row['double_cost']['mean_net']):>11} {pct(row['double_cost']['median_net']):>11} "
            f"{row['primary']['p_two_sided_mean_net']:>7.4f} {str(row['holm']['reject']):>5} "
            f"{str(row['worth_v2_hypothesis']):>5}"
        )
    print("\nMoney scale: 300,000 per full position")
    print(f"{'cand':4} {'single':>10} {'nonoverlap/yr':>12} {'annual':>12} {'vs 360k':>8} {'capacity/yr':>12}")
    for name in FAMILY:
        row = candidates[name]
        print(
            f"{name:4} {money(row['money']['single_amount_from_median']):>10} "
            f"{row['nonoverlap_20']['full_year_median']:>12} "
            f"{money(row['money']['annual_amount_nonoverlap']):>12} "
            f"{(row['money']['coverage_nonoverlap'] or 0) * 100:>7.1f}% "
            f"{row['capacity']['full_year_median']:>12}"
        )
    print("\nCapacity-selected trades, compounded within each year (one 300k position at a time)")
    print(f"{'cand':4} {'2020':>10} {'2021':>10} {'2022':>10} {'2023':>10} {'2024':>10} {'2025':>10} {'2020-25':>10} {'ann.':>9}")
    for name in FAMILY:
        row = candidates[name]["compounding"]
        cells = " ".join(
            f"{pct(row['years'][str(year)]['compounded_return']):>10}" for year in FULL_YEARS
        )
        print(f"{name:4} {cells} {pct(row['compound_2020_2025']):>10} {pct(row['annualized_2020_2025']):>9}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase-4 four-candidate comparison (read-only)")
    parser.add_argument("--events", type=Path, default=qa.DEFAULT_EVENTS)
    parser.add_argument("--c4", type=Path, default=DEFAULT_C4)
    parser.add_argument("--snapshot", type=Path, default=qa.DEFAULT_SNAPSHOT)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--confirm-analysis", action="store_true")
    args = parser.parse_args(argv)

    if not args.confirm_analysis:
        print("refusing to run without --confirm-analysis", file=sys.stderr)
        return 2
    if sha256_file(args.snapshot) != qa.EXPECTED_SNAPSHOT_SHA256:
        raise SystemExit("snapshot hash mismatch")
    if sha256_file(args.events) != EXPECTED_EVENTS_SHA256:
        raise SystemExit("events hash mismatch")
    if sha256_file(args.c4) != EXPECTED_C4_SHA256:
        raise SystemExit("C4 event table hash mismatch")

    events_rows = load_rows(args.events)
    c4_rows = load_rows(args.c4)
    candidates = build_candidates(events_rows, c4_rows)
    for name in FAMILY:
        if len(candidates[name]) != EXPECTED_COUNTS[name]:
            raise SystemExit(f"{name} event count {len(candidates[name])} != {EXPECTED_COUNTS[name]}")

    import sqlite3

    connection = sqlite3.connect(f"file:{args.snapshot}?mode=ro", uri=True)
    try:
        calendar = qa.load_calendar(connection)
        bars = qa.load_bars(connection)
    finally:
        connection.close()

    summaries = {name: summarize(name, candidates[name], calendar, bars) for name in FAMILY}
    pvalues = {name: summaries[name]["primary"]["p_two_sided_mean_net"] for name in FAMILY}
    holm = qa.stable_holm(pvalues, family_size=len(FAMILY))
    for name in FAMILY:
        summaries[name]["holm"] = holm[name]
        summaries[name]["worth_v2_hypothesis"] = bool(
            summaries[name]["positive_ok"]
            and summaries[name]["double_positive_ok"]
            and summaries[name]["sample_ok"]
            and summaries[name]["leave_one_year_out_all_positive"]
            and holm[name]["reject"]
        )

    any_worth = any(summaries[name]["worth_v2_hypothesis"] for name in FAMILY)
    conclusion = (
        "至少一个候选达到 v2 假设标准；仍需独立样本确认。"
        if any_worth
        else "4 个候选都不达标；周线 MACD + ETF 这条路本身撑不起覆盖开支的目标。"
    )

    output = {
        "meta": {
            "generated_at": dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(timespec="seconds"),
            "phase3_protocol_sha256": qa.EXPECTED_PROTOCOL_SHA256,
            "events_path": str(args.events),
            "events_sha256": sha256_file(args.events),
            "c4_path": str(args.c4),
            "c4_sha256": sha256_file(args.c4),
            "snapshot_path": str(args.snapshot),
            "snapshot_sha256": sha256_file(args.snapshot),
            "horizon": HORIZON,
            "bootstrap_n": qa.BOOTSTRAP_N,
            "bootstrap_seed": qa.SEED,
            "notional_per_trade": NOTIONAL,
            "monthly_target": MONTHLY_TARGET,
            "annual_target": ANNUAL_TARGET,
            "family": list(FAMILY),
            "min_clusters": MIN_CLUSTERS,
        },
        "candidates": summaries,
        "holm_family": holm,
        "overlap_week_keys": overlap_matrix(candidates),
        "any_worth_v2_hypothesis": any_worth,
        "conclusion": conclusion,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(output, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"analysis written to {args.out}")
    print_summary(summaries, holm)
    print(f"\nconclusion: {conclusion}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
