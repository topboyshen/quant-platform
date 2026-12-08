#!/usr/bin/env python3
"""Step 2: fixed-rule rank IC and net-return health check.

Rules are pre-registered in results/frozen_rules.json.  This script only reads
the frozen archive, the production ETF master snapshot, and the frozen calendar.
"""

from __future__ import annotations

import csv
import json
import math
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

ROOT = Path("/home/quant/quant-runs/etf-healthcheck-20261208")
ARCHIVE = ROOT / "inputs" / "etf-score"
MASTER = ROOT / "inputs" / "etf_master.sqlite"
CALENDAR = ROOT / "inputs" / "qp-score" / "trading-calendar.tsv"
ROWS = json.loads((ROOT / "results" / "archive_rows.json").read_text())
OUT = ROOT / "results"

# Frozen primary rules.
NOTIONAL = 1_000_000.0
COMMISSION = 0.0003
MIN_COMMISSION = 5.0
SLIPPAGE = 0.0005
STAMP_DUTY = 0.0
LOT = 100
TOP_FRACTION = 0.20
MIN_ELIGIBLE = 10
MIN_PERIODS = 12


@dataclass(frozen=True)
class CostModel:
    commission: float = COMMISSION
    min_commission: float = MIN_COMMISSION
    slippage: float = SLIPPAGE
    stamp_duty: float = STAMP_DUTY


def sessions() -> list[str]:
    frame = pd.read_csv(CALENDAR, sep="\t", header=None, names=["date", "is_open"])
    frame = frame[frame["is_open"].astype(str).str.strip().str.lower() == "t"]
    return sorted(frame["date"].astype(str))


ALL_SESSIONS = sessions()
SESSION_INDEX = {date: index for index, date in enumerate(ALL_SESSIONS)}


def next_session(date: str, offset: int = 0) -> str | None:
    index = SESSION_INDEX.get(date)
    if index is None:
        later = [item for item in ALL_SESSIONS if item > date]
        return later[offset] if offset < len(later) else None
    target = index + 1 + offset
    return ALL_SESSIONS[target] if target < len(ALL_SESSIONS) else None


def score_rows(horizon: str, date: str) -> list[dict]:
    name = f"etf-score-{date}.json" if horizon == "20d" else f"etf-score-5d-{date}.json"
    payload = json.loads((ARCHIVE / name).read_text(encoding="utf-8"))
    rows = [row for row in payload["scores"] if row.get("eligible")]
    rows.sort(key=lambda row: (int(row["rank"]), str(row["code"])))
    return rows


def load_prices() -> tuple[dict, dict, dict, dict, dict]:
    con = sqlite3.connect(MASTER)
    adj = pd.read_sql_query(
        "select code,date,adj_open,adj_close from adjust_factor", con
    )
    raw = pd.read_sql_query(
        "select code,date,open,high,low,close from bar", con
    )
    con.close()
    if adj.duplicated(["code", "date"]).any() or raw.duplicated(["code", "date"]).any():
        raise RuntimeError("duplicate price rows")
    adj_open = {(row.date, row.code): float(row.adj_open) for row in adj.itertuples()}
    adj_close = {(row.date, row.code): float(row.adj_close) for row in adj.itertuples()}
    raw_open = {(row.date, row.code): float(row.open) for row in raw.itertuples()}
    raw_high = {(row.date, row.code): float(row.high) for row in raw.itertuples()}
    raw_low = {(row.date, row.code): float(row.low) for row in raw.itertuples()}
    raw_close = {(row.date, row.code): float(row.close) for row in raw.itertuples()}
    return adj_open, adj_close, raw_open, raw_high, raw_low, raw_close


ADJ_OPEN, ADJ_CLOSE, RAW_OPEN, RAW_HIGH, RAW_LOW, RAW_CLOSE = load_prices()


def valid_bar(date: str, code: str) -> bool:
    o = RAW_OPEN.get((date, code))
    h = RAW_HIGH.get((date, code))
    l = RAW_LOW.get((date, code))
    c = RAW_CLOSE.get((date, code))
    if None in (o, h, l, c) or o <= 0 or h <= 0 or l <= 0 or c <= 0:
        return False
    if h < l or not (l <= o <= h) or not (l <= c <= h):
        return False
    return True


def sealed_limit_move(entry_date: str, exit_date: str, code: str) -> tuple[bool, bool]:
    """Return (entry_unfillable, exit_unsellable) under the frozen one-tick rule."""
    entry_index = SESSION_INDEX.get(entry_date)
    prior_close = (
        RAW_CLOSE.get((ALL_SESSIONS[entry_index - 1], code))
        if entry_index and entry_index > 0
        else None
    )
    entry_unfillable = False
    if prior_close and prior_close > 0 and valid_bar(entry_date, code):
        gap = RAW_OPEN[(entry_date, code)] / prior_close - 1
        day_range = (RAW_HIGH[(entry_date, code)] - RAW_LOW[(entry_date, code)]) / RAW_OPEN[
            (entry_date, code)
        ]
        entry_unfillable = abs(gap) >= 0.095 and day_range <= 0.002

    exit_unsellable = False
    prior_exit = None
    exit_index = SESSION_INDEX.get(exit_date)
    if exit_index and exit_index > 0:
        prior_exit = RAW_CLOSE.get((ALL_SESSIONS[exit_index - 1], code))
    if prior_exit and prior_exit > 0 and valid_bar(exit_date, code):
        sealed = RAW_HIGH[(exit_date, code)] <= RAW_LOW[(exit_date, code)] * 1.000001
        drop = RAW_CLOSE[(exit_date, code)] / prior_exit - 1
        exit_unsellable = sealed and drop <= -0.095
    return entry_unfillable, exit_unsellable


def last_close_on_or_before(date: str, code: str) -> float | None:
    index = SESSION_INDEX.get(date)
    if index is None:
        return None
    for cursor in range(index, -1, -1):
        value = ADJ_CLOSE.get((ALL_SESSIONS[cursor], code))
        if value is not None and math.isfinite(value):
            return value
    return None


def simulate(
    codes: list[str],
    score_date: str,
    horizon: int,
    cost: CostModel,
    entry_date: str,
    exit_date: str,
) -> dict:
    budget = NOTIONAL / len(codes)
    cash = NOTIONAL
    retained_value = 0.0
    buy_amount = sell_amount = buy_fee = sell_fee = slippage_cost = 0.0
    unfilled: list[str] = []
    retained: list[dict] = []
    per_code: list[dict] = []

    for code in codes:
        entry_open = ADJ_OPEN.get((entry_date, code))
        exit_close = ADJ_CLOSE.get((exit_date, code))
        if entry_open is None or not math.isfinite(entry_open):
            unfilled.append(code)
            per_code.append({"code": code, "status": "missing_entry"})
            continue
        entry_unfillable, exit_unsellable = sealed_limit_move(entry_date, exit_date, code)
        if entry_unfillable:
            unfilled.append(code)
            per_code.append({"code": code, "status": "unfilled_limit_up"})
            continue

        entry_fill = entry_open * (1 + cost.slippage)
        shares = math.floor(budget / entry_fill / LOT) * LOT
        while shares > 0:
            amount = shares * entry_fill
            fee = max(amount * cost.commission, cost.min_commission)
            if amount + fee <= budget + 1e-9:
                break
            shares -= LOT
        if shares <= 0:
            unfilled.append(code)
            per_code.append({"code": code, "status": "notional_below_lot"})
            continue

        amount = shares * entry_fill
        fee = max(amount * cost.commission, cost.min_commission)
        cash -= amount + fee
        buy_amount += amount
        buy_fee += fee
        slippage_cost += shares * entry_open * cost.slippage

        if exit_close is None or not math.isfinite(exit_close):
            mark = last_close_on_or_before(exit_date, code) or entry_fill
            retained_value += shares * mark
            retained.append({"code": code, "reason": "missing_exit", "mark": mark})
            per_code.append(
                {"code": code, "status": "retained_missing_exit", "shares": shares, "mark": mark}
            )
            continue
        if exit_unsellable:
            retained_value += shares * exit_close
            retained.append({"code": code, "reason": "sealed_limit_down", "mark": exit_close})
            per_code.append(
                {
                    "code": code,
                    "status": "retained_limit_down",
                    "shares": shares,
                    "mark": exit_close,
                }
            )
            continue

        exit_fill = exit_close * (1 - cost.slippage)
        sell_amount_code = shares * exit_fill
        fee_sell = max(sell_amount_code * cost.commission, cost.min_commission)
        fee_sell += sell_amount_code * cost.stamp_duty
        cash += sell_amount_code - fee_sell
        sell_amount += sell_amount_code
        sell_fee += fee_sell
        slippage_cost += shares * exit_close * cost.slippage
        per_code.append(
            {
                "code": code,
                "status": "sold",
                "shares": shares,
                "buy_amount": amount,
                "sell_amount": sell_amount_code,
                "buy_fee": fee,
                "sell_fee": fee_sell,
            }
        )

    final_value = cash + retained_value
    return {
        "score_date": score_date,
        "entry_date": entry_date,
        "exit_date": exit_date,
        "n_codes": len(codes),
        "n_unfilled": len(unfilled),
        "n_retained": len(retained),
        "unfilled": unfilled,
        "retained": retained,
        "buy_amount": buy_amount,
        "sell_amount": sell_amount,
        "buy_fee": buy_fee,
        "sell_fee": sell_fee,
        "fees": buy_fee + sell_fee,
        "slippage": slippage_cost,
        "cash": cash,
        "retained_value": retained_value,
        "final_value": final_value,
        "net_return": final_value / NOTIONAL - 1,
        "turnover": (buy_amount + sell_amount) / NOTIONAL,
        "fee_pct": (buy_fee + sell_fee) / NOTIONAL,
        "slippage_pct": slippage_cost / NOTIONAL,
        "per_code": per_code,
    }


def period_universe(horizon: str, date: str) -> list[str]:
    rows = next(
        row for row in ROWS if row["horizon"] == horizon and row["score_date"] == date
    )
    return list(rows["eligible_codes"])


def complete_period(horizon: str, date: str, horizon_sessions: int) -> tuple[bool, str, str, list[str]]:
    entry = next_session(date, 0)
    exit_date = next_session(date, horizon_sessions - 1)
    if entry is None or exit_date is None:
        return False, entry or "", exit_date or "", ["no_session"]
    missing = []
    for code in period_universe(horizon, date):
        if (entry, code) not in ADJ_OPEN or (exit_date, code) not in ADJ_CLOSE:
            missing.append(code)
    return not missing, entry, exit_date, missing


def fixed_schedule(horizon_sessions: int, dates: list[str]) -> list[str]:
    schedule = []
    cursor = dates[0]
    while cursor <= dates[-1]:
        schedule.append(cursor)
        cursor = next_session(cursor, horizon_sessions - 1)
        if cursor is None:
            break
    return schedule


def bootstrap_ci(values: list[float], seed: int = 20261208, draws: int = 10000) -> dict:
    if not values:
        return {"n": 0, "mean": None, "median": None, "ci95": [None, None], "min": None, "max": None}
    array = np.asarray(values, dtype=float)
    rng = np.random.default_rng(seed)
    means = np.empty(draws)
    for index in range(draws):
        sample = rng.choice(array, size=len(array), replace=True)
        means[index] = float(np.mean(sample))
    return {
        "n": len(values),
        "mean": float(np.mean(array)),
        "median": float(np.median(array)),
        "sd": float(np.std(array, ddof=1)) if len(array) > 1 else None,
        "ci95": [float(np.quantile(means, 0.025)), float(np.quantile(means, 0.975))],
        "min": float(np.min(array)),
        "max": float(np.max(array)),
        "values": [float(value) for value in array],
    }


def main() -> None:
    result = {"rules": {}, "horizons": {}}
    result["rules"] = {
        "notional": NOTIONAL,
        "commission": COMMISSION,
        "min_commission": MIN_COMMISSION,
        "slippage": SLIPPAGE,
        "stamp_duty": STAMP_DUTY,
        "lot": LOT,
        "top_fraction": TOP_FRACTION,
        "min_eligible": MIN_ELIGIBLE,
        "min_periods": MIN_PERIODS,
        "entry": "next trading session open + slippage",
        "exit": "H-th trading session counting entry as 1, close - slippage",
        "rank_ic": "Spearman(score, adjusted open-to-close gross return)",
        "cost_tier": "primary 1x; sensitivity 2x commission/slippage/min commission",
    }
    period_rows = []
    daily_rows = []

    for horizon_name, horizon_sessions in (("5d", 5), ("20d", 20)):
        dates = sorted(row["score_date"] for row in ROWS if row["horizon"] == horizon_name)
        schedule = fixed_schedule(horizon_sessions, dates)
        periods = []
        for date in schedule:
            complete, entry, exit_date, missing = complete_period(
                horizon_name, date, horizon_sessions
            )
            block = {
                "horizon": horizon_name,
                "score_date": date,
                "entry_date": entry,
                "exit_date": exit_date,
                "complete": complete,
                "missing": missing,
                "n_eligible": len(period_universe(horizon_name, date)),
            }
            if not complete:
                block["status"] = "pending"
                periods.append(block)
                continue

            rows = score_rows(horizon_name, date)
            codes = [str(row["code"]) for row in rows]
            scores = np.asarray([float(row["score"]) for row in rows], dtype=float)
            gross = np.asarray(
                [ADJ_CLOSE[(exit_date, code)] / ADJ_OPEN[(entry, code)] - 1 for code in codes],
                dtype=float,
            )
            ic = float(spearmanr(scores, gross).statistic)
            top_n = max(1, math.ceil(TOP_FRACTION * len(codes)))
            top_codes = codes[:top_n]

            high = simulate(top_codes, date, horizon_sessions, CostModel(), entry, exit_date)
            base = simulate(codes, date, horizon_sessions, CostModel(), entry, exit_date)
            double = CostModel(
                commission=COMMISSION * 2,
                min_commission=MIN_COMMISSION * 2,
                slippage=SLIPPAGE * 2,
                stamp_duty=STAMP_DUTY,
            )
            high_2x = simulate(top_codes, date, horizon_sessions, double, entry, exit_date)
            base_2x = simulate(codes, date, horizon_sessions, double, entry, exit_date)

            block.update(
                {
                    "status": "complete",
                    "n_high": top_n,
                    "top_codes": top_codes,
                    "ic": ic,
                    "mean_gross": float(np.mean(gross)),
                    "high_net": high["net_return"],
                    "base_net": base["net_return"],
                    "net_excess": high["net_return"] - base["net_return"],
                    "high_net_2x": high_2x["net_return"],
                    "base_net_2x": base_2x["net_return"],
                    "net_excess_2x": high_2x["net_return"] - base_2x["net_return"],
                    "high": high,
                    "base": base,
                    "high_2x": high_2x,
                    "base_2x": base_2x,
                }
            )
            periods.append(block)
            period_rows.append(
                {
                    "horizon": horizon_name,
                    "score_date": date,
                    "entry_date": entry,
                    "exit_date": exit_date,
                    "n_eligible": len(codes),
                    "n_high": top_n,
                    "ic": ic,
                    "high_net": high["net_return"],
                    "base_net": base["net_return"],
                    "net_excess": high["net_return"] - base["net_return"],
                    "high_net_2x": high_2x["net_return"],
                    "base_net_2x": base_2x["net_return"],
                    "net_excess_2x": high_2x["net_return"] - base_2x["net_return"],
                    "high_buy": high["buy_amount"],
                    "high_sell": high["sell_amount"],
                    "high_fees": high["fees"],
                    "high_slippage": high["slippage"],
                    "base_buy": base["buy_amount"],
                    "base_sell": base["sell_amount"],
                    "base_fees": base["fees"],
                    "base_slippage": base["slippage"],
                    "high_unfilled": high["n_unfilled"],
                    "base_unfilled": base["n_unfilled"],
                    "high_retained": high["n_retained"],
                    "base_retained": base["n_retained"],
                }
            )

        complete_periods = [block for block in periods if block["status"] == "complete"]
        ic_stats = bootstrap_ci([block["ic"] for block in complete_periods])
        excess_stats = bootstrap_ci([block["net_excess"] for block in complete_periods])
        high_stats = bootstrap_ci([block["high_net"] for block in complete_periods])
        base_stats = bootstrap_ci([block["base_net"] for block in complete_periods])
        excess_2x_stats = bootstrap_ci([block["net_excess_2x"] for block in complete_periods])

        def compounded(values: list[float]) -> float | None:
            if not values:
                return None
            product = 1.0
            for value in values:
                product *= 1 + value
            return product - 1

        quarters: dict[str, dict] = {}
        for block in complete_periods:
            year = int(block["score_date"][:4])
            month = int(block["score_date"][5:7])
            quarter = f"{year}Q{(month - 1) // 3 + 1}"
            quarters.setdefault(quarter, {"periods": [], "ics": [], "excess": []})
            quarters[quarter]["periods"].append(block["score_date"])
            quarters[quarter]["ics"].append(block["ic"])
            quarters[quarter]["excess"].append(block["net_excess"])

        result["horizons"][horizon_name] = {
            "horizon_sessions": horizon_sessions,
            "archive_dates": dates,
            "fixed_schedule": schedule,
            "n_schedule": len(schedule),
            "n_complete_nonoverlap": len(complete_periods),
            "periods": periods,
            "rank_ic": ic_stats,
            "high_net": high_stats,
            "base_net": base_stats,
            "net_excess": excess_stats,
            "net_excess_2x": excess_2x_stats,
            "cumulative_high": compounded([block["high_net"] for block in complete_periods]),
            "cumulative_base": compounded([block["base_net"] for block in complete_periods]),
            "cumulative_excess": compounded([block["net_excess"] for block in complete_periods]),
            "quarters": {
                quarter: {
                    "periods": len(data["periods"]),
                    "dates": data["periods"],
                    "mean_ic": float(np.mean(data["ics"])),
                    "mean_net_excess": float(np.mean(data["excess"])),
                }
                for quarter, data in sorted(quarters.items())
            },
            "conclusion": (
                "不足以判断：完整、不重叠持有期 "
                f"{len(complete_periods)} 个，低于预先锁定的 {MIN_PERIODS} 个门槛。"
                if len(complete_periods) < MIN_PERIODS
                else "样本数达到门槛，按区间是否跨零判断。"
            ),
        }

        # Overlapping daily descriptive series (not used for the direction call).
        daily = []
        for date in dates:
            complete, entry, exit_date, missing = complete_period(
                horizon_name, date, horizon_sessions
            )
            if not complete:
                continue
            rows = score_rows(horizon_name, date)
            codes = [str(row["code"]) for row in rows]
            scores = np.asarray([float(row["score"]) for row in rows], dtype=float)
            gross = np.asarray(
                [ADJ_CLOSE[(exit_date, code)] / ADJ_OPEN[(entry, code)] - 1 for code in codes]
            )
            daily.append(
                {
                    "horizon": horizon_name,
                    "score_date": date,
                    "entry_date": entry,
                    "exit_date": exit_date,
                    "ic": float(spearmanr(scores, gross).statistic),
                }
            )
        result["horizons"][horizon_name]["daily_overlapping"] = {
            "n": len(daily),
            "rows": daily,
            "mean_ic": float(np.mean([row["ic"] for row in daily])) if daily else None,
        }
        daily_rows.extend(daily)

    (OUT / "step2_summary.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    with (OUT / "step2_periods.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(period_rows[0]))
        writer.writeheader()
        writer.writerows(period_rows)
    with (OUT / "step2_daily.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=["horizon", "score_date", "entry_date", "exit_date", "ic"])
        writer.writeheader()
        writer.writerows(daily_rows)

    for horizon_name in ("5d", "20d"):
        block = result["horizons"][horizon_name]
        print(
            horizon_name,
            "schedule", block["n_schedule"],
            "complete", block["n_complete_nonoverlap"],
            "ic", block["rank_ic"]["mean"],
            "ci", block["rank_ic"]["ci95"],
            "high", block["high_net"]["mean"],
            "base", block["base_net"]["mean"],
            "excess", block["net_excess"]["mean"],
            "excess_ci", block["net_excess"]["ci95"],
            "2x", block["net_excess_2x"]["mean"],
            "quarters", block["quarters"],
            "conclusion", block["conclusion"],
        )


if __name__ == "__main__":
    main()
