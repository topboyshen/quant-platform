"""After sealing decisions, weight seats within occurrences, then weight occurrences equally."""

from __future__ import annotations

from statistics import fmean

from qp.research.leaders import HOLD
from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.personal.report import Row
from qp.research.rotation.diagnostics import interval
from qp.research.rotation.outcomes import future
from qp.research.trend.signals import BENCH

from . import CHECK


def score(tape: Tape, e: Event, last: int, ticket: Row) -> tuple[Row, list[Row]]:
    lo, hi = e.t + CHECK + 1, e.t + HOLD + 1

    def returns(c: str) -> float | None:
        if hi > last:
            return None
        a, b = tape.quote(lo, c), tape.quote(hi, c)
        return b.adjusted_open / a.adjusted_open - 1 if a and b else None

    panel: list[Row] = [dict(event=e.key, code=c, change=returns(c)) for c in e.eligible() if c not in e.picks["A"]]
    known = [p["change"] for p in panel if p["change"] is not None]
    mean = fmean(known) if len(known) >= ticket["needed"] else None
    seats = []
    for s in ticket["seats"]:
        c = s["code"]
        r = returns(c)
        end = tape.quote(hi, c) if hi <= last else None
        rel = r - mean if r is not None and mean is not None else None
        recovered = end.adjusted_open >= tape.stocks.prices[c].price[e.t] if end and s["first"] is not None else None
        seats.append(dict(**s, change=r, relative=rel, recovered=recovered))
    values = [s["relative"] for s in seats if s["pullback"] and s["relative"] is not None]
    return dict(
        ticket,
        seats=seats,
        relative=fmean(values) if values else None,
        peer_return=mean,
        peer_n=len(known),
        sector_return=future(tape, e.etf, lo, hi, last),
        market_return=future(tape, BENCH, lo, hi, last),
    ), panel


def compare(rows: list[Row], months: list[str] | None = None) -> Row:
    valid = [r for r in rows if r["candidate"] and r["confirmed"] is not None and r["relative"] is not None]
    a, b = ([r for r in valid if r["confirmed"] is side] for side in (True, False))
    yes = fmean(r["relative"] for r in a) if a else None
    no = fmean(r["relative"] for r in b) if b else None
    days = {r["entry"] for r in a} & {r["entry"] for r in b}
    result: Row = dict(
        confirmed=len(a),
        unconfirmed=len(b),
        yes=yes,
        no=no,
        gap=yes - no if yes is not None and no is not None else None,
        sparse=any(len(g) < 10 or len({r["entry"][:7] for r in g}) < 4 for g in (a, b)),
        paired_days=sorted(days),
        candidates=sum(r["candidate"] for r in rows),
        unknown=sum(r["candidate"] and r["confirmed"] is None for r in rows),
    )
    if months:
        # Use the same block sampler as the parent, encoding the two sides only here.
        pairs = [
            dict(entry=r["entry"], relative=r["relative"], regime="continue" if r["confirmed"] else "fade")
            for r in valid
        ]
        result.update(interval(pairs, months))
    return result


def describe(rows: list[Row], months: list[str]) -> tuple[dict[str, Row], list[Row]]:
    tests = {}
    checks = []
    for scope in ("admitted", "all"):
        pool = [r for r in rows if scope == "all" or r["admission"] == "admitted"]
        tests[scope] = compare(pool, months)
        for by, values in (("regime", ("split", "fade")), ("kind", ("partial", "all", "incomplete"))):
            for value in values:
                part = [r for r in pool if r[by] == value]
                checks.append(dict(scope=scope, by=by, value=value, events=len(part), **compare(part)))
        for by in ("group", "year"):

            def key(r: Row, field: str = by) -> str:
                return r["entry"][:4] if field == "year" else r["group"]

            for value in sorted({key(r) for r in pool if r["candidate"]}):
                part = [r for r in pool if key(r) != value]
                checks.append(dict(scope=scope, by="exclude_" + by, value=value, events=len(part), **compare(part)))
    return tests, checks
