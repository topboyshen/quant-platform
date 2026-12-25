"""Offline weekly MACD risk comparison. Reads a verified freeze, never the application DB."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import random
from collections import Counter, defaultdict
from collections.abc import Mapping
from pathlib import Path
from statistics import fmean, median, quantiles
from typing import Any

from qp.research.freeze import open_frozen_dataset
from qp.research.statistics.common import BLOCK_LENGTH, BOOTSTRAP_N, BOOTSTRAP_SEED
from qp.research.validation.parameters import C3_HORIZON, C3_PARAMETERS, COST_MODELS, LOT, NOTIONAL
from qp.research.validation.python_engine import manifest_window, weekly_event_rows
from qp.signals.return_convention import RETURN_CONVENTION_VERSION, compute_ledger

Row = dict[str, Any]
BarIndex = Mapping[tuple[str, dt.date], Row]


def _trade(code: str, enter: dt.date, exit_day: dt.date, bars: BarIndex, cost: str) -> Row:
    """Phase 4 requires positive volume and a usable price on the relevant side only."""
    record: Row = {"entry_date": enter.isoformat(), "net": None}
    for day, field in ((enter, "open"), (exit_day, "close")):
        bar = bars.get((code, day))
        if bar is None or any(v is None or not math.isfinite(v) or v <= 0 for v in (bar[field], bar["raw_volume"])):
            return {**record, "status": f"unverified_{field}"}
        record[field] = bar[field]
        record[f"{field}_adjusted"] = bar["has_adjust_record"]
    # Keep the original C3 ledger for reconciliation. Price provenance is a
    # separate check; a positive open and close may still use different units.
    opening, closing = record["open_adjusted"], record["close_adjusted"]
    if type(opening) is not bool or type(closing) is not bool:
        record["price_basis"] = "unknown"
    elif opening != closing:
        record["price_basis"] = "raw_close" if opening else "raw_open"
    else:
        record["price_basis"] = "adjusted" if opening else "raw"
    terms = COST_MODELS[cost]
    ledger = compute_ledger(
        record["open"],
        record["close"],
        notional=NOTIONAL,
        lot_size=LOT,
        commission_rate=float(terms["commission_rate"]),
        min_commission=float(terms["min_commission"]),
        slippage_rate=float(terms["slippage"]),
        stamp_duty_rate=float(terms["stamp_duty"]),
    )
    if ledger is None:
        return {**record, "status": "unaffordable"}
    return {
        **record,
        "status": "filled",
        "net": ledger.net_return,
        "shares": ledger.shares,
        "fees": ledger.buy_fee + ledger.sell_fee,
        "final_equity": ledger.final_equity,
    }


def pair_events(events: list[Row], sessions: list[dt.date], bars: BarIndex, cost: str) -> list[Row]:
    """Match on first decision. A later release changes the entry only, never the exit."""
    if sessions != sorted(set(sessions)):
        raise ValueError("sessions must be unique and increasing")
    index = {day: i for i, day in enumerate(sessions)}
    rows = []
    for event in events:
        d, code, signal_day = event["first_decision_date"], event["code"], event["data_date"]
        dates = sorted(event["allowed_dates"])
        if (
            d not in index
            or signal_day > d
            or any(day < d or day not in index for day in dates)
            or len(set(dates)) != len(dates)
            or event["allowed_any"] is not bool(dates)
            or event["allowed_first"] is not (d in dates)
        ):
            raise ValueError(f"inconsistent weekly decision history: {event['event_id']}")
        if event["allowed_first"]:
            continue
        first = dates[0] if dates else None
        end = index[d] + C3_HORIZON
        exit_day = sessions[end] if end < len(sessions) else None
        immediate: Row = {"status": "pending", "net": None}
        wait: Row = {"status": "pending", "net": None}
        delta = None
        if exit_day:
            immediate = _trade(code, sessions[index[d] + 1], exit_day, bars, cost)
            if first is not None and first < exit_day:
                wait = _trade(code, sessions[index[first] + 1], exit_day, bars, cost)
            else:
                wait = {"status": "cash", "net": 0.0}
            if immediate["net"] is not None and wait["net"] is not None:
                delta = wait["net"] - immediate["net"]
        paths = {"immediate": immediate, "wait": wait}
        mixed = [name for name, leg in paths.items() if leg.get("price_basis") in ("raw_open", "raw_close")]
        unknown = [name for name, leg in paths.items() if leg.get("price_basis") == "unknown"]
        rows.append(
            {
                "id": event["event_id"],
                "code": code,
                "data_date": signal_day.isoformat(),
                "decision_date": d.isoformat(),
                "week": (signal_day - dt.timedelta(days=signal_day.weekday())).isoformat(),
                "first_level": event["first_level"],
                "first_allowed": first.isoformat() if first else None,
                "c2": bool(first and event["first_level"] == "critical"),
                "exit_date": exit_day.isoformat() if exit_day else None,
                "immediate": immediate,
                "wait": wait,
                "single_end_fallback": mixed,
                "unknown_basis": unknown,
                "cash": 0.0 if exit_day else None,
                "delta": delta,
            }
        )
    return rows


def _week_blocks(rows: list[Row], draws: int) -> Row:
    """Resample complete calendar weeks together, including intervening weeks with no signals."""
    weeks: dict[dt.date, list[float]] = defaultdict(list)
    for row in rows:
        weeks[dt.date.fromisoformat(row["week"])].append(row["delta"])
    result: Row = {
        "weeks": len(weeks),
        "equal_week_mean": fmean(map(fmean, weeks.values())) if weeks else None,
        "event_mean_ci95": None,
    }
    if len(weeks) < 2 or not draws:
        return result
    start = min(weeks)
    length = (max(weeks) - start).days // 7 + 1
    if length <= BLOCK_LENGTH:
        return result
    series = [weeks.get(start + dt.timedelta(weeks=i), []) for i in range(length)]
    blocks = []
    for i in range(length - BLOCK_LENGTH + 1):
        block = series[i : i + BLOCK_LENGTH]
        blocks.append((sum(map(sum, block)), sum(map(len, block))))
    rng = random.Random(BOOTSTRAP_SEED)
    samples = []
    for _ in range(draws):
        selected = rng.choices(blocks, k=math.ceil(length / BLOCK_LENGTH))
        total = sum(n for _, n in selected)
        if total:
            samples.append(sum(value for value, _ in selected) / total)
    if len(samples) >= 2:
        bounds = quantiles(samples, n=40, method="inclusive")
        result.update(event_mean_ci95=[bounds[0], bounds[-1]], draws_used=len(samples))
    return result


def summarize(rows: list[Row], draws: int = BOOTSTRAP_N) -> Row:
    paired = [r for r in rows if r["delta"] is not None]
    delta = [r["delta"] for r in paired]
    return {
        "events": len(rows),
        "paired": len(paired),
        "never_released": sum(r["first_allowed"] is None for r in rows),
        "never_released_fraction": fmean(r["first_allowed"] is None for r in rows) if rows else None,
        "unpaired_reasons": dict(
            Counter(f"{r['immediate']['status']}/{r['wait']['status']}" for r in rows if r["delta"] is None)
        ),
        "mean_immediate": fmean(r["immediate"]["net"] for r in paired) if paired else None,
        "mean_wait": fmean(r["wait"]["net"] for r in paired) if paired else None,
        "mean_delta": fmean(delta) if paired else None,
        "median_delta": median(delta) if paired else None,
        "wait_better": sum(x > 0 for x in delta),
        "wait_worse": sum(x < 0 for x in delta),
        "loss_avoided": sum(r["immediate"]["net"] < 0 and r["delta"] > 0 for r in paired),
        "upside_missed": sum(r["immediate"]["net"] > 0 and r["delta"] < 0 for r in paired),
        **_week_blocks(paired, draws),
    }


def _breakdown(rows: list[Row], key: str) -> dict[str, Row]:
    groups: dict[str, list[Row]] = defaultdict(list)
    for row in rows:
        group = row["decision_date"][:7] if key == "month" else row["code"]
        groups[group].append(row)
    n = sum(row["delta"] is not None for row in rows)
    output = {}
    for name, members in sorted(groups.items()):
        values = [r["delta"] for r in members if r["delta"] is not None]
        output[name] = {
            "events": len(members),
            "paired": len(values),
            "fraction": len(members) / len(rows),
            "mean_delta": fmean(values) if values else None,
            "contribution": sum(values) / n if values else None,
        }
    return output


def analyze(rows: list[Row], draws: int = BOOTSTRAP_N) -> Row:
    by_code = _breakdown(rows, "code")
    contribution = {k: v["contribution"] for k, v in by_code.items() if v["contribution"] is not None}
    exclusions = {}
    if contribution:
        largest = max(contribution, key=lambda k: abs(contribution[k]))
        positive = max(contribution, key=lambda k: contribution[k])
        for code in sorted({largest, positive} if contribution[positive] > 0 else {largest}):
            exclusions[code] = summarize([r for r in rows if r["code"] != code], draws)
    mixed = [r for r in rows if r["single_end_fallback"]]
    clean = [r for r in rows if not r["single_end_fallback"] and not r["unknown_basis"]]
    return {
        "all": summarize(rows, draws),
        "c2": summarize([r for r in rows if r["c2"]], draws),
        "later_released": summarize([r for r in rows if r["first_allowed"]], draws),
        "never_released": summarize([r for r in rows if not r["first_allowed"]], draws),
        "by_code": by_code,
        "by_month": _breakdown(rows, "month"),
        "excluding": exclusions,
        "price_basis_audit": {
            "single_end_events": len(mixed),
            "single_end_pairs": sum(r["delta"] is not None for r in mixed),
            "single_end_paths": dict(Counter(path for r in mixed for path in r["single_end_fallback"])),
            "unknown_events": sum(bool(r["unknown_basis"]) for r in rows),
            "filled_by_basis": dict(
                Counter(
                    r[path]["price_basis"]
                    for r in rows
                    for path in ("immediate", "wait")
                    if r[path]["status"] == "filled"
                )
            ),
            "warning": "insufficient_evidence_inconsistent_price_basis" if len(clean) != len(rows) else None,
            "excluding_single_end_or_unknown": {
                "all": summarize(clean, draws),
                "c2": summarize([r for r in clean if r["c2"]], draws),
            },
        },
        "events": rows,
    }


def study(path: Path) -> Row:
    dataset = open_frozen_dataset(path)
    start, end = manifest_window(dataset)
    calendar = [r for r in dataset.read_table("calendar").to_pylist() if start <= r["date"] <= end]
    calendar.sort(key=lambda r: r["date"])
    if len(calendar) != (end - start).days + 1 or any(
        row["date"] != start + dt.timedelta(days=i) or type(row["is_open"]) is not bool
        for i, row in enumerate(calendar)
    ):
        raise ValueError("incomplete frozen calendar")
    sessions = [r["date"] for r in calendar if r["is_open"]]
    events = weekly_event_rows(dataset)
    cols = ["code", "date", "open", "close", "raw_volume", "has_adjust_record"]
    prices = dataset.read_table("bars_adjusted").select(cols)
    bars = {(r["code"], r["date"]): r for r in prices.to_pylist()}
    if len(bars) != len(prices):
        raise ValueError("duplicate frozen price")
    return {
        "protocol": "weekly-risk-pairs.v3",
        "promotion_allowed": False,
        "independent_unseen_holdout": False,
        "dataset": {"manifest_sha256": dataset.manifest_sha256, "window": [start.isoformat(), end.isoformat()]},
        "weekly_events": len(events),
        "convention": RETURN_CONVENTION_VERSION,
        "execution": C3_PARAMETERS,
        "bootstrap": {
            "seed": BOOTSTRAP_SEED,
            "block_weeks": BLOCK_LENGTH,
            "draws": BOOTSTRAP_N,
            "week_basis": "data_date",
        },
        "results": {cost: analyze(pair_events(events, sessions, bars, cost)) for cost in COST_MODELS},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = json.dumps(study(args.dataset), ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2)
    with args.out.open("x", encoding="utf-8") as out:
        out.write(result + "\n")


if __name__ == "__main__":
    main()
