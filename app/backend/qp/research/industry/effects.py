"""Post-decision comparisons. No forward return or account result enters selection."""

from __future__ import annotations

import math
from statistics import fmean

from qp.research.personal.market import Date, Market
from qp.research.personal.report import Row

from . import BOOKS, BY_CODE
from .account import Band, Ledger
from .members import Stocks
from .panel import Panel, forward


def mean(values: list[float | None]) -> float | None:
    known = [x for x in values if x is not None]
    return fmean(known) if known else None


def opening(market: Market, c: str, start: Date, end: Date | None) -> float | None:
    if end is None:
        return None
    first, last = market.bars[start].get(c), market.bars[end].get(c)
    if not first or not last or min(first.volume, last.volume) <= 0:
        return None
    return last.adjusted_open / first.adjusted_open - 1


def cycle_evidence(band: Band, decisions: list[Row], stocks: Stocks, panel: Panel) -> tuple[list[Row], list[Row]]:
    dates = {day: i for i, day in enumerate(stocks.dates)}
    days = band.market.sessions
    cycles, outcomes = [], []
    previous: dict[str, bool | None] = {}
    prior: dict[str, tuple[str, ...]] = {}
    for i in range(0, len(days), 20):
        day, end = days[i], days[i + 20] if i + 20 < len(days) else None
        signal = band.before[day]
        decision = decisions[i]
        if decision["signal"] != str(signal.day) or decision["evidence"] != signal.record["seal"]:
            raise ValueError("unsealed cycle")
        baskets = decision["baskets"]
        stamp = dict(signal=str(signal.day), day=str(day), end=str(end) if end else None)
        changes = {}
        for k in BOOKS:
            changes[k] = [c for c in baskets.get(k, ()) if c not in prior.get(k, ())]
        d, p = baskets.get("D", ()), baskets.get("P", ())
        added = [c for c in d if c not in p]
        displaced = [c for c in p if c not in d]
        returns = {}
        for c, group in sorted(BY_CODE.items()):
            r = signal.rows[c]
            state = r["leader"]
            last = previous.get(c)
            if state is None or last is None:
                change = "unknown" if state is None else "first"
            elif state:
                change = "kept" if last else "formed"
            else:
                change = "lost" if last else "none"
            previous[c] = state
            bucket = panel.cohorts.get((signal.day, group), [])
            stock = forward(stocks, bucket, dates[day], dates[end] if end else len(dates))
            returns[c] = opening(band.market, c, day, end)
            outcomes.append(
                {
                    **stamp,
                    "code": c,
                    "group": group,
                    "change": change,
                    "leader": state,
                    "price": r["price"],
                    "active": r["active"],
                    "common": r["common"],
                    "D": c in d,
                    "P": c in p,
                    "added": c in added,
                    "displaced": c in displaced,
                    "role": "confirmed" if c in d and state else "fill" if c in d else "out",
                    "ret": returns[c],
                    **stock,
                }
            )
        # Never drop a missing leg and silently redistribute its weight.
        gross = {}
        for k in BOOKS:
            legs = [returns[c] for c in baskets.get(k, ())]
            gross[k] = mean(legs) if legs and None not in legs else None
        cycles.append(
            {
                **stamp,
                "common": decision["common"],
                "baskets": baskets,
                "changes": changes,
                "reselect": decision["reselect"],
                "leaders": signal.record["leaders"],
                "fills": [c for c in d if not signal.rows[c]["leader"]],
                "added": added,
                "displaced": displaced,
                "gross": gross,
                "choice": (gross["D"] - gross["P"]) / 2 if gross["D"] is not None and gross["P"] is not None else None,
            }
        )
        if baskets:
            prior = baskets
    return cycles, outcomes


def contrast(outcomes: list[Row]) -> list[Row]:
    """First equal weight within an anchor date, then across paired dates."""
    rows = []
    for test, yes, no in [
        ("confirmation", "leader", "price_only"),
        ("replacement", "added", "displaced"),
        ("persistence", "kept", "lost"),
        ("formation", "formed", "none"),
        ("activity", "active", "inactive"),
    ]:
        pairs: dict[str, dict[str, list[Row]]] = {}
        for r in outcomes:
            if not r["common"] or not r["end"]:
                continue
            flags = dict(
                r,
                price_only=r["price"] and not r["leader"],
                active=r["leader"] and r["active"],
                inactive=r["leader"] and not r["active"],
            )
            side = yes if flags.get(yes) or r["change"] == yes else no if flags.get(no) or r["change"] == no else None
            if side:
                pairs.setdefault(r["day"], {yes: [], no: []})[side].append(r)
        for metric in ("ret", "stock_ew", "stock_cap"):
            aligned = []
            for day, pair in pairs.items():
                a, b = [pair[side] for side in (yes, no)]
                if not a or not b or any(r[metric] is None for r in a + b):
                    continue
                aligned.append((day, fmean(r[metric] for r in a), fmean(r[metric] for r in b)))
            rows.append(
                dict(
                    test=test,
                    left=yes,
                    right=no,
                    metric=metric,
                    n=len(aligned),
                    left_mean=mean([a for _, a, _ in aligned]),
                    right_mean=mean([b for _, _, b in aligned]),
                    delta=mean([a - b for _, a, b in aligned]),
                    wins=sum(a > b for _, a, b in aligned),
                )
            )
    return rows


def realized(cycles: list[Row], a: Ledger, b: Ledger) -> list[Row]:
    previous = 0.0
    out = []
    for j, r in enumerate(cycles):
        first, stop = j * 20, min(len(a.daily), j * 20 + 20)
        current = a.daily[stop - 1]["nav"] - b.daily[stop - 1]["nav"]
        if r["day"] != a.daily[first]["day"]:
            raise ValueError("misaligned block")
        out.append(
            {
                "day": r["day"],
                "through": a.daily[stop - 1]["day"],
                "days": stop - first,
                "different": bool(r["added"]),
                "reselect": r["reselect"],
                "actual_days_different": sum(
                    set(a.daily[t]["positions"]) != set(b.daily[t]["positions"]) for t in range(first, stop)
                ),
                "edge": current - previous,
                "cumulative": current,
            }
        )
        previous = current
    return out


def concentration(book: Ledger) -> Row:
    exposure = [sum(w.values()) for w in book.weights]
    return {
        "max_exposure": max(exposure),
        "max_group": max(max(w.values(), default=0) for w in book.weights),
        "invested_days": sum(x > 0 for x in exposure),
        "unfilled_orders": book.shortfalls,
        "residual_days": sum(bool(r["ceilings"]) for r in book.daily),
        "days_over_half": sum(x > 0.5 for x in exposure),
        "average_positions": fmean(len(w) for w in book.weights),
        "mean_weight": {c: fmean(w.get(c, 0) for w in book.weights) for c in sorted(BY_CODE)},
    }


def components(ledgers: dict[str, list[Row]], stats: dict[str, Row]) -> list[Row]:
    rows: list[Row] = []
    for c in sorted(BY_CODE):
        amounts = {k: math.fsum(m["attribution"].get(c, 0) for m in ledgers[k]) for k in BOOKS}
        rows.append({"code": c, "group": BY_CODE[c], **amounts, "delta": amounts["D"] - amounts["P"]})
    for key in BOOKS:
        s = stats[key]
        total = math.fsum(r[key] for r in rows) - s["commission"] - s["slippage"] + s["rounding"]
        if abs(total - s["net"]) > 0.01:
            raise ValueError("unreconciled industry attribution")
    return rows
