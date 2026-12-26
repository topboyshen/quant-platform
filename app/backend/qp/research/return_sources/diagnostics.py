"""Pre-specified screens on already observed history, never an approval test."""

from __future__ import annotations

import math
import random
from statistics import fmean, median, quantiles

from qp.research.personal.ledger import INITIAL
from qp.research.personal.report import Row

from .risk import STRESS, Portfolio, annual_volatility

SEED = 20261210
BLOCK = 4
DRAWS = 10_000
OVERHEAD = ((0, 0), (250, 250), (500, 500), (1000, 1000))


def bridge(values: dict[str, float]) -> Row:
    """All values are in CNY and from independent holdings on an identical calendar."""
    spread = values["Mr"] - values["Er"]
    selection = values["Mc"] - values["Ec"]
    m_resize = values["Mr"] - values["Mc"]
    e_resize = values["Er"] - values["Ec"]
    if abs(selection + m_resize - e_resize - spread) > 1e-6:
        raise ValueError("attribution does not add up")
    return {
        "spread": round(spread, 6),
        "selection": round(selection, 6),
        "sizing": round(m_resize - e_resize, 6),
        "m_resize": round(m_resize, 6),
        "e_resize": round(e_resize, 6),
        "uncapped": round(values["M"] - values["E"], 6),
    }


def paired_interval(months: list[Row]) -> Row:
    """Draw adjacent monthly return pairs, retaining time order within each block."""
    pairs = [(r["m_factor"], r["e_factor"]) for r in months if r["complete"]]
    n = len(pairs)
    if n < BLOCK or any(not math.isfinite(x) or x <= 0 for pair in pairs for x in pair):
        raise ValueError("invalid monthly factors")
    blocks = [pairs[i : i + BLOCK] for i in range(n - BLOCK + 1)]
    rng = random.Random(SEED)
    gaps = []
    for _ in range(DRAWS):
        sample = [pair for block in rng.choices(blocks, k=math.ceil(n / BLOCK)) for pair in block][:n]
        gaps.append(math.prod(m for m, _ in sample) ** (12 / n) - math.prod(e for _, e in sample) ** (12 / n))
    bounds = quantiles(gaps, n=40, method="inclusive")
    return {"months": n, "block": BLOCK, "draws": DRAWS, "seed": SEED, "low": bounds[0], "high": bounds[-1]}


def summary(a: Portfolio, rows: list[Row]) -> Row:
    """Measure observed risk, separately from any pre-trade volatility ceiling."""
    elapsed = (a.market.sessions[-1] - a.plans[a.market.sessions[0]].signal).days
    full = [r for r in rows if r["complete"]]
    worst = min(full, key=lambda m: m["net"] / m["opening"])
    last = rows[-1]
    plans = [day for day in a.daily if day["target"] is not None]
    total = a.balance - INITIAL
    if abs(total - math.fsum(m["net"] for m in rows)) > 0.01:
        raise ValueError("unbalanced continuous account")
    return {
        "net": round(total, 4),
        "end": last["ending"],
        "receivable": last["receivable"],
        "cagr": (a.balance / INITIAL) ** (365.25 / elapsed) - 1,
        "vol": annual_volatility([d["return"] for d in a.daily]),
        "drawdown": last["drawdown"],
        "drop": last["drawdown_amount"],
        "peak": last["drawdown_from"],
        "trough": last["drawdown_to"],
        "worst_month": worst["month"],
        "worst_return": worst["net"] / worst["opening"],
        "loss_months": sum(r["net"] < 0 for r in full),
        "commission": round(math.fsum(d["commission"] for d in a.daily), 6),
        "slippage": round(math.fsum(d["slippage"] for d in a.daily), 6),
        "rounding": round(math.fsum(d["rounding"] for d in a.daily), 6),
        "annual_turnover": a.turnover * 365.25 / elapsed,
        "avg_exposure": fmean(r["exposure"] for r in a.daily),
        "rebalances": len(plans),
        "scaled": sum(d["target"] < 1 for d in plans),
        "max_planned_vol": max(r["forecast"] * r["target"] for r in plans),
        "blocked": sum(i["kind"] == "rebalance_unfilled" for r in rows for i in r["issues"]),
        "stale": sum(i["kind"] == "stale_close" for r in rows for i in r["issues"]),
        "stress": [
            {"level": s, "first": next((r["day"] for r in a.daily if r["drawdown"] >= s), None)} for s in STRESS
        ],
    }


def overhead(continuous: dict[str, Row], months: list[Row]) -> Row:
    """Incremental expenses are external. The portfolios themselves are never debited."""
    m, e = continuous["Mr"], continuous["Er"]
    net = m["end"] - e["end"]
    completed = [x["e_end"] for x in months if x["complete"]]
    if not completed or min(completed) <= 0:
        raise ValueError("no complete funding dates")
    factor = math.fsum(e["end"] / end for end in completed)
    return {
        "months": len(completed),
        "factor": factor,
        "nominal_break_even": net / len(completed),
        "opportunity_break_even": net / factor,
        "annualized_equivalent": (m["cagr"] - e["cagr"]) * INITIAL / 12,
        "cases": [
            {
                "cash": cash,
                "time": time,
                "nominal_net": round(net - (cash + time) * len(completed), 4),
                "opportunity_net": round(net - (cash + time) * factor, 4),
            }
            for cash, time in OVERHEAD
        ],
        "actual_cash": None,
        "actual_time": None,
        "actual_net": None,
    }


def windows_summary(rows: list[Row]) -> Row:
    clean = [w for w in rows if not w["blocked"]]
    years = [w for w in rows if w["start"].endswith("-01")]
    strongest = sorted(years, key=lambda w: (-w["spread"], w["start"]))[:2]
    rest = [w for w in years if w not in strongest]
    return {
        "count": len(rows),
        "positive": sum(w["spread"] > 0 for w in rows),
        "median": median(w["spread"] for w in rows),
        "clean_count": len(clean),
        "clean_positive": sum(w["spread"] > 0 for w in clean),
        "clean_median": median(w["spread"] for w in clean) if clean else None,
        "years": len(years),
        "positive_years": sum(y["spread"] > 0 for y in years),
        "removed": [v["start"][:4] for v in strongest],
        "remaining": round(math.fsum(w["spread"] for w in rest), 4) if rest else None,
        "m_paid": sum(w["m_gap"] == 0 for w in rows),
        "e_paid": sum(w["e_gap"] == 0 for w in rows),
        "m_kept": sum(w["m_gap"] == 0 and w["m_end_draw"] >= INITIAL for w in rows),
        "e_kept": sum(w["e_gap"] == 0 and w["e_end_draw"] >= INITIAL for w in rows),
        "median_gap_m": median(w["m_gap"] for w in rows),
        "median_gap_e": median(w["e_gap"] for w in rows),
        "median_paired": median(w["draw_spread"] for w in rows),
    }


def screen(accounts: dict[str, Row], windows: Row, interval: Row) -> Row:
    """Report every failed rule in each cost case. No path from history to live promotion."""
    m, e = accounts["Mr"], accounts["Er"]
    stopped = []
    if m["net"] <= e["net"]:
        stopped.append("nonpositive_spread")
    if windows["remaining"] is not None and windows["remaining"] <= 0:
        stopped.append("concentrated_years")
    if m["drawdown"] > max(STRESS):
        stopped.append("drawdown_stress")
    return {
        "stop": stopped,
        "too_few_years": windows["years"] < 3,
        "interval_not_positive": interval["low"] <= 0,
        "larger_drawdown": m["drawdown"] > e["drawdown"],
        "realized_vol_gap": m["vol"] - e["vol"],
        "drawdown_reduction": accounts["M"]["drawdown"] - m["drawdown"],
    }
