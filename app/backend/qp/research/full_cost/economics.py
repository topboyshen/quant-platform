"""Equal-cash-flow comparisons and prespecified uncertainty and expense scenarios."""

from __future__ import annotations

import math
import random
from statistics import median, quantiles

from qp.research.personal.ledger import INITIAL
from qp.research.personal.report import Row
from qp.research.return_sources.diagnostics import BLOCK, DRAWS, SEED

EXPENSES = [(x, 0) for x in (0, 100, 200, 300, 500, 1000, 2000)] + [(100, 600)]


def paired(active: list[Row], reference: list[Row]) -> list[Row]:
    rows = []
    for m, b in zip(active, reference, strict=True):
        if any(m[k] != b[k] for k in ("month", "through", "complete", "paid", "deposit")) or m["paid"] or m["deposit"]:
            raise ValueError("comparison requires matching, flow-free statements")
        rows.append(
            {
                "month": m["month"],
                "through": m["through"],
                "complete": m["complete"],
                "active": m["net"],
                "reference": b["net"],
                "spread": round(m["net"] - b["net"], 4),
                "active_end": m["ending"],
                "reference_end": b["ending"],
                "active_factor": m["ending"] / m["opening"],
                "reference_factor": b["ending"] / b["opening"],
                "dividend_delta": round(m["dividend"] - b["dividend"], 4),
                "commission_delta": round(m["commission"] - b["commission"], 4),
                "slippage_delta": round(m["slippage"] - b["slippage"], 4),
            }
        )
    return rows


def amounts(months: list[Row]) -> Row:
    end = months[-1]["reference_end"]
    dates = [m["reference_end"] for m in months if m["complete"]]
    if not dates or min(end, *dates) <= 0:
        raise ValueError("no complete reference months")
    factor = math.fsum(end / v for v in dates)
    edge = round(months[-1]["active_end"] - end, 4)
    return {
        "active": round(months[-1]["active_end"] - INITIAL, 4),
        "reference": round(end - INITIAL, 4),
        "spread": edge,
        "months": len(dates),
        "factor": factor,
        "initial_factor": end / INITIAL,
        "break_even": edge / factor,
    }


def scenario(row: Row, recurring: float, upfront: float) -> Row:
    nominal = recurring * row["months"] + upfront
    future = recurring * row["factor"] + upfront * row["initial_factor"]
    profit, edge = row["active"] - nominal, row["spread"] - future
    return {
        "nominal": nominal,
        "future": future,
        "cash_profit": row["active"] - recurring * row["months"] / 2 - upfront,
        "profit": profit,
        "edge": edge,
        "both": profit > 0 and edge > 0,
    }


def _draws(months: list[Row]) -> list[tuple[float, float, float]]:
    pairs = [(r["active_factor"], r["reference_factor"]) for r in months if r["complete"]]
    n = len(pairs)
    if any(not math.isfinite(x) or x <= 0 for pair in pairs for x in pair):
        raise ValueError("invalid monthly factors")
    if n < BLOCK:
        return []
    blocks = [pairs[i : i + BLOCK] for i in range(n - BLOCK + 1)]
    rng = random.Random(SEED)
    out = []
    for _ in range(DRAWS):
        sample = [pair for block in rng.choices(blocks, k=math.ceil(n / BLOCK)) for pair in block][:n]
        a = b = 1.0
        recurring = 0.0
        for x, y in sample:
            a *= x
            b *= y
            recurring = recurring * y + 1
        out.append(((a - b) * INITIAL, recurring, b))
    return out


def scenarios(months: list[Row], windows: list[Row]) -> Row:
    whole = amounts(months)
    years = [w for w in windows if w["start"].endswith("-01")]
    best = sorted(years, key=lambda w: (-w["spread"], w["start"]))[:2]
    rest = [w for w in years if w not in best]
    draws = _draws(months)
    values = []
    for recurring, upfront in EXPENSES:
        outcomes = [scenario(w, recurring, upfront) for w in windows]
        clean = [r for w, r in zip(windows, outcomes, strict=True) if not w["blocked"]]
        bounds = (
            quantiles((x - recurring * y - upfront * z for x, y, z in draws), n=40, method="inclusive") if draws else []
        )
        values.append(
            {
                "monthly": recurring,
                "cash": recurring / 2,
                "minutes": recurring * 0.3,
                "hourly_rate": 100,
                "upfront": upfront,
                **scenario(whole, recurring, upfront),
                "median": median(o["edge"] for o in outcomes) if outcomes else None,
                "ahead": sum(o["edge"] > 0 for o in outcomes),
                "profitable": sum(o["profit"] > 0 for o in outcomes),
                "both_count": sum(o["both"] for o in outcomes),
                "clean_count": len(clean),
                "clean_ahead": sum(o["edge"] > 0 for o in clean),
                "clean_median": median(o["edge"] for o in clean) if clean else None,
                "rest": math.fsum(scenario(w, recurring, upfront)["edge"] for w in rest) if rest else None,
                "low": bounds[0] if bounds else None,
                "high": bounds[-1] if bounds else None,
            }
        )
    return {
        "whole": whole,
        "windows": len(windows),
        "years": len(years),
        "removed": [w["start"] for w in best],
        "rest_break_even": math.fsum(w["spread"] for w in rest) / math.fsum(w["factor"] for w in rest)
        if rest
        else None,
        "median_break_even": median(w["break_even"] for w in windows) if windows else None,
        "draws": len(draws),
        "seed": SEED,
        "block": BLOCK,
        "cases": values,
    }


def screen(books: dict[str, Row], results: Row) -> Row:
    reasons = []
    zero = results["cases"][0]
    if books["Mr"]["drawdown"] > 0.15:
        reasons.append("drawdown_over_15pct")
    if zero["edge"] <= 0:
        reasons.append("nonpositive_edge")
    if zero["rest"] is not None and zero["rest"] <= 0:
        reasons.append("nonpositive_after_two_years")
    limits = [
        "previous_pause",
        "no_personal_limit",
        "unverified_execution",
        "no_independent_sample",
        "actual_cost_unknown",
    ]
    if zero["low"] is None or zero["low"] <= 0:
        limits.append("interval_not_positive")
    if books["L"]["unfilled"] or books["Mr"]["unfilled"]:
        limits.append("execution_gaps")
    if results["years"] < 3:
        limits.append("insufficient_years")
    return {"status": "paused", "stops": reasons, "limits": limits, "promotion_allowed": False}
