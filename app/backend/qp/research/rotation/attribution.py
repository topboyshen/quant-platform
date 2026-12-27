"""Reconcile actual book differences by original seat, including unfilled and retained seats."""

from __future__ import annotations

from collections import defaultdict

from qp.research.leaders import HOLD
from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.persistence import REVIEW
from qp.research.persistence.attribution import cents
from qp.research.personal.report import Row

from . import BOOKS
from .portfolio import Ledger, delay
from .signals import Ticket


def seats(
    tape: Tape, events: list[Event], end: int, tickets: dict[str, Ticket], logs: dict[str, Ledger], case: str
) -> list[Row]:
    lots = {(b, h["event"], h["code"]): h for b, log in logs.items() for h in log.holdings}
    failures = {
        (b, x["event"], x["code"]): x["reason"]
        for b, log in logs.items()
        for x in log.issues
        if x["kind"] in ("buy", "clock")
    }
    rows = []
    for e in events:
        ticket = tickets[e.key]
        matures = e.t + HOLD + 1
        deadline = tape.stamp(matures) if matures <= end else None
        for slot, c in enumerate(e.picks["A"]):
            f = ticket.rows[slot] if ticket.rows else {}
            for b in ("R", "G", "B", "H", "D", "E"):
                decision = b in f.get("orders", ())
                at = e.t + REVIEW + 1 + delay(b, case)
                due = tape.stamp(at) if decision and at <= end else None
                entry = tape.stamp(e.t + 1)
                r: Row = dict(
                    book=b,
                    event=e.key,
                    group=e.group,
                    slot=slot + 1,
                    code=c,
                    name=e.members[c]["name"],
                    year=entry[:4],
                    regime=f.get("regime", "censored"),
                    pullback=f.get("pullback"),
                    warn=f.get("warn"),
                    lag=f.get("lag"),
                    decision=decision,
                    due=due,
                    maturity=deadline,
                )
                for k, p in ((b, "active"), ("A", "reference")):
                    key = k, e.key, c
                    lot = lots.get(key)
                    r[p] = lot["net"] if lot else 0.0
                    r[p + "_cost"] = lot["cost"] if lot else 0.0
                    r[p + "_exit"] = lot["through"] if lot and lot["closed"] else None
                    r[p + "_reason"] = "filled" if lot else failures[key]
                sold = r["active_exit"]
                early = bool(sold and (deadline is None or sold < deadline))
                if early and (not due or sold < due):
                    raise ValueError("unauthorized exit")
                delta = cents(r["active"]) - cents(r["reference"])
                r.update(
                    early=early,
                    same_size=r["active_cost"] == r["reference_cost"],
                    edge=delta / 100,
                    avoided=max(0, delta) / 100 if early else 0.0,
                    forgone=max(0, -delta) / 100 if early else 0.0,
                    other=0.0 if early else delta / 100,
                )
                rows.append(r)
    return rows


def summarize(rows: list[Row]) -> Row:
    sums = {k: sum(cents(r[k]) for r in rows) for k in ("active", "reference", "edge", "avoided", "forgone", "other")}
    if (
        sums["edge"] != sums["active"] - sums["reference"]
        or sums["edge"] != sums["avoided"] - sums["forgone"] + sums["other"]
    ):
        raise ValueError("unbalanced exit attribution")
    return dict(
        **{k: v / 100 for k, v in sums.items()},
        seats=len(rows),
        planned=sum(r["decision"] for r in rows),
        due=sum(bool(r["due"]) for r in rows),
        sold=sum(r["early"] for r in rows),
        resized=sum(r["early"] and not r["same_size"] for r in rows),
        saved=sum(r["avoided"] > 0 for r in rows),
        missed=sum(r["forgone"] > 0 for r in rows),
        no_entry=sum(r["decision"] and r["active_reason"] != "filled" for r in rows),
    )


def reconcile(rows: list[Row], stats: dict[str, Row]) -> tuple[dict[str, Row], list[Row], dict[str, Row]]:
    split = {}
    report: list[Row] = []
    impact: dict[str, Row] = {}
    for book in ("R", "G", "B", "H", "D", "E"):
        group = [x for x in rows if x["book"] == book]
        s = summarize(group)
        if s["active"] != stats[book]["profit"] or s["reference"] != stats["A"]["profit"]:
            raise ValueError("book does not reconcile")
        split[book] = s
        for dim in ("event", "group", "code", "year", "regime", "pullback", "warn"):
            items: dict[str, list[Row]] = defaultdict(list)
            for r in group:
                items[str(r[dim])].append(r)
            sums = {k: summarize(x) for k, x in items.items()}
            report.extend(dict(book=book, dimension=dim, key=k, **v) for k, v in sums.items())
            if book == "R" and dim in ("event", "group", "code"):
                values = {k: cents(v["edge"]) for k, v in sums.items()}
                keys = sorted(values, key=lambda k: (-values[k], k))[: 2 if dim == "event" else 1]
                positive = sum(max(0, v) for v in values.values())
                removed = sum(values[k] for k in keys)
                impact[dim] = dict(
                    keys=keys,
                    positive=positive / 100,
                    removed=removed / 100,
                    remaining=(cents(s["edge"]) - removed) / 100,
                    net_share=removed / cents(s["edge"]) if s["edge"] > 0 else None,
                    positive_share=sum(max(0, values[k]) for k in keys) / positive if positive else None,
                )
    return split, report, impact


def verdict(cases: dict[str, Row], diagnostic: Row, controls: dict[str, Row]) -> Row:
    z = cases["standard"]
    stats = z["stats"]
    delta = z["economics"]["spread"]
    matched = z["equal"]["R"]["matched"]
    stop = delta <= 0 or stats["R"]["profit"] < 0 or matched <= 0
    gap = diagnostic["gap"]
    support = not diagnostic["sparse"] and diagnostic["low"] is not None and diagnostic["low"] > 0
    return dict(
        status="stop" if stop else "insufficient",
        stop=stop,
        direction="unknown" if gap is None else "positive" if gap > 0 else "unsupported",
        identification="supported" if gap is not None and gap > 0 and support else "insufficient",
        positive_lower=z["costs"][0]["low"] > 0,
        matched_positive_lower=z["equal"]["R"]["intervals"][0]["low"] > 0,
        pause=[
            k
            for k, s in cases.items()
            if s["stats"]["R"]["drawdown"] > 0.15 or s["stats"]["R"]["drawdown"] > s["stats"]["A"]["drawdown"]
        ],
        not_ahead=[k for k in BOOKS if k != "R" and stats["R"]["profit"] <= stats[k]["profit"]],
        above_random={k: stats["R"]["profit"] > v["median"] for k, v in controls.items()},
        fragile=[k for k in ("event", "group", "code") if delta > 0 and z["impact"][k]["remaining"] <= 0],
        forward_samples=0,
        promotion_allowed=False,
    )
