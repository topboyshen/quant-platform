"""Rates and paired contrasts. Unknown, censored, path and rank denominators stay separate."""

from __future__ import annotations

import math
import random
from collections import defaultdict
from statistics import fmean, median, quantiles

from qp.research.personal.report import Row
from qp.research.return_sources.diagnostics import BLOCK, DRAWS, SEED

from . import HORIZONS


def ratio(num: int, den: int) -> float | None:
    return num / den if den else None


def rate_difference(hits: int, n: int, others: int, m: int) -> float | None:
    return hits / n - others / m if n and m else None


def count(rows: list[Row]) -> Row:
    available = [x for x in rows if x["rank"] is not None]
    price = [x["change"] for x in available]
    path = [x["severe"] for x in rows if x["severe"] is not None]
    return dict(
        planned=len(rows),
        observed=len(available),
        missing=len(rows) - len(available),
        bottom=sum(x["bottom"] for x in available),
        top=sum(x["top"] for x in available),
        lower=sum(x["lower"] for x in available),
        upper=sum(x["upper"] for x in available),
        negative=sum(x < 0 for x in price),
        loss_rate=ratio(sum(x < 0 for x in price), len(price)),
        mean=fmean(price) if price else None,
        median=median(price) if price else None,
        relative=fmean(x["relative"] for x in available) if available else None,
        paths=len(path),
        severe=sum(path),
        severe_rate=ratio(sum(path), len(path)),
    )


def auc(usable: list[Row]) -> float | None:
    bad = [x["score"] for x in usable if x["bottom"]]
    other = [x["score"] for x in usable if not x["bottom"]]
    return ratio(sum(2 * int(a > b) + int(a == b) for a in bad for b in other), 2 * len(bad) * len(other))


def diagnostic(rows: list[Row]) -> Row:
    known = [r for r in rows if r["warn"] is not None]
    usable = [r for r in known if r["rank"] is not None]
    by_group: dict[str, list[Row]] = defaultdict(list)
    for r in usable:
        by_group[r["event"]].append(r)
    pairs = []
    for group in by_group.values():
        x = [r["bottom"] for r in group if r["warn"]]
        y = [r["bottom"] for r in group if not r["warn"]]
        if x and y:
            pairs.append(fmean(x) - fmean(y))
    w = count([r for r in known if r["warn"]])
    k = count([r for r in known if not r["warn"]])
    total = count(known)
    return dict(
        planned=len(rows),
        known=len(known),
        unknown=len(rows) - len(known),
        observed=len(usable),
        missing=total["missing"],
        warnings=w["planned"],
        coverage=ratio(w["planned"], len(known)),
        alerted=w["observed"],
        retained=k["observed"],
        caught=w["bottom"],
        missed=k["bottom"],
        false_alarms=w["observed"] - w["bottom"],
        lost_top=w["top"],
        kept_top=k["top"],
        precision=ratio(w["bottom"], w["observed"]),
        base_rate=ratio(total["bottom"], len(usable)),
        rest_rate=ratio(k["bottom"], k["observed"]),
        recall=ratio(w["bottom"], total["bottom"]),
        retention=ratio(k["top"], total["top"]),
        delta=rate_difference(w["bottom"], w["observed"], k["bottom"], k["observed"]),
        lower_delta=rate_difference(w["lower"], w["observed"], k["lower"], k["observed"]),
        severe_delta=rate_difference(w["severe"], w["paths"], k["severe"], k["paths"]),
        auc=auc(usable),
        mixed_events=len(pairs),
        within=fmean(pairs) if pairs else None,
        warning=w,
        keep=k,
        unknowns=count([r for r in rows if r["warn"] is None]),
    )


def interval(rows: list[Row], complete: list[str]) -> Row:
    if len(complete) < BLOCK or len(set(complete)) != len(complete) or complete != sorted(complete):
        raise ValueError("insufficient or disordered months")
    months = {month: [0, 0, 0, 0] for month in complete}
    for r in rows:
        m = r["entry"][:7]
        if r["warn"] is None or r["rank"] is None or m not in months:
            continue
        index = 0 if r["warn"] else 2
        months[m][index] += int(r["bottom"])
        months[m][index + 1] += 1
    cells = list(months.values())
    n = len(cells)
    blocks = [cells[i : i + BLOCK] for i in range(n - BLOCK + 1)]
    rng = random.Random(SEED)
    values = []
    for _ in range(DRAWS):
        sample = [line for piece in rng.choices(blocks, k=math.ceil(n / BLOCK)) for line in piece][:n]
        a, b, c, d = map(sum, zip(*sample, strict=True))
        val = rate_difference(a, b, c, d)
        if val is not None:
            values.append(val)
    adequate = bool(values) and len(values) >= 0.95 * DRAWS
    q = quantiles(values, n=40, method="inclusive") if adequate and len(values) > 1 else []
    totals = list(map(sum, zip(*cells, strict=True)))
    return dict(
        months=n,
        counts=totals,
        estimate=rate_difference(*totals),
        defined=len(values),
        omitted=DRAWS - len(values),
        low=q[0] if q else None,
        high=q[-1] if q else None,
    )


def describe(labels: list[Row], months: list[str]) -> tuple[list[Row], list[Row], list[Row]]:
    checks = []
    scores = []
    changes = []
    for scope in ("admitted", "all"):
        source = [r for r in labels if scope == "all" or r["admission"] == "admitted"]
        for offset, horizon in HORIZONS:
            group = [r for r in source if (r["offset"], r["horizon"]) == (offset, horizon)]
            keys = dict(scope=scope, offset=offset, horizon=horizon)
            bounds = interval(group, months) if scope == "admitted" and horizon == 20 else None
            checks.append(dict(**keys, **diagnostic(group), interval=bounds))
            for grade in (0, 1, 2, 3, None):
                scores.append(dict(**keys, score=grade, **count([r for r in group if r["score"] == grade])))
            if offset:
                for prev in ("sustained", "mixed", "warning", "unknown"):
                    for state in ("sustained", "mixed", "warning", "unknown"):
                        cohort = [r for r in group if (r["first"], r["state"]) == (prev, state)]
                        changes.append(dict(scope=scope, first=prev, state=state, **count(cohort)))
    return checks, scores, changes


def flag(d: Row) -> str:
    delta = d["delta"]
    lower = d["interval"]["low"]
    if delta is not None and delta <= 0:
        return "unsupported"
    if delta is None or lower is None or lower <= 0:
        return "uncertain"
    return "historical_only"
