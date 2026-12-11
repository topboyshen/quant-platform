#!/usr/bin/env python3
"""C13 rotation read-only historical evaluation (default 2020-01-02..2026-11-13).

Rule frozen as in ``qp-rotation.v1``: 250-session momentum, Top 8 equal weight,
rebalance every 20 open sessions, signal at close, execute at next open.
Compare Top 8 to equal weights on the same signal-day pool. Keep the historical
liquidity-only equal weights as a separate, broader comparison.

``--start`` / ``--end`` allow the 2015-2019 backfill. Before 2020 the qp calendar
has no rows, so the calendar is derived from 510300 bar dates; from 2020 the qp
calendar is used. A strict 250/8/20 evaluation needs at least 8 eligible ETFs
at every rebalance. Historical start dates must pass the same calendar check.

Differences from the live shadow, disclosed in the output:
- prices are the snapshot's adjusted open/close (total-return basis), not the
  shadow's raw prices;
- the current 40-ETF pool is used, so pre-2020 results carry survivorship bias.

Read-only: no production writes, no v1 changes, no deployment, no notifications.

Usage:
    python3 c13_evaluation.py selfcheck
    python3 c13_evaluation.py analyze --out /path/result.json --confirm-analysis
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import sqlite3
import statistics
import sys
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
PHASE3 = REPO_ROOT / "research" / "phase3-quality-20261210"
if str(PHASE3) not in sys.path:
    sys.path.insert(0, str(PHASE3))

import quality_analysis as qa  # noqa: E402

DEFAULT_SNAPSHOT = qa.DEFAULT_SNAPSHOT
EXPECTED_SNAPSHOT_SHA256 = qa.EXPECTED_SNAPSHOT_SHA256
BENCHMARK = "510300"
LOOKBACK = 250
TOP_K = 8
REBALANCE = 20
INITIAL = 1_000_000.0
COMMISSION = 0.0003
MIN_COMMISSION = 5.0
SLIPPAGE = 0.0005
LOT = 100
MIN_AMOUNT = 5_000_000.0
START = qa.START  # 2020-01-02
END = qa.END  # 2026-11-13
QP_CALENDAR_START = dt.date(2020, 1, 1)
NOTIONAL = 300_000.0
ANNUAL_TARGET = 360_000.0


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def valid_price(value: float | None) -> bool:
    return value is not None and 0 < value < math.inf


def load_bars(connection: sqlite3.Connection) -> dict[str, list[dict]]:
    codes = sorted({target.code for target in qa.TARGETS} | {BENCHMARK})
    placeholders = ",".join("?" for _ in codes)
    query = f"""
        select b.code, b.date,
               case when a.code is null then b.open else a.adj_open end as open,
               case when a.code is null then b.close else a.adj_close end as close,
               b.volume, b.amount
        from bar b
        left join adjust_factor a on a.code = b.code and a.date = b.date
        where b.code in ({placeholders}) and b.date between ? and ?
        order by b.code, b.date
    """
    rows = connection.execute(query, (*codes, "2013-01-01", "2026-12-31")).fetchall()
    bars: dict[str, list[dict]] = defaultdict(list)
    for code, day, open_, close, volume, amount in rows:
        if open_ is None or not valid_price(float(open_)):
            continue
        # A missing close cannot cancel the earlier opening auction.
        close = float(close) if close is not None else None
        bars[code].append(
            {
                "date": qa.parse_date(day),
                "open": float(open_),
                "close": close if valid_price(close) else None,
                "volume": float(volume or 0),
                "amount": float(amount or 0),
            }
        )
    return dict(bars)


def index_bars(bars: dict[str, list[dict]]) -> dict[str, dict]:
    indices = {}
    for code, series in bars.items():
        dates = [bar["date"] for bar in series]
        if dates != sorted(set(dates)):
            raise ValueError(f"duplicate or unordered quotes for {code}")
        indices[code] = {"dates": dates, "idx": {day: i for i, day in enumerate(dates)}}
    return indices


def build_calendar(connection: sqlite3.Connection, start: dt.date, end: dt.date) -> tuple[list[dt.date], str]:
    """Use the derived 510300 bar calendar before 2020 and the qp calendar from 2020."""
    qp = qa.load_calendar(connection)
    if start >= QP_CALENDAR_START:
        return [day for day in qp if start <= day <= end], "qp_calendar"
    cutoff = min(end, QP_CALENDAR_START - dt.timedelta(days=1))
    derived = [
        qa.parse_date(row[0])
        for row in connection.execute(
            "select date from bar where code=? and date between ? and ? and volume>0 order by date",
            (BENCHMARK, start.isoformat(), cutoff.isoformat()),
        )
    ]
    calendar = derived + [day for day in qp if day <= end]
    return calendar, "510300_bar_dates_before_2020 + qp_calendar_2020_on"


class SignalPool(NamedTuple):
    ranked: tuple[tuple[float, str], ...]
    broad: tuple[str, ...]

    def top(self, count: int) -> list[dict]:
        return [{"code": code, "score": score, "weight": 1.0 / count} for score, code in self.ranked[:count]]

    def codes(self, *, broad=False) -> tuple[str, ...]:
        return self.broad if broad else tuple(sorted(code for _, code in self.ranked))

    def equal_weights(self, *, broad=False) -> dict[str, float]:
        codes = self.codes(broad=broad)
        return {code: 1.0 / len(codes) for code in codes}


def signal_pool(bars, indices, day, *, lookback=LOOKBACK, sessions=None) -> SignalPool:
    """Form both universes from information available at the signal close."""
    if sessions is None:
        sessions = sorted({d for index in indices.values() for d in index["dates"] if d <= day})
    end = bisect_right(sessions, day)
    expected = sessions[max(0, end - lookback - 1) : end]
    ranked = []
    broad = []
    for code, series in bars.items():
        j = indices[code]["idx"].get(day)
        if j is None or j < 19 or not valid_price(series[j]["close"]):
            continue
        window = series[j - 19 : j + 1]
        if any(not valid_price(bar["close"]) for bar in window):
            # The broad control still uses the last 20 valid observations.
            window = [bar for bar in series[: j + 1] if valid_price(bar["close"])][-20:]
            if len(window) < 20:
                continue
        amount = statistics.mean(bar["amount"] for bar in window)
        if not math.isfinite(amount) or amount < MIN_AMOUNT:
            continue
        broad.append(code)
        if (
            j >= lookback
            and indices[code]["dates"][j - lookback : j + 1] == expected
            and all(valid_price(bar["close"]) for bar in series[j - lookback : j + 1])
        ):
            score = series[j]["close"] / series[j - lookback]["close"] - 1.0
            ranked.append((score, code))
    return SignalPool(tuple(sorted(ranked, reverse=True)), tuple(sorted(broad)))


def selection(bars, indices, day, *, top=TOP_K, lookback=LOOKBACK) -> tuple[list[dict], int]:
    pool = signal_pool(bars, indices, day, lookback=lookback)
    return pool.top(top), len(pool.ranked)


def ew_weights(bars, indices, day, *, broad=False, lookback=LOOKBACK) -> dict[str, float]:
    return signal_pool(bars, indices, day, lookback=lookback).equal_weights(broad=broad)


def bar_on(bars, indices, code, day):
    j = indices[code]["idx"].get(day)
    return bars[code][j] if j is not None else None


def trade(
    cash: float, shares: dict[str, int], target: dict[str, float], bars, indices, day
) -> tuple[float, list[dict], float, list[str]]:
    """Replicate qp-rotation.v1 trade mechanics on adjusted prices."""
    needed = set(shares) | set(target)
    missing = []
    for code in sorted(needed):
        bar = bar_on(bars, indices, code, day)
        if bar is None or not valid_price(bar["open"]) or not math.isfinite(bar["volume"]) or bar["volume"] <= 0:
            missing.append(code)
    # Keep existing positions when an execution cannot be confirmed.
    target = {code: weight for code, weight in target.items() if code not in missing}
    needed = (set(shares) | set(target)) - set(missing)

    value_open = mark(cash, shares, bars, indices, day, field="open")
    budget = value_open * (1.0 - 2.0 * (COMMISSION + SLIPPAGE))
    desired = {}
    for code, weight in target.items():
        if weight <= 0:
            continue
        bar = bar_on(bars, indices, code, day)
        if bar is None:
            continue
        desired[code] = math.floor(budget * weight / (bar["open"] * (1.0 + SLIPPAGE)) / LOT) * LOT

    traded = 0.0
    fills = []
    for side in ("sell", "buy"):
        for code in sorted(needed):
            difference = desired.get(code, 0) - shares.get(code, 0)
            if (side == "sell" and difference >= 0) or (side == "buy" and difference <= 0):
                continue
            bar = bar_on(bars, indices, code, day)
            if bar is None:
                continue
            qty = abs(difference)
            price = bar["open"] * (1.0 - SLIPPAGE if side == "sell" else 1.0 + SLIPPAGE)
            if side == "buy":
                affordable = math.floor(max(0.0, cash - MIN_COMMISSION) / (price * (1.0 + COMMISSION)) / LOT) * LOT
                qty = min(qty, affordable)
            if qty <= 0:
                continue
            amount = qty * price
            fee = max(amount * COMMISSION, MIN_COMMISSION)
            cash = round(cash + (amount - fee if side == "sell" else -amount - fee), 4)
            shares[code] = shares.get(code, 0) + (qty if side == "buy" else -qty)
            if not shares[code]:
                del shares[code]
            traded += amount
            fills.append({"code": code, "side": side, "qty": qty, "price": round(price, 8), "fee": round(fee, 4)})
    return cash, fills, traded, missing


def mark(cash: float, shares: dict[str, int], bars, indices, day, *, field="close") -> float:
    value = cash
    for code, qty in shares.items():
        bar = bar_on(bars, indices, code, day)
        if bar is not None:
            price = bar[field]
        else:
            j = indices[code]["idx"][max(d for d in indices[code]["idx"] if d <= day)]
            price = bars[code][j]["close"]
        if not valid_price(price):
            raise ValueError(f"{code} {day}: invalid {field} for held position")
        value += qty * price
    return value


def metrics(navs: list[float], dates: list) -> dict:
    if not navs:
        return {key: None for key in ("total_return", "cagr", "vol", "sharpe", "max_drawdown")}
    total = navs[-1] / navs[0] - 1.0
    peak = navs[0]
    mdd = 0.0
    for value in navs:
        peak = max(peak, value)
        mdd = max(mdd, 1.0 - value / peak)
    returns = [b / a - 1.0 for a, b in zip(navs, navs[1:], strict=False)]
    vol = statistics.pstdev(returns) * math.sqrt(252) if len(returns) > 1 else None
    elapsed = (dates[-1] - dates[0]).days
    cagr = (navs[-1] / navs[0]) ** (365.25 / elapsed) - 1.0 if elapsed >= 365 else None
    sharpe = statistics.mean(returns) * 252 / vol if vol and len(returns) >= 20 else None
    return {
        "total_return": total,
        "cagr": cagr,
        "vol": vol,
        "sharpe": sharpe,
        "max_drawdown": mdd,
    }


def yearly_returns(navs: list[float], dates: list) -> dict:
    out = {}
    years = sorted({date.year for date in dates[1:]})
    start_nav = navs[0]
    for year in years:
        values = [nav for nav, date in zip(navs, dates, strict=True) if date.year == year]
        if not values:
            continue
        out[str(year)] = values[-1] / start_nav - 1.0
        start_nav = values[-1]
    return out


def rolling_window(navs: list[float], dates: list, years: int) -> dict:
    """Rolling CAGR over a fixed calendar span, sampled monthly (first observation)."""
    out = []
    j = 0
    for i, date in enumerate(dates):
        try:
            target = date.replace(year=date.year + years)
        except ValueError:
            target = date.replace(year=date.year + years, day=28)
        while j < len(dates) and dates[j] < target:
            j += 1
        if j >= len(dates):
            break
        if i == 0 or dates[i - 1].month != date.month:
            out.append((navs[j] / navs[i]) ** (1.0 / years) - 1.0)
    return {
        "n": len(out),
        "min": min(out) if out else None,
        "median": statistics.median(out) if out else None,
        "max": max(out) if out else None,
    }


def rebalance_plan(bars, indices, calendar, *, history=None) -> dict[dt.date, tuple[dt.date, SignalPool]]:
    """Build the signal-day pool once per execution, shared across all portfolios."""
    if history is None:
        history = sorted({d for index in indices.values() for d in index["dates"] if d < calendar[0]})
    if not history:
        raise ValueError("missing session before first execution")
    sessions = history + calendar
    if sessions != sorted(set(sessions)):
        raise ValueError("duplicate or unordered calendar dates")
    signals = {calendar[0]: history[-1]}
    for i in range(REBALANCE - 1, len(calendar) - 1, REBALANCE):
        signals[calendar[i + 1]] = calendar[i]
    plan = {}
    for execution, signal in signals.items():
        pool = signal_pool(bars, indices, signal, sessions=sessions)
        if len(pool.ranked) < TOP_K:
            raise ValueError(f"{signal}: only {len(pool.ranked)} eligible ETFs, need {TOP_K}")
        plan[execution] = (signal, pool)
    return plan


def run_portfolio(bars, indices, calendar, *, rebalance_mode: str = "top", cash: float = INITIAL, plan=None):
    shares: dict[str, int] = {}
    turnover = []
    rebalances = []
    missing_events = []

    if plan is None:
        plan = rebalance_plan(bars, indices, calendar)
    navs = [cash]
    dates = [plan[calendar[0]][0]]
    exposures = [0.0]
    positions = [0]

    for day in calendar:
        if day in plan and not (rebalance_mode == "benchmark" and day != calendar[0]):
            signal_day, pool = plan[day]
            if rebalance_mode == "top":
                target = {item["code"]: item["weight"] for item in pool.top(TOP_K)}
                eligible = pool.codes()
            elif rebalance_mode in {"ew", "ew_broad"}:
                target = pool.equal_weights(broad=rebalance_mode == "ew_broad")
                eligible = tuple(target)
            elif rebalance_mode == "benchmark":
                target = {BENCHMARK: 1.0}
                eligible = (BENCHMARK,)
            else:
                raise ValueError(rebalance_mode)
            universe = len(eligible)
            value_open = mark(cash, shares, bars, indices, day, field="open")
            cash, fills, traded, missing = trade(cash, shares, target, bars, indices, day)
            turnover.append(
                {
                    "signal": signal_day.isoformat(),
                    "execute": day.isoformat(),
                    "traded": traded,
                    "value_open": value_open,
                    "turnover": traded / value_open if value_open > 0 else None,
                    "n_target": len(target),
                    "n_eligible": universe,
                }
            )
            if missing:
                missing_events.append({"execute": day.isoformat(), "missing": missing})
            rebalances.append(
                {
                    "signal": signal_day.isoformat(),
                    "execute": day.isoformat(),
                    "target": sorted(target),
                    "eligible": list(eligible),
                    "n_target": len(target),
                    "n_eligible": universe,
                    "missing": missing,
                }
            )
        nav = mark(cash, shares, bars, indices, day)
        invested = nav - cash
        navs.append(nav)
        dates.append(day)
        exposures.append(invested / nav if nav else 0.0)
        positions.append(len(shares))

    # A buy-and-hold comparison requires an actual first-day purchase. Keep the
    # cash ledger and missing-quote evidence, but do not score it as the ETF.
    available = rebalance_mode != "benchmark" or positions[1] > 0
    performance = (navs, dates) if available else ([], [])
    return {
        "navs": navs,
        "dates": dates,
        "exposures": exposures,
        "positions": positions,
        "turnover": turnover,
        "rebalances": rebalances,
        "missing_events": missing_events,
        "return_status": "available" if available else "benchmark_entry_unfilled",
        "metrics": metrics(*performance),
        "yearly": yearly_returns(navs, dates) if available else dict.fromkeys(str(day.year) for day in calendar),
        "rolling_3y": rolling_window(*performance, years=3),
        "avg_exposure": statistics.mean(exposures[1:]) if exposures[1:] else None,
        "avg_positions": statistics.mean(positions[1:]) if positions[1:] else None,
        "min_positions": min(positions[1:]) if positions[1:] else None,
        "max_positions": max(positions[1:]) if positions[1:] else None,
        "avg_turnover": statistics.mean([row["turnover"] for row in turnover if row["turnover"] is not None])
        if any(row["turnover"] is not None for row in turnover)
        else None,
    }


def cmd_selfcheck(args) -> int:
    print(f"snapshot_sha256: {sha256_file(args.snapshot)}")
    connection = sqlite3.connect(f"file:{args.snapshot}?mode=ro", uri=True)
    try:
        calendar = qa.load_calendar(connection)
        codes = [row[0] for row in connection.execute("select distinct code from bar")]
        adjust_nulls = connection.execute(
            "select sum(adj_open is null), sum(adj_close is null), count(*) from adjust_factor"
        ).fetchone()
    finally:
        connection.close()
    print(f"codes: {len(codes)}")
    print(f"calendar_open_days: {len(calendar)}")
    print(f"adjust_factor nulls (open, close, rows): {adjust_nulls}")
    checks = [
        (sha256_file(args.snapshot) == EXPECTED_SNAPSHOT_SHA256, "snapshot hash"),
        (len(codes) == 40, "40 codes"),
        (len(calendar) == 1663, "1663 open days"),
    ]
    for ok, label in checks:
        print(f"check {label}: {'OK' if ok else 'FAIL'}")
    return 0 if all(ok for ok, _ in checks) else 1


def return_spreads(top, same, broad) -> dict:
    """Arithmetic differences between portfolio returns, after trading costs."""

    def differences(a, b, c):
        if any(value is None for value in (a, b, c)):
            return None
        return {"top_minus_same_pool": a - b, "same_pool_minus_broad": b - c, "top_minus_broad": a - c}

    portfolios = (top, same, broad)
    return {
        "total_return": differences(*(row["metrics"]["total_return"] for row in portfolios)),
        "cagr": differences(*(row["metrics"]["cagr"] for row in portfolios)),
        "yearly": {year: differences(*(row["yearly"][year] for row in portfolios)) for year in top["yearly"]},
    }


def cmd_analyze(args) -> int:
    if not args.confirm_analysis:
        print("refusing to run without --confirm-analysis", file=sys.stderr)
        return 2
    if args.out.exists():
        raise SystemExit(f"output already exists: {args.out}")
    if sha256_file(args.snapshot) != EXPECTED_SNAPSHOT_SHA256:
        raise SystemExit("snapshot hash mismatch")
    start = qa.parse_date(args.start)
    end = qa.parse_date(args.end)
    connection = sqlite3.connect(f"file:{args.snapshot}?mode=ro", uri=True)
    try:
        calendar, calendar_source = build_calendar(connection, start, end)
        history, _ = build_calendar(connection, dt.date(2013, 1, 1), start - dt.timedelta(days=1))
        bars = load_bars(connection)
    finally:
        connection.close()
    if not calendar:
        raise SystemExit("empty calendar")
    indices = index_bars(bars)
    if len(bars) != 40:
        raise SystemExit(f"expected 40 codes, got {len(bars)}")

    plan = rebalance_plan(bars, indices, calendar, history=history)
    top = run_portfolio(bars, indices, calendar, rebalance_mode="top", plan=plan)
    ew = run_portfolio(bars, indices, calendar, rebalance_mode="ew", plan=plan)
    broad = run_portfolio(bars, indices, calendar, rebalance_mode="ew_broad", plan=plan)
    benchmark = run_portfolio(bars, indices, calendar, rebalance_mode="benchmark", plan=plan)

    def money(metric_name):
        value = top["metrics"][metric_name]
        return None if value is None else value * NOTIONAL

    output = {
        "meta": {
            "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "snapshot_path": str(args.snapshot),
            "snapshot_sha256": sha256_file(args.snapshot),
            "requested_start": start.isoformat(),
            "requested_end": end.isoformat(),
            "period_start": calendar[0].isoformat(),
            "period_end": calendar[-1].isoformat(),
            "calendar_source": calendar_source,
            "calendar_open_days": len(calendar),
            "rule": "qp-rotation.v1",
            "comparison_version": "phase5.same-pool.v2",
            "ew_same_pool_20d": "all C13-eligible codes, before Top K ranking",
            "ew_broad_20d": "historical ew_20d, liquidity filter only, no momentum lookback",
            "lookback": LOOKBACK,
            "top_k": TOP_K,
            "rebalance_sessions": REBALANCE,
            "min_amount": MIN_AMOUNT,
            "costs": {
                "commission": COMMISSION,
                "min_commission": MIN_COMMISSION,
                "slippage": SLIPPAGE,
                "stamp_duty": 0.0,
                "lot": LOT,
            },
            "initial": INITIAL,
            "price_basis": "snapshot adjusted open/close (total-return approximation)",
            "known_limitations": [
                "current 40-ETF pool, survivorship bias",
                "calendar before 2020 derived from 510300 bars",
                "adjusted prices differ from the live shadow's raw-price ledger",
                "no parameter search; 250/8/20 frozen",
            ],
        },
        "c13": top,
        "ew_same_pool_20d": ew,
        "ew_broad_20d": broad,
        "return_spreads": return_spreads(top, ew, broad),
        "benchmark_510300": benchmark,
        "money_300k": {
            "single_year_cagr_amount": money("cagr"),
            "annual_target": ANNUAL_TARGET,
            "coverage_cagr": (money("cagr") / ANNUAL_TARGET) if money("cagr") is not None else None,
        },
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as handle:
        json.dump(output, handle, ensure_ascii=False, indent=2, default=str)
    print(f"analysis written to {args.out}")
    print_summary(output)
    return 0


def pct(value) -> str:
    return "n/a" if value is None else f"{value * 100:+.2f}%"


def num(value) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def print_summary(output: dict) -> None:
    meta = output["meta"]
    print(f"\nC13 rotation, {meta['period_start']}..{meta['period_end']}, adjusted prices, costs included")
    strategies = ("c13", "ew_same_pool_20d", "ew_broad_20d", "benchmark_510300")
    if output["benchmark_510300"].get("return_status") == "benchmark_entry_unfilled":
        print("510300 buy-and-hold unavailable: the first-day order did not fill.")
    print(f"{'strategy':16} {'total':>10} {'cagr':>8} {'vol':>8} {'sharpe':>7} {'mdd':>8} {'expo':>6} {'pos':>5}")
    for name in strategies:
        row = output[name]
        m = row["metrics"]
        print(
            f"{name:16} {pct(m['total_return']):>10} {pct(m['cagr']):>8} {pct(m['vol']):>8} "
            f"{num(m['sharpe']):>7} {pct(m['max_drawdown']):>8} "
            f"{(row['avg_exposure'] or 0) * 100:>5.1f}% {row['avg_positions']:>5.1f}"
        )
    print("\nYearly returns")
    print(f"{'year':6} {'c13':>9} {'ew_same':>9} {'ew_broad':>9} {'510300':>9}")
    for year in sorted(output["c13"]["yearly"]):
        returns = " ".join(f"{pct(output[name]['yearly'][year]):>9}" for name in strategies)
        print(f"{year:6} {returns}")
    spreads = output["return_spreads"]["total_return"]
    print("Total return differences: " + ", ".join(f"{key}={pct(value)}" for key, value in spreads.items()))
    print("\nRolling 3-year CAGR (monthly samples)")
    for name in strategies:
        row = output[name]["rolling_3y"]
        print(f"{name:16} n={row['n']:3d} min={pct(row['min'])} median={pct(row['median'])} max={pct(row['max'])}")
    print(
        "\nMoney on 300k: CAGR amount =",
        f"{output['money_300k']['single_year_cagr_amount']:+,.0f}"
        if output["money_300k"]["single_year_cagr_amount"] is not None
        else "n/a",
        f"vs annual target {ANNUAL_TARGET:,.0f}",
    )
    print(f"rebalances: {len(output['c13']['rebalances'])}; missing-bar events: {len(output['c13']['missing_events'])}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="C13 rotation read-only evaluation")
    sub = parser.add_subparsers(dest="command")
    for name in ("selfcheck", "analyze"):
        command = sub.add_parser(name)
        command.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)
        if name == "analyze":
            command.add_argument("--out", type=Path, required=True)
            command.add_argument("--confirm-analysis", action="store_true")
            command.add_argument("--start", default="2020-01-02")
            command.add_argument("--end", default="2026-11-13")
    parser.set_defaults(command="selfcheck")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "snapshot"):
        args = argparse.Namespace(command="selfcheck", snapshot=DEFAULT_SNAPSHOT)
    if args.command == "selfcheck":
        return cmd_selfcheck(args)
    return cmd_analyze(args)


if __name__ == "__main__":
    raise SystemExit(main())
