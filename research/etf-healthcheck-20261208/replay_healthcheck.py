"""Re-evaluate archived ETF scores on the original, fixed trading-session grid."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import platform
import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from itertools import pairwise
from pathlib import Path

import numpy as np
import scipy
from scipy.stats import spearmanr

HERE = Path(__file__).resolve().parent
ANCHOR = "2026-11-16"
BASELINE = "2026-12-08"
FROZEN = {
    "frozen_rules.json": "9a68a29a39709063409311145bff239ec5a51ebda3f406482ee17b3c1fca5d98",
    "frozen_manifest.json": "de33c183eeb4c78a48d4864d2770ddf965f4fd516ef309ce0790dbbeaafcde38",
    "archive_rows.json": "4413016696fb0bf33ab85ea11b2a7572002e45eea45eb51fe57fce93b2f20ad9",
    "step2_summary.json": "27f5760ecc6ba68a003dfd0cb5e3621b1ff6f616a818eb523d4421df88b5b67a",
}
METRICS = ("ic", "high_net", "base_net", "net_excess", "net_excess_2x")
CST = timezone(timedelta(hours=8))


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def frozen(name):
    raw = (HERE / name).read_bytes()
    if sha(raw) != FROZEN[name]:
        raise ValueError(f"frozen record changed: {name}")
    return json.loads(raw)


RULES = frozen("frozen_rules.json")
INPUTS = frozen("frozen_manifest.json")["inputs"]
MIN_COUNT = RULES["thresholds"]["min_complete_nonoverlapping_periods"]
MIN_POOL = RULES["thresholds"]["min_eligible_per_rebalance"]
MODELS = {r["label_horizon"]: r for r in frozen("archive_rows.json") if r["score_date"] == ANCHOR}


def score_rows(payload, horizon, day):
    ref = MODELS[horizon]
    for key in (
        "model_version",
        "model_sha256",
        "model_text_sha256",
        "label_horizon",
        "train_start",
        "train_end",
    ):
        if payload[key] != ref[key]:
            raise ValueError(f"{day}: wrong {key}")
    stamp = datetime.fromisoformat(payload["generated_at"])
    if (
        stamp.tzinfo is None
        or stamp.astimezone(CST).date().isoformat() != day
        or payload["data_cutoff"] != day
    ):
        raise ValueError(f"{day}: score timestamp or cutoff mismatch")
    rows = payload["scores"]
    if payload["universe"] != RULES["universe"]["fixed_pool"] or sorted(
        row["code"] for row in rows
    ) != sorted(ref["eligible_codes"]):
        raise ValueError(f"{day}: unexpected or duplicate instruments")
    if any(type(row["eligible"]) is not bool for row in rows):
        raise ValueError(f"{day}: invalid eligibility")
    selected = [row for row in rows if row["eligible"]]
    for row in selected:
        if (
            type(row["rank"]) is not int
            or type(row["score"]) not in (int, float)
            or not math.isfinite(row["score"])
        ):
            raise ValueError(f"{day}: invalid rank or score")
    selected.sort(key=lambda row: (row["rank"], row["code"]))
    if [row["rank"] for row in selected] != list(range(1, len(selected) + 1)) or any(
        a["score"] < b["score"] for a, b in pairwise(selected)
    ):
        raise ValueError(f"{day}: inconsistent archived ranks")
    return selected


def read_inputs(data):
    cutoff = date.fromisoformat(data["through"]).isoformat()
    calendar = data["calendar"]
    if sha(calendar.encode()) != INPUTS["scorer"]["trading-calendar.tsv"]:
        raise ValueError("calendar is not the frozen one")
    days = [line.split("\t")[0] for line in calendar.splitlines() if line.endswith("\tt")]
    if not BASELINE <= cutoff <= days[-1]:
        raise ValueError("cutoff outside the supported calendar")
    days = days[days.index(ANCHOR) :]
    scores, hashes, prices = {}, {}, {}
    for name, raw in data["scores"].items():
        match = re.fullmatch(r"etf-score-(5d-)?(\d{4}-\d\d-\d\d)\.json", name)
        if not match:
            raise ValueError("only dated archive files are allowed")
        horizon, day = (5 if match[1] else 20), match[2]
        if day not in days or day > cutoff:
            raise ValueError(f"{name}: outside the observation window")
        hashes[name] = sha(raw.encode())
        if day <= BASELINE and INPUTS["archive_files"].get(name) != hashes[name]:
            raise ValueError(f"unexpected or changed baseline score: {name}")
        scores[horizon, day] = score_rows(json.loads(raw), horizon, day)
    required = {name for name in INPUTS["archive_files"] if name.startswith("etf-score-")}
    if not required <= hashes.keys():
        raise ValueError(f"missing frozen scores: {sorted(required - hashes.keys())}")
    for day, code, *values in data["prices"]:
        if day < ANCHOR or day > cutoff or (day, code) in prices or len(values) != 6:
            raise ValueError(f"invalid or duplicate price key: {day} {code}")
        prices[day, code] = values
    return days, scores, prices, hashes


def tradability(bar, previous):
    # Frozen one-tick rules use raw OHLC, while returns use adjusted prices.
    _, _, opening, high, low, close = bar
    prior_close = previous[-1]
    unfillable = abs(opening / prior_close - 1) >= 0.095 and (high - low) / opening <= 0.002
    unsellable = high <= low * 1.000001 and close / prior_close - 1 <= -0.095
    return unfillable, unsellable


def valid(price):
    return type(price) in (float, int) and math.isfinite(price) and price > 0


def usable(bar, previous):
    if not bar or not previous or not valid(previous[-1]) or not all(map(valid, bar)):
        return False
    adj_open, adj_close, opening, high, low, close = bar
    # Both ends of a session must use the same factor, even if only one is traded.
    open_factor, close_factor = adj_open / opening, adj_close / close
    return (
        low <= opening <= high
        and low <= close <= high
        and valid(open_factor)
        and valid(close_factor)
        and math.isclose(open_factor, close_factor, rel_tol=1e-9)
    )


def portfolio(quotes, cost):
    capital = RULES["portfolio"]["notional"]
    lot = RULES["portfolio"]["lot"]
    budget = capital / len(quotes)
    cash, held, slippage = capital, 0.0, 0.0
    slip = cost["slippage_rate"]
    records = []

    def commission(value):
        return max(value * cost["commission_rate"], cost["min_commission"])

    for code, opening, close, blocked, sealed in quotes:
        price = opening * (1 + slip)
        shares = math.floor(budget / price / lot) * lot
        while shares > 0 and shares * price + commission(shares * price) > budget + 1e-9:
            shares -= lot
        if blocked or not shares:
            records.append({"code": code, "status": "unfilled_limit_up" if blocked else "notional_below_lot"})
            continue
        buy = price * shares
        cash -= buy + commission(buy)
        slippage += shares * opening * slip
        record = {"code": code, "shares": shares, "buy_amount": buy, "buy_fee": commission(buy)}
        if sealed:
            held += shares * close
            record.update(status="retained_limit_down", mark=close)
        else:
            sale = shares * (close * (1 - slip))
            fee = commission(sale) + sale * cost["stamp_duty_rate"]
            cash += sale - fee
            slippage += shares * close * slip
            record.update(status="sold", sell_amount=sale, sell_fee=fee)
        records.append(record)
    # Match the original per-instrument accumulation order, also on Python 3.12+.
    totals = dict.fromkeys(("buy_amount", "sell_amount", "buy_fee", "sell_fee"), 0.0)
    for row in records:
        for key in totals:
            totals[key] += row.get(key, 0.0)
    return {
        **totals,
        "per_code": records,
        "cash": cash,
        "slippage": slippage,
        "retained_value": held,
        "n_unfilled": sum("shares" not in row for row in records),
        "n_retained": sum("mark" in row for row in records),
        "fees": totals["buy_fee"] + totals["sell_fee"],
        "net_return": (cash + held) / capital - 1,
    }


def evaluate(days, i, horizon, scores, prices, through, *, detailed=True):
    day = days[i]
    rows = scores.get((horizon, day))
    entry = days[i + 1] if i + 1 < len(days) else None
    exit_day = days[i + horizon] if i + horizon < len(days) else None
    block = {"score_date": day, "entry_date": entry, "exit_date": exit_day, "n_eligible": len(rows or [])}
    if rows is None:
        return dict(block, status="missing_score")
    if len(rows) < MIN_POOL:
        return dict(block, status="too_few_eligible")
    if exit_day is None or exit_day > through:
        return dict(block, status="pending")
    missing, quotes = [], []
    for row in rows:
        code = row["code"]
        first, prior = prices.get((entry, code)), prices.get((day, code))
        last, previous = prices.get((exit_day, code)), prices.get((days[i + horizon - 1], code))
        if not usable(first, prior) or not usable(last, previous):
            missing.append(code)
            continue
        quotes.append((code, first[0], last[1], tradability(first, prior)[0], tradability(last, previous)[1]))
    if missing:
        return dict(block, status="incomplete_prices", missing=missing)
    gross = [q[2] / q[1] - 1 for q in quotes]
    signals = [row["score"] for row in rows]
    if len(set(signals)) < 2 or len(set(gross)) < 2:
        return dict(block, status="undefined_rank_ic")
    block.update(
        status="complete", ic=float(spearmanr(signals, gross).statistic), mean_gross=float(np.mean(gross))
    )
    if detailed:
        top = math.ceil(0.20 * len(quotes))
        block.update(n_high=top, top_codes=[q[0] for q in quotes[:top]])
        for tier, suffix in (("primary", ""), ("double", "_2x")):
            for name, group in (("base", quotes), ("high", quotes[:top])):
                account = portfolio(group, RULES["costs"][tier])
                block[name + suffix] = account
                block[name + "_net" + suffix] = account["net_return"]
            block["net_excess" + suffix] = block["high_net" + suffix] - block["base_net" + suffix]
    return block


def estimate(values):
    if not values:
        return {"n": 0, "mean": None, "ci95": [None, None]}
    x = np.asarray(values, dtype=float)
    # The v1 statistic resamples complete periods, never instruments or overlapping days.
    draws = np.random.default_rng(20261208).choice(x, size=(10_000, len(x)), replace=True)
    return {
        "n": len(x),
        "mean": float(x.mean()),
        "ci95": np.quantile(draws.mean(axis=1), [0.025, 0.975]).tolist(),
    }


def summarize(days, scores, prices, through, horizon):
    periods, daily, missing = [], [], []
    for i, day in enumerate(days):
        if day > through:
            break
        fixed = i % horizon == 0
        block = evaluate(days, i, horizon, scores, prices, through, detailed=fixed)
        if fixed:
            periods.append(block)
        if block["status"] == "complete":
            daily.append({key: block[key] for key in ("score_date", "entry_date", "exit_date", "ic")})
        elif block["status"] == "missing_score":
            missing.append(day)
    complete = [p for p in periods if p["status"] == "complete"]
    estimates = {"rank_ic" if key == "ic" else key: estimate([p[key] for p in complete]) for key in METRICS}
    quarters = defaultdict(list)
    for p in complete:
        day = date.fromisoformat(p["score_date"])
        quarters[f"{day.year}Q{(day.month - 1) // 3 + 1}"].append(p)
    reasons = []
    if len(complete) < MIN_COUNT:
        reasons.append("insufficient_periods")
    if len(complete) == 1:
        reasons.append("single_period_degenerate_interval")
    if complete:
        for key in ("rank_ic", "net_excess"):
            lo, hi = estimates[key]["ci95"]
            if lo <= 0 <= hi:
                reasons.append(key + "_interval_contains_zero")
    return {
        "archive_dates": sorted(d for h, d in scores if h == horizon and d <= through),
        "missing_score_dates": missing,
        "n_complete_nonoverlap": len(complete),
        "periods": periods,
        **estimates,
        "quarters": {
            q: {
                "periods": len(ps),
                "mean_ic": float(np.mean([p["ic"] for p in ps])),
                "mean_net_excess": float(np.mean([p["net_excess"] for p in ps])),
            }
            for q, ps in quarters.items()
        },
        "daily_overlapping": {"n": len(daily), "rows": daily},
        "conclusion": "不足以判断" if reasons else "达到复核条件",
        "reasons": reasons,
    }


def verify_baseline(horizons):
    """Check all recalculated fields against frozen outputs, including per-instrument cash flows."""
    reference = frozen("step2_summary.json")["horizons"]
    checked = 0
    max_error = 0.0

    def compare(actual, old, path):
        nonlocal checked, max_error
        if isinstance(actual, dict):
            for key, value in actual.items():
                compare(value, old[key], f"{path}.{key}")
        elif isinstance(actual, list):
            for i, (item, expected) in enumerate(zip(actual, old, strict=True)):
                compare(item, expected, f"{path}[{i}]")
        else:
            checked += 1
            if isinstance(actual, float):
                max_error = max(max_error, abs(actual - old))
                if math.isclose(actual, old, rel_tol=1e-13, abs_tol=1e-14):
                    return
            if actual != old:
                raise ValueError(f"frozen comparison failed at {path}")

    for name, result in horizons.items():
        compare(
            {k: v for k, v in result.items() if k not in ("conclusion", "reasons", "missing_score_dates")},
            reference[name],
            name,
        )
        if result["missing_score_dates"] != RULES["archive"]["missing_trading_dates"]:
            raise ValueError(f"{name}: archived availability differs")
    return {"compared_fields": checked, "max_abs_error": max_error}


def replay(source, baseline=None):
    data = json.loads(source)
    through = data["through"]
    days, scores, prices, hashes = read_inputs(data)
    audit = {
        "as_of": through,
        "source_sha256": sha(source),
        "master_sha256": data["master_sha256"],
        "master_last_date": data["master_last_date"],
        "master_is_original": (data["master_sha256"] == INPUTS["master_snapshot"]["sha256"]),
        "calendar_sha256": sha(data["calendar"].encode()),
        "score_sha256": hashes,
        "price_rows": len(prices),
        "frozen_sha256": FROZEN,
        "tool_sha256": sha(Path(__file__).read_bytes()),
        "capture_tool_sha256": sha((HERE / "snapshot_inputs.py").read_bytes()),
        "python": platform.python_version(),
        "numpy": np.__version__,
        "scipy": scipy.__version__,
        "models": {
            f"{h}d": {key: model[key] for key in ("model_sha256", "model_text_sha256", "model_version")}
            for h, model in MODELS.items()
        },
    }
    if through != BASELINE:
        reference = json.loads(baseline) if baseline else {}
        if reference.get("through") != BASELINE:
            raise ValueError("a validated 2026-12-08 snapshot is required for extensions")
        _, _, original, _ = read_inputs(reference)
        if original != {key: row for key, row in prices.items() if key[0] <= BASELINE}:
            raise ValueError("historical price prefix changed; investigate before extending")
        audit.update(baseline_source_sha256=sha(baseline), matched_price_rows=len(original))
    old = {f"{h}d": summarize(days, scores, prices, BASELINE, h) for h in sorted(MODELS)}
    audit["baseline_verification"] = verify_baseline(old)
    results = (
        old
        if through == BASELINE
        else {f"{h}d": summarize(days, scores, prices, through, h) for h in sorted(MODELS)}
    )
    return {"as_of": through, "horizons": results}, audit


def write_reports(out, summary, audit):
    out.mkdir(mode=0o700, exist_ok=False)
    for name, item in (("summary", summary), ("audit", audit)):
        with (out / f"{name}.json").open("x", encoding="utf-8") as stream:
            json.dump(item, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
    for table in ("periods", "daily_overlapping"):
        fields = ["horizon", "score_date", "entry_date", "exit_date", "ic"]
        if table == "periods":
            fields += [
                "status",
                "n_eligible",
                "n_high",
                "high_net",
                "base_net",
                "net_excess",
                "high_net_2x",
                "base_net_2x",
                "net_excess_2x",
            ]
        with (out / f"{table}.csv").open("x", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            for h, result in summary["horizons"].items():
                rows = result[table] if table == "periods" else result[table]["rows"]
                writer.writerows(dict(row, horizon=h) for row in rows)
    checks = [f"{sha(path.read_bytes())}  {path.name}\n" for path in sorted(out.iterdir())]
    (out / "SHA256SUMS").write_text("".join(checks), encoding="ascii")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    report, evidence = replay(args.input.read_bytes(), args.baseline.read_bytes() if args.baseline else None)
    write_reports(args.out, report, evidence)
    for label, result in report["horizons"].items():
        print(label, result["n_complete_nonoverlap"], result["conclusion"])
