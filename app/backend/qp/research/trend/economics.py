"""Paired twenty-session blocks, payment-date discounting, and planning-only sensitivity."""

from __future__ import annotations

import math
import random
from statistics import fmean, median, quantiles, stdev

from qp.research.full_cost.economics import EXPENSES, amounts, scenario
from qp.research.personal.ledger import INITIAL
from qp.research.personal.report import Row
from qp.research.return_sources.diagnostics import BLOCK, DRAWS, SEED

Period = tuple[float, float, float]


def periods(a: list[Row], b: list[Row], months: list[Row]) -> list[Period]:
    payments = {m["through"] for m in months if m["complete"]}
    if not a or [d["day"] for d in a] != [d["day"] for d in b]:
        raise ValueError("unpaired daily ledgers")
    left = right = INITIAL
    out = []
    for i in range(19, len(a), 20):
        x, y = a[i]["nav"], b[i]["nav"]
        # Carry each fee from its actual payment close to the block end first.
        factor = math.fsum(y / d["nav"] for d in b[i - 19 : i + 1] if d["day"] in payments)
        out.append((x / left, y / right, factor))
        left, right = x, y
    return out


def _draws(pairs: list[Period], block: int) -> list[Period]:
    if len(pairs) < block:
        return []
    rng = random.Random(SEED)
    n = len(pairs)
    groups = [pairs[i : i + block] for i in range(n - block + 1)]
    out = []
    for _ in range(DRAWS):
        sampled = [p for g in rng.choices(groups, k=math.ceil(n / block)) for p in g][:n]
        a = b = 1.0
        cost = 0.0
        for x, y, k in sampled:
            a *= x
            b *= y
            cost = cost * y + k
        out.append((INITIAL * (a - b), cost, b))
    return out


def diagnostics(months: list[Row], a: list[Row], b: list[Row], windows: list[Row]) -> Row:
    full = amounts(months)
    pairs = periods(a, b, months)
    years = [r for r in windows if r["start"].endswith("-01")]
    best = sorted(years, key=lambda v: (-v["spread"], v["start"]))[:2]
    other = [r for r in years if r not in best]
    results = []
    for block in (BLOCK, 2, 6):
        paths = _draws(pairs, block)
        for recurring, upfront in EXPENSES:
            edge = [delta - recurring * k - upfront * f for delta, k, f in paths]
            qs = quantiles(edge, n=40, method="inclusive") if edge else []
            removed = math.fsum(r["spread"] - r["factor"] * recurring for r in other)
            if other:
                removed -= upfront * other[0]["initial_factor"]
            results.append(
                {
                    "block": block,
                    "monthly": recurring,
                    "upfront": upfront,
                    **scenario(full, recurring, upfront),
                    "low": qs[0] if qs else None,
                    "high": qs[-1] if qs else None,
                    "without_top_two": removed if other else None,
                    "wins": sum(scenario(r, recurring, upfront)["edge"] > 0 for r in windows),
                }
            )
    return {
        **full,
        "periods": len(pairs),
        "dropped_tail": len(a) % 20,
        "best": [r["start"][:4] for r in best],
        "years": len(years),
        "cases": results,
        "median_window": median(r["spread"] for r in windows) if windows else None,
    }


def feasibility(pairs: list[Period]) -> Row:
    """Exploratory power for a mean paired return, not the compound P&L decision test."""
    if len(pairs) < BLOCK + 1:
        return {"status": "insufficient", "cases": []}
    diffs = [(a - b) * INITIAL for a, b, _ in pairs]
    groups = [diffs[i : i + BLOCK] for i in range(len(diffs) - BLOCK + 1)]
    rng = random.Random(SEED)
    cases = []
    for count in (12, 24, 48):
        sample = [fmean(v for g in rng.choices(groups, k=count // BLOCK) for v in g) for _ in range(DRAWS)]
        # Recenter the actual moving-block distribution, including edge effects.
        center = fmean(sample)
        noise = [x - center for x in sample]
        cutoff = quantiles(noise, n=40, method="inclusive")[-1]
        for yearly in (3000, 6000):
            effect = yearly * 20 / 252
            cases.append(
                {
                    "periods": count,
                    "sessions": 20 * count,
                    "annual": yearly,
                    "cutoff": cutoff,
                    "detection": sum(x + effect > cutoff for x in noise) / DRAWS,
                    "nominal_at_100": count * 20 * 12 * 100 / 252,
                }
            )
    mu = fmean(diffs)
    denom = math.fsum((v - mu) ** 2 for v in diffs)
    return {
        "status": "exploratory",
        "period_sd": stdev(diffs),
        "lag_one": math.fsum((x - mu) * (y - mu) for x, y in zip(diffs, diffs[1:], strict=False)) / denom
        if denom
        else None,
        "cases": cases,
    }


def verdict(cases: dict[str, Row]) -> Row:
    base = cases["standard"]
    stress = [k for k, r in cases.items() if r["economics"]["spread"] <= 0]
    over = [k for k in ("standard", "double", "adverse") if cases[k]["stats"]["T"]["drawdown"] > 0.15]
    worse = [
        k
        for k in ("standard", "double", "adverse")
        if cases[k]["stats"]["T"]["drawdown"] > cases[k]["stats"]["M"]["drawdown"]
    ]
    failed = base["economics"]["spread"] <= 0
    return {
        "status": "stop" if failed else "pause" if over or worse else "insufficient",
        "economic_veto": failed,
        "nonpositive": stress,
        "over_15": over,
        "worse_than_M": worse,
        "insufficient": ["fixed_snapshot", "index_proxy", "execution", "expenses", "independent_sample"],
        "risk_only": base["stats"]["T"]["drawdown"] < base["stats"]["M"]["drawdown"],
        "independent_review": False,
    }
