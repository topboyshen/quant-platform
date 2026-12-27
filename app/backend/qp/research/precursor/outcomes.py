"""Use the tenth close only as a label and for the delayed S account."""

from __future__ import annotations

from statistics import fmean

from qp.research.leaders import HOLD
from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.persistence import REVIEW
from qp.research.personal.report import Row
from qp.research.restart import CHECK
from qp.research.rotation.diagnostics import interval
from qp.research.rotation.outcomes import future
from qp.research.trend.signals import BENCH

from . import BOOKS


def mean(values: list[float | None], minimum: int = 1) -> float | None:
    valid = [v for v in values if v is not None]
    return fmean(valid) if len(valid) >= minimum else None


def label(trigger: bool, confirmed: bool | None) -> str:
    if confirmed is None:
        return "unknown"
    return ("tp" if confirmed else "fp") if trigger else ("fn" if confirmed else "tn")


def score(tape: Tape, e: Event, last: int, ticket: Row, late: Row) -> tuple[Row, list[Row]]:
    lo = e.t + REVIEW + 1
    mid = e.t + CHECK + 1
    end = e.t + HOLD + 1

    def returns(c: str, hi: int) -> float | None:
        if hi > last:
            return None
        a, b = tape.quote(lo, c), tape.quote(hi, c)
        return b.adjusted_open / a.adjusted_open - 1 if a and b else None

    if (
        late["origin"] != ticket["origin"]
        or late["regime"] != ticket["regime"]
        or late["candidate"] != ticket["candidate"]
        or late["check"] != (tape.stamp(mid - 1) if mid - 1 <= last else None)
    ):
        raise ValueError("shifted tenth-day control")
    peers: list[Row] = [
        dict(event=e.key, code=c, change=returns(c, mid), whole=returns(c, end))
        for c in e.eligible()
        if c not in e.picks["A"]
    ]
    peer = mean([x["change"] for x in peers], ticket["needed"])
    whole_peer = mean([x["whole"] for x in peers], ticket["needed"])
    seats = []
    for s, old in zip(ticket["seats"], late["seats"], strict=True):
        c = s["code"]
        if old["code"] != c or ("I" in s["orders"]) != ("I" in old["orders"]):
            raise ValueError("moved original seat")
        orders = [b for b in BOOKS if b in s["orders"] or (b == "S" and b in old["orders"])]
        r, full = returns(c, mid), returns(c, end)
        seats.append(
            dict(
                s,
                orders=orders,
                change=r,
                whole=full,
                relative=None if peer is None or r is None else r - peer,
                whole_relative=None if whole_peer is None or full is None else full - whole_peer,
            )
        )
    confirmed = late["confirmed"]
    return dict(
        ticket,
        seats=seats,
        check=late["check"],
        start=tape.stamp(lo) if lo <= last else None,
        late=late["start"],
        end=late["end"],
        second=late["second"],
        confirmed=confirmed,
        confirmation_seal=late["seal"],
        bucket=label(ticket["trigger"], confirmed) if ticket["candidate"] else "outside",
        peer_return=peer,
        sector_return=future(tape, e.etf, lo, mid, last),
        market_return=future(tape, BENCH, lo, mid, last),
        relative=mean([s["relative"] for s in seats if s["pullback"]]),
        whole_peer=whole_peer,
        whole_sector=future(tape, e.etf, lo, end, last),
        whole_market=future(tape, BENCH, lo, end, last),
        whole_relative=mean([s["whole_relative"] for s in seats if s["pullback"]]),
    ), peers


def compare(rows: list[Row], months: list[str] | None = None) -> Row:
    pool = [r for r in rows if r["candidate"]]
    valid = [r for r in pool if r["confirmed"] is not None]
    a, b = ([r for r in valid if r["trigger"] is side] for side in (True, False))
    tp = sum(r["confirmed"] for r in a)
    fn = sum(r["confirmed"] for r in b)
    yes = tp / len(a) if a else None
    no = fn / len(b) if b else None
    result: Row = dict(
        candidates=len(pool),
        unknown=len(pool) - len(valid),
        positive=len(a),
        negative=len(b),
        tp=tp,
        fp=len(a) - tp,
        fn=fn,
        tn=len(b) - fn,
        precision=yes,
        recall=tp / (tp + fn) if tp + fn else None,
        base_rate=(tp + fn) / len(valid) if valid else None,
        yes=yes,
        no=no,
        gap=yes - no if yes is not None and no is not None else None,
        paired_days=sorted({r["entry"] for r in a} & {r["entry"] for r in b}),
        sparse=any(len(g) < 10 or len({r["entry"][:7] for r in g}) < 4 for g in (a, b)),
    )
    if months:
        # Reuse the paired month resampler with binary success instead of price as the response.
        pairs = [
            dict(entry=r["entry"], relative=int(r["confirmed"]), regime="continue" if r["trigger"] else "fade")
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


def contributions(rows: list[Row], attribution: list[Row]) -> tuple[list[Row], list[Row]]:
    by_id = {x["event"]: x for x in attribution}
    comparisons = []
    for r in rows:
        if not r["candidate"]:
            continue
        item: Row = dict(event=r["event"], entry=r["entry"], admission=r["admission"], bucket=r["bucket"])
        for key, pick in (("included", True), ("excluded", False)):
            selected = [s for s in r["seats"] if "I" in s["orders"] and ("P" in s["orders"]) == pick]
            item[key] = len(selected)
            for k in ("change", "relative", "whole", "whole_relative"):
                item[key + "_" + k] = mean([s[k] for s in selected])
        item.update(by_id.get(r["event"], {}))
        comparisons.append(item)
    summary = []
    for bucket in ("tp", "fp", "fn", "tn", "unknown"):
        subset = [r for r in comparisons if r["bucket"] == bucket and r["admission"] == "admitted"]
        group: Row = dict(bucket=bucket, events=len(subset))
        for field in (*BOOKS, "selection", "timing", "total"):
            group[field] = round(sum(v[field] for v in subset), 2)
        summary.append(group)
    if any(round(sum(r[k] for r in summary) - sum(x[k] for x in attribution), 2) for k in BOOKS):
        raise ValueError("unassigned profit")
    return summary, comparisons
