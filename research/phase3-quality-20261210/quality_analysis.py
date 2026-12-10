#!/usr/bin/env python3
"""Phase-3 quality analysis (read-only) — implements PROTOCOL.md.

Frozen protocol: research/phase3-quality-20261210/PROTOCOL.md
Frozen SHA-256:  f2e10d91fec654d1fee3baa2cd0d2d0706627437e6e528ee6ff1ae57613989ce

Default command is ``selfcheck``: it verifies the protocol hash, snapshot hash,
event counts and calendar coverage, and prints nothing but hashes/counts.
It does NOT compute forward returns.

The ``analyze`` command is the implementation of the frozen protocol. It is
gated behind ``--confirm-analysis`` and requires an explicit ``--out`` path;
running it is a separate authorization. It never modifies PROTOCOL.md,
FREEZE-20261210.json, replay.py, the snapshot, or any production state.

Usage:
    python3 quality_analysis.py selfcheck
    python3 quality_analysis.py analyze --out /path/analysis.json --confirm-analysis
"""

from __future__ import annotations

import argparse
import bisect
import csv
import dataclasses
import datetime as dt
import hashlib
import json
import math
import random
import sqlite3
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
BACKEND = REPO_ROOT / "app" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from qp.signals.universe import TARGETS  # noqa: E402

DEFAULT_PROTOCOL = HERE / "PROTOCOL.md"
DEFAULT_FREEZE = HERE / "FREEZE-20261210.json"
DEFAULT_EVENTS = Path("/home/quant/quant-runs/phase2-longhistory-20261209/run-20261209/events.csv")
DEFAULT_SNAPSHOT = Path("/home/quant/quant-runs/etf-training-20261124/inputs/etf_master.sqlite")

EXPECTED_PROTOCOL_SHA256 = "f2e10d91fec654d1fee3baa2cd0d2d0706627437e6e528ee6ff1ae57613989ce"
EXPECTED_SNAPSHOT_SHA256 = "2a6071dccb5d6b7a0c1fe7c267e2dd5a77bbbb5e20f7a6ad94286e496aad6121"
EXPECTED_EVENTS_ROWS = 541
EXPECTED_ALLOWED_ANY = 281
EXPECTED_ALLOWED_FIRST_LEVEL = {"ok": 208, "growth_blocked": 29, "critical": 44}
EXPECTED_ALL_FIRST_LEVEL = {"ok": 208, "growth_blocked": 39, "critical": 294}
EXPECTED_CALENDAR_OPEN_DAYS = 1663
MISSING_PRICE_EVENT = ("512010", "2021-05-21")

HORIZONS = (5, 10, 20)
BENCHMARK_CODE = "510300"
NOTIONAL = 1_000_000.0
LOT = 100
BOOTSTRAP_N = 10_000
SEED = 20261210
ALPHA = 0.05
CONFIRMATORY_FAMILY = ("full", "ok", "growth_blocked", "critical")
SECTORS = (
    "周期", "商品", "宽基", "情绪", "成长", "消费", "港股",
    "港股科技", "硬科技", "行业", "跨境", "避险", "防御",
)
START = dt.date(2020, 1, 2)
END = dt.date(2026, 11, 13)
BAR_START = "2019-12-01"
BAR_END = "2026-12-31"


# --------------------------------------------------------------------------- basic helpers
def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_date(text: str) -> dt.date:
    return dt.date.fromisoformat(str(text)[:10])


def mean(values):
    return statistics.mean(values) if values else None


def median(values):
    return statistics.median(values) if values else None


def percentile(sorted_values, q: float):
    if not sorted_values:
        return None
    index = int(q * (len(sorted_values) - 1))
    return sorted_values[max(0, min(len(sorted_values) - 1, index))]


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


# --------------------------------------------------------------------------- value objects
@dataclasses.dataclass(frozen=True)
class CostModel:
    name: str
    commission_rate: float
    min_commission: float
    slippage: float
    stamp_duty: float = 0.0


PRIMARY_COST = CostModel("primary", 0.0003, 5.0, 0.0005, 0.0)
DOUBLE_COST = CostModel("double", 0.0006, 10.0, 0.001, 0.0)


@dataclasses.dataclass(frozen=True)
class Event:
    code: str
    name: str
    sector: str
    data_date: dt.date
    first_decision_date: dt.date
    allowed_dates: tuple[dt.date, ...]
    first_level: str
    allowed_first: bool

    @property
    def first_allowed_date(self) -> dt.date:
        return min(self.allowed_dates)

    @property
    def key(self) -> tuple[str, str]:
        return (self.code, self.data_date.isoformat())


@dataclasses.dataclass(frozen=True)
class Bar:
    date: dt.date
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclasses.dataclass
class HorizonResult:
    event: Event
    horizon: int
    cost_name: str
    status: str  # matured / pending / missing_price / unfillable
    entry_date: dt.date | None = None
    exit_date: dt.date | None = None
    entry_price: float | None = None
    exit_price: float | None = None
    gross: float | None = None
    net: float | None = None
    benchmark_net: float | None = None
    excess: float | None = None
    mdd: float | None = None
    benchmark_mdd: float | None = None


# --------------------------------------------------------------------------- inputs
def load_events(path: Path) -> list[Event]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    events: list[Event] = []
    for row in rows:
        if str(row.get("allowed_any", "")).strip().lower() != "true":
            continue
        allowed_dates = tuple(
            sorted(parse_date(item) for item in str(row.get("allowed_dates", "")).split("|") if item.strip())
        )
        if not allowed_dates:
            raise ValueError(f"allowed_any=True but no allowed_dates: {row.get('code')}@{row.get('data_date')}")
        events.append(
            Event(
                code=str(row["code"]).strip(),
                name=str(row.get("name", "")).strip(),
                sector=str(row.get("sector", "")).strip(),
                data_date=parse_date(row["data_date"]),
                first_decision_date=parse_date(row["first_decision_date"]),
                allowed_dates=allowed_dates,
                first_level=str(row.get("first_level", "")).strip(),
                allowed_first=str(row.get("allowed_first", "")).strip().lower() == "true",
            )
        )
    return events


def load_calendar(connection: sqlite3.Connection) -> list[dt.date]:
    rows = connection.execute(
        "select date from calendar where is_open=1 and date between ? and ? order by date",
        (START.isoformat(), END.isoformat()),
    ).fetchall()
    return [parse_date(row[0]) for row in rows]


def load_bars(connection: sqlite3.Connection) -> dict[str, dict[dt.date, Bar]]:
    codes = sorted({target.code for target in TARGETS} | {BENCHMARK_CODE})
    placeholders = ",".join("?" for _ in codes)
    query = f"""
        select b.code, b.date,
               coalesce(a.adj_open, b.open), coalesce(a.adj_high, b.high),
               coalesce(a.adj_low, b.low), coalesce(a.adj_close, b.close),
               b.volume
        from bar b
        left join adjust_factor a on a.code = b.code and a.date = b.date
        where b.code in ({placeholders}) and b.date between ? and ?
        order by b.code, b.date
    """
    rows = connection.execute(query, (*codes, BAR_START, BAR_END)).fetchall()
    bars: dict[str, dict[dt.date, Bar]] = defaultdict(dict)
    for code, day, open_, high, low, close, volume in rows:
        bars[code][parse_date(day)] = Bar(
            date=parse_date(day),
            open=float(open_),
            high=float(high),
            low=float(low),
            close=float(close),
            volume=float(volume),
        )
    return bars


# --------------------------------------------------------------------------- returns / costs
def simulate(entry_price: float, exit_price: float, cost: CostModel) -> dict | None:
    if entry_price is None or exit_price is None or entry_price <= 0 or exit_price <= 0:
        return None
    buy_price = entry_price * (1.0 + cost.slippage)
    shares = math.floor(NOTIONAL / buy_price / LOT) * LOT
    if shares <= 0:
        return None
    buy_amount = shares * buy_price
    buy_fee = max(cost.min_commission, buy_amount * cost.commission_rate)
    cash = NOTIONAL - buy_amount - buy_fee
    sell_price = exit_price * (1.0 - cost.slippage)
    sell_amount = shares * sell_price
    sell_fee = max(cost.min_commission, sell_amount * cost.commission_rate)
    final = cash + sell_amount - sell_fee
    return {
        "shares": shares,
        "buy_amount": buy_amount,
        "buy_fee": buy_fee,
        "sell_amount": sell_amount,
        "sell_fee": sell_fee,
        "net": final / NOTIONAL - 1.0,
    }


def mdd_for(
    code_bars: dict[dt.date, Bar],
    calendar: list[dt.date],
    entry_index: int,
    exit_index: int,
    entry_price: float,
) -> float | None:
    if entry_price is None or entry_price <= 0:
        return None
    peak = float(entry_price)
    mdd = 0.0
    seen = False
    for day in calendar[entry_index : exit_index + 1]:
        bar = code_bars.get(day)
        if bar is None or bar.close is None or bar.close <= 0:
            continue
        seen = True
        peak = max(peak, bar.close)
        mdd = max(mdd, (peak - bar.close) / peak)
    return mdd if seen else None


def horizon_result(
    event: Event,
    horizon: int,
    calendar: list[dt.date],
    bars: dict[str, dict[dt.date, Bar]],
    benchmark_bars: dict[dt.date, Bar],
    cost: CostModel,
) -> HorizonResult:
    entry_index = bisect.bisect_right(calendar, event.first_allowed_date)
    if entry_index >= len(calendar):
        return HorizonResult(event, horizon, cost.name, "pending")
    exit_index = entry_index + horizon - 1
    if exit_index >= len(calendar):
        return HorizonResult(event, horizon, cost.name, "pending")

    entry_date = calendar[entry_index]
    exit_date = calendar[exit_index]
    code_bars = bars.get(event.code, {})
    entry_bar = code_bars.get(entry_date)
    exit_bar = code_bars.get(exit_date)
    if entry_bar is None or exit_bar is None:
        return HorizonResult(
            event, horizon, cost.name, "missing_price", entry_date=entry_date, exit_date=exit_date
        )

    entry_price = float(entry_bar.open)
    exit_price = float(exit_bar.close)
    simulation = simulate(entry_price, exit_price, cost)
    if simulation is None:
        return HorizonResult(
            event, horizon, cost.name, "unfillable", entry_date=entry_date, exit_date=exit_date,
            entry_price=entry_price, exit_price=exit_price,
        )

    benchmark_entry = benchmark_bars.get(entry_date)
    benchmark_exit = benchmark_bars.get(exit_date)
    benchmark_net = None
    benchmark_mdd = None
    if benchmark_entry is not None and benchmark_exit is not None:
        benchmark_simulation = simulate(benchmark_entry.open, benchmark_exit.close, cost)
        if benchmark_simulation is not None:
            benchmark_net = benchmark_simulation["net"]
            benchmark_mdd = mdd_for(
                benchmark_bars, calendar, entry_index, exit_index, float(benchmark_entry.open)
            )

    mdd = mdd_for(code_bars, calendar, entry_index, exit_index, entry_price)
    return HorizonResult(
        event=event,
        horizon=horizon,
        cost_name=cost.name,
        status="matured" if benchmark_net is not None else "missing_benchmark",
        entry_date=entry_date,
        exit_date=exit_date,
        entry_price=entry_price,
        exit_price=exit_price,
        gross=exit_price / entry_price - 1.0,
        net=simulation["net"],
        benchmark_net=benchmark_net,
        excess=(simulation["net"] - benchmark_net) if benchmark_net is not None else None,
        mdd=mdd,
        benchmark_mdd=benchmark_mdd,
    )


def compute_results(
    events: list[Event],
    calendar: list[dt.date],
    bars: dict[str, dict[dt.date, Bar]],
    costs: tuple[CostModel, ...] = (PRIMARY_COST, DOUBLE_COST),
) -> list[HorizonResult]:
    benchmark_bars = bars.get(BENCHMARK_CODE, {})
    results: list[HorizonResult] = []
    for event in events:
        for cost in costs:
            for horizon in HORIZONS:
                results.append(horizon_result(event, horizon, calendar, bars, benchmark_bars, cost))
    return results


# --------------------------------------------------------------------------- clusters
def week_key(day: dt.date) -> tuple[int, int]:
    iso = day.isocalendar()
    return (iso.year, iso.week)


def cluster_results(
    results: list[HorizonResult],
    horizon: int,
    cost_name: str,
) -> list[dict]:
    groups: dict[tuple[int, int], list[HorizonResult]] = defaultdict(list)
    for result in results:
        if result.horizon != horizon or result.cost_name != cost_name:
            continue
        groups[week_key(result.event.first_allowed_date)].append(result)

    clusters: list[dict] = []
    for key, items in sorted(groups.items()):
        matured = [item for item in items if item.status == "matured" and item.net is not None]
        excess_values = [item.excess for item in matured if item.excess is not None]
        mdd_values = [item.mdd for item in matured if item.mdd is not None]
        clusters.append(
            {
                "week": key,
                "year": min(item.event.first_allowed_date.year for item in items),
                "n_events": len(items),
                "n_matured": len(matured),
                "net": mean([item.net for item in matured]) if matured else None,
                "excess": mean(excess_values) if excess_values else None,
                "mdd": mean(mdd_values) if mdd_values else None,
                "items": items,
            }
        )
    return clusters


def bootstrap_stat(values: list[float], stat, n: int = BOOTSTRAP_N, seed: int = SEED) -> dict:
    if not values:
        return {"n": 0, "value": None, "ci_low": None, "ci_high": None, "p_two_sided": None}
    value = stat(values)
    if len(values) < 2:
        return {"n": len(values), "value": value, "ci_low": None, "ci_high": None, "p_two_sided": None}
    rng = random.Random(seed)
    draws: list[float] = []
    for _ in range(n):
        sample = [values[rng.randrange(len(values))] for _ in range(len(values))]
        draws.append(stat(sample))
    draws.sort()
    p_le = sum(1 for draw in draws if draw <= 0) / n
    p_ge = sum(1 for draw in draws if draw >= 0) / n
    return {
        "n": len(values),
        "value": value,
        "ci_low": percentile(draws, 0.025),
        "ci_high": percentile(draws, 0.975),
        "p_two_sided": min(1.0, 2.0 * min(p_le, p_ge)),
    }


def cluster_metrics(clusters: list[dict]) -> dict:
    net_values = [cluster["net"] for cluster in clusters if cluster["net"] is not None]
    excess_values = [cluster["excess"] for cluster in clusters if cluster["excess"] is not None]
    mdd_values = [cluster["mdd"] for cluster in clusters if cluster["mdd"] is not None]
    net_mean = bootstrap_stat(net_values, statistics.mean)
    net_median = bootstrap_stat(net_values, statistics.median)
    excess_mean = bootstrap_stat(excess_values, statistics.mean)
    excess_median = bootstrap_stat(excess_values, statistics.median)
    return {
        "n_clusters": len(clusters),
        "n_usable_clusters": len(excess_values),
        "n_events": sum(cluster["n_events"] for cluster in clusters),
        "n_matured": sum(cluster["n_matured"] for cluster in clusters),
        "mean_net": net_mean["value"],
        "median_net": net_median["value"],
        "mean_net_ci_low": net_mean["ci_low"],
        "mean_net_ci_high": net_mean["ci_high"],
        "mean_excess": excess_mean["value"],
        "median_excess": excess_median["value"],
        "mean_excess_ci_low": excess_mean["ci_low"],
        "mean_excess_ci_high": excess_mean["ci_high"],
        "mean_excess_p": excess_mean["p_two_sided"],
        "median_excess_ci_low": excess_median["ci_low"],
        "median_excess_ci_high": excess_median["ci_high"],
        "excess_win_rate": (
            sum(1 for value in excess_values if value > 0) / len(excess_values) if excess_values else None
        ),
        "net_win_rate": (
            sum(1 for value in net_values if value > 0) / len(net_values) if net_values else None
        ),
        "mdd_mean": mean(mdd_values),
        "mdd_median": median(mdd_values),
        "sample_years": sorted({cluster["year"] for cluster in clusters if cluster["excess"] is not None}),
        "annual_median_excess": annual_median_excess(clusters),
    }


def annual_median_excess(clusters: list[dict]) -> dict[str, float | None]:
    years = sorted({cluster["year"] for cluster in clusters})
    out: dict[str, float | None] = {}
    for year in years:
        values = [
            cluster["excess"]
            for cluster in clusters
            if cluster["year"] == year and cluster["excess"] is not None
        ]
        out[str(year)] = median(values)
    return out


def event_metrics(results: list[HorizonResult]) -> dict:
    net_values = [result.net for result in results if result.status == "matured" and result.net is not None]
    excess_values = [result.excess for result in results if result.excess is not None]
    mdd_values = [result.mdd for result in results if result.mdd is not None]
    net_mean = bootstrap_stat(net_values, statistics.mean)
    net_median = bootstrap_stat(net_values, statistics.median)
    excess_mean = bootstrap_stat(excess_values, statistics.mean)
    excess_median = bootstrap_stat(excess_values, statistics.median)
    return {
        "n_events": len(results),
        "n_matured": len(net_values),
        "mean_net": net_mean["value"],
        "median_net": net_median["value"],
        "mean_net_ci_low": net_mean["ci_low"],
        "mean_net_ci_high": net_mean["ci_high"],
        "mean_excess": excess_mean["value"],
        "median_excess": excess_median["value"],
        "mean_excess_ci_low": excess_mean["ci_low"],
        "mean_excess_ci_high": excess_mean["ci_high"],
        "mean_excess_p": excess_mean["p_two_sided"],
        "median_excess_ci_low": excess_median["ci_low"],
        "median_excess_ci_high": excess_median["ci_high"],
        "excess_win_rate": (
            sum(1 for value in excess_values if value > 0) / len(excess_values) if excess_values else None
        ),
        "net_win_rate": (
            sum(1 for value in net_values if value > 0) / len(net_values) if net_values else None
        ),
        "mdd_mean": mean(mdd_values),
        "mdd_median": median(mdd_values),
    }


def nonoverlap_results(
    results: list[HorizonResult],
    horizon: int,
    cost_name: str,
    calendar: list[dt.date],
) -> list[HorizonResult]:
    by_code: dict[str, list[HorizonResult]] = defaultdict(list)
    for result in results:
        if result.horizon == horizon and result.cost_name == cost_name:
            by_code[result.event.code].append(result)
    selected: list[HorizonResult] = []
    for code, items in by_code.items():
        items.sort(key=lambda item: item.event.first_allowed_date)
        last_entry_index = -10**9
        for item in items:
            entry_index = bisect.bisect_right(calendar, item.event.first_allowed_date)
            if entry_index >= last_entry_index + horizon:
                selected.append(item)
                last_entry_index = entry_index
    return selected


def episode_results(
    results: list[HorizonResult],
    horizon: int,
    cost_name: str,
    calendar: list[dt.date],
) -> list[HorizonResult]:
    by_code: dict[str, list[HorizonResult]] = defaultdict(list)
    for result in results:
        if result.horizon == horizon and result.cost_name == cost_name:
            by_code[result.event.code].append(result)
    selected: list[HorizonResult] = []
    for code, items in by_code.items():
        items.sort(key=lambda item: item.event.first_allowed_date)
        last_index = None
        for item in items:
            index = bisect.bisect_right(calendar, item.event.first_allowed_date)
            if last_index is None or index - last_index >= 20:
                selected.append(item)
            last_index = index
    return selected


# --------------------------------------------------------------------------- slices / stability
def slice_events(events: list[Event], predicate) -> list[Event]:
    return [event for event in events if predicate(event)]


def slice_metrics(
    events: list[Event],
    horizon: int,
    cost_name: str,
    calendar: list[dt.date],
    bars: dict[str, dict[dt.date, Bar]],
) -> dict:
    subset = [event for event in events]
    benchmark_bars = bars.get(BENCHMARK_CODE, {})
    results: list[HorizonResult] = []
    for event in subset:
        results.append(horizon_result(event, horizon, calendar, bars, benchmark_bars, PRIMARY_COST if cost_name == "primary" else DOUBLE_COST))
    clusters = cluster_results(results, horizon, cost_name)
    return cluster_metrics(clusters)


def stability_checks(
    events: list[Event],
    calendar: list[dt.date],
    bars: dict[str, dict[dt.date, Bar]],
) -> dict:
    benchmark_bars = bars.get(BENCHMARK_CODE, {})
    results = [horizon_result(event, 20, calendar, bars, benchmark_bars, PRIMARY_COST) for event in events]
    clusters = cluster_results(results, 20, "primary")
    annual = annual_median_excess(clusters)
    sample_years = sorted({cluster["year"] for cluster in clusters if cluster["excess"] is not None})
    positive_years = sorted(
        year for year, value in annual.items() if value is not None and value > 0
    )

    leave_one_year = {}
    for year in sample_years:
        values = [
            cluster["excess"]
            for cluster in clusters
            if cluster["year"] != year and cluster["excess"] is not None
        ]
        leave_one_year[str(year)] = mean(values)

    leave_one_sector = {}
    for sector in SECTORS:
        filtered_events = [event for event in events if event.sector != sector]
        filtered_results = [
            horizon_result(event, 20, calendar, bars, benchmark_bars, PRIMARY_COST)
            for event in filtered_events
        ]
        filtered_clusters = cluster_results(filtered_results, 20, "primary")
        values = [cluster["excess"] for cluster in filtered_clusters if cluster["excess"] is not None]
        leave_one_sector[sector] = mean(values)

    annual_ok = len(positive_years) >= 4
    leave_one_year_ok = all(value is not None and value > 0 for value in leave_one_year.values())
    leave_one_sector_ok = all(value is not None and value > 0 for value in leave_one_sector.values())
    return {
        "annual_median_excess": annual,
        "sample_years": sample_years,
        "positive_years": positive_years,
        "annual_rule_ok": annual_ok,
        "leave_one_year_out": leave_one_year,
        "leave_one_year_out_ok": leave_one_year_ok,
        "leave_one_sector_out": leave_one_sector,
        "leave_one_sector_out_ok": leave_one_sector_ok,
        "all_ok": annual_ok and leave_one_year_ok and leave_one_sector_ok,
    }


def stable_holm(pvalues: dict[str, float | None], family_size: int = 4) -> dict:
    items = [(name, value) for name, value in pvalues.items() if value is not None]
    ordered = sorted(items, key=lambda item: item[1])
    out: dict[str, dict] = {}
    stopped = False
    for index, (name, value) in enumerate(ordered):
        threshold = ALPHA / (family_size - index)
        reject = (not stopped) and value <= threshold
        if not reject:
            stopped = True
        out[name] = {"p": value, "threshold": threshold, "reject": reject}
    for name, value in pvalues.items():
        if value is None:
            out[name] = {"p": None, "threshold": None, "reject": False}
    return out


def term_structure_inconsistent(t5: dict, t10: dict) -> bool:
    required = (t5["mean_excess"], t5["median_excess"], t10["mean_excess"], t10["median_excess"])
    if any(value is None for value in required):
        return True
    return all(value <= 0 for value in required)


def classify(
    *,
    full: dict,
    double: dict,
    t5: dict,
    t10: dict,
    holm_reject: bool,
    stability: dict,
    min_clusters: int = 30,
    min_years: int = 3,
) -> dict:
    sample_ok = full["n_usable_clusters"] >= min_clusters and len(full["sample_years"]) >= min_years
    if not sample_ok:
        return {
            "base": "insufficient",
            "reason": "sample",
            "final": "insufficient",
            "readings": None,
        }
    if full["mean_excess"] is None or full["median_excess"] is None:
        return {"base": "insufficient", "reason": "no_data", "final": "insufficient", "readings": None}
    if full["mean_excess"] <= 0 or full["median_excess"] <= 0:
        return {
            "base": "quality_fails",
            "reason": "mean_or_median_excess_nonpositive",
            "final": "quality_fails",
            "readings": None,
        }
    if (
        double["mean_excess"] is None
        or double["median_excess"] is None
        or double["mean_excess"] <= 0
        or double["median_excess"] <= 0
    ):
        return {
            "base": "quality_fails",
            "reason": "double_cost_nonpositive",
            "final": "quality_fails",
            "readings": None,
        }
    if full["mean_excess_ci_low"] is None or full["mean_excess_ci_low"] <= 0:
        base, reason = "insufficient", "ci_includes_zero"
    elif full["mean_net"] is None or full["median_net"] is None or full["mean_net"] <= 0 or full["median_net"] <= 0:
        base, reason = "relative_only", "absolute_nonpositive"
    elif term_structure_inconsistent(t5, t10):
        base, reason = "insufficient", "term_structure"
    elif full["excess_win_rate"] is None or full["excess_win_rate"] <= 0.5:
        base, reason = "insufficient", "excess_win_rate"
    elif not holm_reject:
        base, reason = "insufficient", "holm"
    else:
        base, reason = "quality_holds_pending_stability", None

    if base == "quality_fails":
        return {"base": base, "reason": reason, "final": base, "readings": None}
    if stability["all_ok"]:
        final = "quality_holds" if base == "quality_holds_pending_stability" else base
        return {"base": base, "reason": reason, "final": final, "readings": None}
    if base == "quality_holds_pending_stability":
        return {
            "base": base,
            "reason": reason,
            "final": "stability_classification_unresolved",
            "readings": {
                "section_2_2": "insufficient",
                "section_8_1": "quality_fails",
            },
        }
    return {"base": base, "reason": reason, "final": base, "readings": None}


# --------------------------------------------------------------------------- commands
def cmd_selfcheck(args) -> int:
    protocol_sha = sha256_file(args.protocol)
    if protocol_sha != EXPECTED_PROTOCOL_SHA256:
        log(f"protocol hash mismatch: {protocol_sha} != {EXPECTED_PROTOCOL_SHA256}")
        return 2
    freeze = json.loads(args.freeze.read_text(encoding="utf-8"))
    freeze_sha = freeze.get("protocol_sha256")
    if freeze_sha != protocol_sha:
        log(f"freeze protocol hash mismatch: {freeze_sha} != {protocol_sha}")
        return 2
    snapshot_sha = sha256_file(args.snapshot)
    if snapshot_sha != EXPECTED_SNAPSHOT_SHA256:
        log(f"snapshot hash mismatch: {snapshot_sha} != {EXPECTED_SNAPSHOT_SHA256}")
        return 2

    with args.events.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    allowed = [row for row in rows if str(row.get("allowed_any", "")).strip().lower() == "true"]
    allowed_levels = Counter(str(row.get("first_level", "")).strip() for row in allowed)
    all_levels = Counter(str(row.get("first_level", "")).strip() for row in rows)
    missing_present = any(
        str(row.get("code", "")).strip() == MISSING_PRICE_EVENT[0]
        and str(row.get("data_date", "")).strip() == MISSING_PRICE_EVENT[1]
        for row in allowed
    )

    connection = sqlite3.connect(f"file:{args.snapshot}?mode=ro", uri=True)
    try:
        calendar_days = connection.execute(
            "select count(*) from calendar where is_open=1 and date between ? and ?",
            (START.isoformat(), END.isoformat()),
        ).fetchone()[0]
        null_adj_open, null_adj_close = connection.execute(
            "select sum(case when adj_open is null then 1 else 0 end), "
            "sum(case when adj_close is null then 1 else 0 end) from adjust_factor"
        ).fetchone()
    finally:
        connection.close()

    print(f"protocol_sha256: {protocol_sha}")
    print(f"protocol_sha256_expected: {EXPECTED_PROTOCOL_SHA256}")
    print(f"protocol_match: {protocol_sha == EXPECTED_PROTOCOL_SHA256}")
    print(f"freeze_protocol_sha256: {freeze_sha}")
    print(f"freeze_match: {freeze_sha == protocol_sha}")
    print(f"snapshot_sha256: {snapshot_sha}")
    print(f"snapshot_match: {snapshot_sha == EXPECTED_SNAPSHOT_SHA256}")
    print(f"events_csv_sha256: {sha256_file(args.events)}")
    print(f"events_rows: {len(rows)}")
    print(f"allowed_any: {len(allowed)}")
    print(
        "allowed_first_level: "
        f"ok={allowed_levels.get('ok', 0)}, "
        f"growth_blocked={allowed_levels.get('growth_blocked', 0)}, "
        f"critical={allowed_levels.get('critical', 0)}"
    )
    print(
        "all_first_level: "
        f"ok={all_levels.get('ok', 0)}, "
        f"growth_blocked={all_levels.get('growth_blocked', 0)}, "
        f"critical={all_levels.get('critical', 0)}"
    )
    print(f"missing_price_event_present: {missing_present}")
    print(f"calendar_open_days: {calendar_days}")
    print(f"adjust_factor_null_adj_open: {null_adj_open or 0}")
    print(f"adjust_factor_null_adj_close: {null_adj_close or 0}")

    checks = [
        len(rows) == EXPECTED_EVENTS_ROWS,
        len(allowed) == EXPECTED_ALLOWED_ANY,
        allowed_levels.get("ok", 0) == EXPECTED_ALLOWED_FIRST_LEVEL["ok"],
        allowed_levels.get("growth_blocked", 0) == EXPECTED_ALLOWED_FIRST_LEVEL["growth_blocked"],
        allowed_levels.get("critical", 0) == EXPECTED_ALLOWED_FIRST_LEVEL["critical"],
        all_levels.get("ok", 0) == EXPECTED_ALL_FIRST_LEVEL["ok"],
        all_levels.get("growth_blocked", 0) == EXPECTED_ALL_FIRST_LEVEL["growth_blocked"],
        all_levels.get("critical", 0) == EXPECTED_ALL_FIRST_LEVEL["critical"],
        missing_present,
        calendar_days == EXPECTED_CALENDAR_OPEN_DAYS,
    ]
    if not all(checks):
        log("selfcheck FAILED: one or more input counts do not match the frozen protocol")
        return 2
    log("selfcheck PASS (hashes and event counts only; no returns computed)")
    return 0


def cmd_analyze(args) -> int:
    if not args.confirm_analysis:
        log("refusing to analyze: pass --confirm-analysis (separate authorization required)")
        return 2
    protocol_sha = sha256_file(args.protocol)
    if protocol_sha != EXPECTED_PROTOCOL_SHA256:
        log(f"protocol hash mismatch: {protocol_sha} != {EXPECTED_PROTOCOL_SHA256}")
        return 2
    freeze = json.loads(args.freeze.read_text(encoding="utf-8"))
    if freeze.get("protocol_sha256") != protocol_sha:
        log(f"freeze protocol hash mismatch: {freeze.get('protocol_sha256')} != {protocol_sha}")
        return 2
    snapshot_sha = sha256_file(args.snapshot)
    if snapshot_sha != EXPECTED_SNAPSHOT_SHA256:
        log(f"snapshot hash mismatch: {snapshot_sha} != {EXPECTED_SNAPSHOT_SHA256}")
        return 2

    events = load_events(args.events)
    connection = sqlite3.connect(f"file:{args.snapshot}?mode=ro", uri=True)
    try:
        calendar = load_calendar(connection)
        bars = load_bars(connection)
    finally:
        connection.close()

    results = compute_results(events, calendar, bars)
    primary20 = cluster_results(results, 20, "primary")
    full20 = cluster_metrics(primary20)
    double20 = cluster_metrics(cluster_results(results, 20, "double"))
    t5 = cluster_metrics(cluster_results(results, 5, "primary"))
    t10 = cluster_metrics(cluster_results(results, 10, "primary"))
    stability = stability_checks(events, calendar, bars)
    nonoverlap = {
        f"h{horizon}": event_metrics(nonoverlap_results(results, horizon, "primary", calendar))
        for horizon in HORIZONS
    }
    episode = {
        f"h{horizon}": event_metrics(episode_results(results, horizon, "primary", calendar))
        for horizon in HORIZONS
    }

    timing = {}
    for name, predicate in (
        ("full", lambda event: True),
        ("ok", lambda event: event.first_level == "ok"),
        ("growth_blocked", lambda event: event.first_level == "growth_blocked"),
        ("critical", lambda event: event.first_level == "critical"),
    ):
        subset = [event for event in events if predicate(event)]
        horizon_metrics = {}
        for horizon in HORIZONS:
            horizon_results = [
                horizon_result(event, horizon, calendar, bars, bars.get(BENCHMARK_CODE, {}), PRIMARY_COST)
                for event in subset
            ]
            horizon_metrics[f"h{horizon}"] = cluster_metrics(
                cluster_results(horizon_results, horizon, "primary")
            )
        double_results = [
            horizon_result(event, 20, calendar, bars, bars.get(BENCHMARK_CODE, {}), DOUBLE_COST)
            for event in subset
        ]
        timing[name] = {
            "n_events": len(subset),
            **horizon_metrics,
            "h20_double_cost": cluster_metrics(cluster_results(double_results, 20, "double")),
            "stability": stability_checks(subset, calendar, bars),
        }
    pvalues = {
        name: (
            timing[name]["h20"]["mean_excess_p"]
            if timing[name]["h20"]["n_usable_clusters"] >= 12
            and len(timing[name]["h20"]["sample_years"]) >= 3
            else None
        )
        for name in CONFIRMATORY_FAMILY
    }
    holm = stable_holm(pvalues, family_size=len(CONFIRMATORY_FAMILY))
    for name in CONFIRMATORY_FAMILY:
        timing[name]["holm"] = holm.get(name)
        timing[name]["base_classification"] = (
            classify(
                full=timing[name]["h20"],
                double=timing[name]["h20_double_cost"],
                t5=timing[name]["h5"],
                t10=timing[name]["h10"],
                holm_reject=bool(holm.get(name, {}).get("reject")),
                stability=timing[name]["stability"],
                min_clusters=12,
            )
            if name != "full"
            else None
        )

    sector_rows = {}
    for sector in SECTORS:
        subset = [event for event in events if event.sector == sector]
        sector_rows[sector] = {
            "n_events": len(subset),
            **cluster_metrics(
                cluster_results(
                    [
                        horizon_result(event, 20, calendar, bars, bars.get(BENCHMARK_CODE, {}), PRIMARY_COST)
                        for event in subset
                    ],
                    20,
                    "primary",
                )
            ),
            "exploratory": True,
        }
    sector_pvalues = {name: row["mean_excess_p"] for name, row in sector_rows.items()}
    sector_holm = stable_holm(sector_pvalues, family_size=len(SECTORS))
    for name, row in sector_rows.items():
        row["sample_ok"] = row["n_usable_clusters"] >= 12 and len(row["sample_years"]) >= 3
        row["holm"] = sector_holm.get(name)

    annual_medians = annual_median_excess(primary20)
    year_rows = {}
    for year in range(2020, 2027):
        clusters_year = [cluster for cluster in primary20 if cluster["year"] == year]
        if not clusters_year or annual_medians.get(str(year)) is None:
            year_rows[str(year)] = {"no_sample": True, "partial": year == 2026}
        else:
            year_rows[str(year)] = {
                "median_excess": annual_medians[str(year)],
                "n_clusters": len(clusters_year),
                "partial": year == 2026,
            }

    classification = classify(
        full=full20,
        double=double20,
        t5=t5,
        t10=t10,
        holm_reject=bool(holm.get("full", {}).get("reject")),
        stability=stability,
    )

    output = {
        "meta": {
            "generated_at": dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(timespec="seconds"),
            "protocol_sha256": protocol_sha,
            "freeze_path": str(args.freeze),
            "freeze_sha256": sha256_file(args.freeze),
            "snapshot_sha256": snapshot_sha,
            "events_path": str(args.events),
            "events_sha256": sha256_file(args.events),
            "bootstrap_n": BOOTSTRAP_N,
            "seed": SEED,
            "horizons": list(HORIZONS),
            "benchmark": BENCHMARK_CODE,
            "costs": [dataclasses.asdict(PRIMARY_COST), dataclasses.asdict(DOUBLE_COST)],
        },
        "inputs": {
            "events_rows": len(events),
            "calendar_open_days": len(calendar),
            "first_level_counts": dict(Counter(event.first_level for event in events)),
        },
        "full_sample": {
            "h5": t5,
            "h10": t10,
            "h20": full20,
            "h20_double_cost": double20,
            "nonoverlap": nonoverlap,
            "episode": episode,
        },
        "timing_slices": timing,
        "sectors": sector_rows,
        "sector_holm": sector_holm,
        "years": year_rows,
        "stability": stability,
        "classification": classification,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(output, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    log(f"analysis written to {args.out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Phase-3 quality analysis (read-only)")
    sub = parser.add_subparsers(dest="command")
    for name in ("selfcheck", "analyze"):
        command = sub.add_parser(name)
        command.add_argument("--protocol", type=Path, default=DEFAULT_PROTOCOL)
        command.add_argument("--freeze", type=Path, default=DEFAULT_FREEZE)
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
    if not hasattr(args, "protocol"):
        return cmd_selfcheck(
            argparse.Namespace(
                protocol=DEFAULT_PROTOCOL,
                freeze=DEFAULT_FREEZE,
                events=DEFAULT_EVENTS,
                snapshot=DEFAULT_SNAPSHOT,
            )
        )
    if args.command == "selfcheck":
        return cmd_selfcheck(args)
    return cmd_analyze(args)


if __name__ == "__main__":
    raise SystemExit(main())
