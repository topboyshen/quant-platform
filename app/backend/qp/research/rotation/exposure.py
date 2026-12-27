"""Two consecutive capital matches per session, without leveraging either side or refunding charges."""

from __future__ import annotations

import math
from collections import Counter

from qp.research.persistence.attribution import cents
from qp.research.personal.report import Row
from qp.research.return_sources.diagnostics import BLOCK

from .diagnostics import bounds, paths
from .portfolio import Ledger

COSTS = ("commission", "transfer", "stamp", "slippage")


def legs(log: Ledger) -> list[Row]:
    trades: Counter[str] = Counter()
    for sale in log.trades:
        trades[sale["day"]] += sum(cents(sale[k]) for k in COSTS)
    prior = 0
    rows = []
    for day, post in zip(log.daily, log.post_open, strict=True):
        when = day["day"]
        fee = trades.pop(when, 0)
        after = cents(day["invested"])
        net = cents(day["nav"]) - cents(day["opening"])
        intraday = after - post
        night = net + fee - intraday
        if day["paid"] or min(post, after, prior, fee) < 0 or (not prior and night) or (not post and intraday):
            raise ValueError("withdrawal or return without capital")
        rows.append(
            dict(
                day=when,
                prior=prior / 100,
                post=post / 100,
                overnight=night / 100,
                intraday=intraday / 100,
                fees=fee / 100,
                net=net / 100,
            )
        )
        prior = after
    if trades:
        raise ValueError("off-calendar fees")
    return rows


def match(x: Row, y: Row) -> Row:
    if x["day"] != y["day"]:
        raise ValueError("unpaired session")
    row: Row = dict(day=x["day"])
    for k in ("prior", "post", "overnight", "intraday", "fees", "net"):
        row[k] = x[k]
        row["A_" + k] = y[k]
    for capital, leg in (("prior", "overnight"), ("post", "intraday")):
        common = min(x[capital], y[capital])
        row["common_" + capital] = common
        for label, r in (("", x), ("A_", y)):
            row["scaled_" + label + leg] = r[leg] * (common / r[capital]) if common else 0.0
    for label, r in (("", x), ("A_", y)):
        row["matched_" + label + "net"] = (
            row["scaled_" + label + "overnight"] + row["scaled_" + label + "intraday"] - r["fees"]
        )
    row["actual"] = round(x["net"] - y["net"], 2)
    row["matched"] = row["matched_net"] - row["matched_A_net"]
    row["unmatched"] = row["actual"] - row["matched"]
    return row


def explain(rows: list[Row], months: list[str], *, intervals: bool) -> Row:
    summary: Row = {k: math.fsum(r[k] for r in rows) for k in rows[0] if k != "day"}
    x = summary["prior"] + summary["post"]
    y = summary["A_prior"] + summary["A_post"]
    common = summary["common_prior"] + summary["common_post"]
    summary.update(
        overlap=common / max(x, y) if max(x, y) else None,
        normalized=(summary["net"] / x - summary["A_net"] / y) * min(x, y) if min(x, y) > 0 else None,
    )
    if intervals:
        monthly = [math.fsum(r["matched"] for r in rows if r["day"][:7] == m) for m in months]
        summary["months"] = monthly
        summary["intervals"] = [
            dict(block=size, **bounds([math.fsum(map(monthly.__getitem__, path)) for path in paths(len(months), size)]))
            for size in (BLOCK, 2, 6)
        ]
    return summary


def compare(logs: dict[str, Ledger], months: list[str]) -> tuple[dict[str, Row], list[Row], list[Row]]:
    reference = legs(logs["A"])
    details: list[Row] = []
    totals = {}
    raw: list[Row] = []
    for book, log in logs.items():
        values = legs(log)
        raw.extend(dict(book=book, **r) for r in values)
        if book == "A":
            continue
        paired = [match(r, a) for r, a in zip(values, reference, strict=True)]
        details.extend(dict(book=book, **r) for r in paired)
        totals[book] = explain(paired, months, intervals=book == "R")
    return totals, raw, details
