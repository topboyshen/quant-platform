"""Reconcile changes in eligibility, replacement capital and simultaneous priority separately."""

from __future__ import annotations

from collections import Counter

from qp.research.leaders.signals import Event, Sample
from qp.research.leaders.tape import Tape
from qp.research.patience.outcomes import exclusions
from qp.research.persistence.attribution import cents
from qp.research.personal.report import Row
from qp.research.rotation.portfolio import Ledger

from . import BOOKS, LINKED
from .portfolio import Log, run


def attribution(events: list[Event], logs: dict[str, Ledger], stats: dict[str, Row]) -> list[Row]:
    totals: dict[str, Counter[str]] = {}
    decisions = {}
    for key in BOOKS:
        journal = logs[key]
        if not isinstance(journal, Log):
            raise ValueError("missing reservations")
        decisions[key] = journal.decisions
        values: Counter[str] = Counter()
        for row in journal.holdings:
            values[row["event"]] += cents(row["net"])
        totals[key] = values
    rows: list[Row] = []
    for e in events:
        if not e.picks:
            continue
        v = {k: totals[k][e.key] for k in BOOKS}
        rows.append(
            dict(
                event=e.key,
                group=e.group,
                **{k: p / 100 for k, p in v.items()},
                total=(v["C"] - v["R"]) / 100,
                skip=(v["P"] - v["R"]) / 100,
                refill=(v["F"] - v["P"]) / 100,
                order=(v["C"] - v["F"]) / 100,
                choices={k: decisions[k][e.key] for k in BOOKS},
            )
        )
    if any(sum(cents(r[k]) for r in rows) != cents(stats[k]["profit"]) for k in BOOKS):
        raise ValueError("lost an opportunity in attribution")
    return rows


def capacity(rows: list[Row], entries: dict[str, str]) -> Row:
    dates: dict[str, set[str]] = {
        k: set() for k in ("contests", "competing", "changed", "reordered", "priority_changed")
    }
    new = lost = shared = added = dropped = filled = 0
    for x in rows:
        d = entries[x["event"]]
        choices = x["choices"]
        for field, key in (("contests", "R"), ("competing", "C")):
            if choices[key]["contest"]:
                dates[field].add(d)
        for kind, a, b in (("changed", "C", "R"), ("reordered", "C", "F"), ("priority_changed", "D", "R")):
            if choices[a]["admitted"] != choices[b]["admitted"]:
                dates[kind].add(d)
        if choices["C"]["admitted"] and not choices["R"]["admitted"]:
            new += cents(x["C"])
            added += 1
            filled += int(choices["C"]["buys"] > 0)
        elif choices["R"]["admitted"] and not choices["C"]["admitted"]:
            lost -= cents(x["R"])
            dropped += 1
        elif choices["R"]["admitted"]:
            shared += cents(x["total"])

    def sparse(k: str) -> bool:
        return len(dates[k]) < 10 or len({d[:7] for d in dates[k]}) < 4

    contrasts = dict(
        total=("C", "R"),
        skip=("P", "R"),
        refill=("F", "P"),
        order=("C", "F"),
        priority=("D", "R"),
        filter=("C", "D"),
        inverse=("N", "R"),
        hold=("C", "K"),
        universal=("C", "V"),
    )
    result: Row = {k: sum(cents(x[a]) - cents(x[b]) for x in rows) / 100 for k, (a, b) in contrasts.items()}
    if new + lost + shared != cents(result["total"]):
        raise ValueError("unexplained net difference")
    return dict(
        **result,
        new_net=new / 100,
        displaced=lost / 100,
        common=shared / 100,
        added=added,
        lost=dropped,
        filled=filled,
        **{k: len(v) for k, v in dates.items()},
        sparse=sparse("contests"),
        change_sparse=sparse("changed"),
        order_sparse=sparse("reordered"),
    )


def influence(tape: Tape, band: Sample, tickets: dict[str, Row], offers: dict[str, Row], case: Row) -> list[Row]:
    rows = []
    original = case["stats"]
    for book in ("C", "R"):
        for event in case["attribution"]:
            key = event["event"]
            before = event["choices"][book]["admitted"]
            if not offers[key]["qualifies"] or (book == "R" and not before):
                continue
            universe = band.events if book == "C" else [e for e in band.events if e.key != key]
            state, log = run(
                tape,
                band.start,
                band.end,
                universe,
                set(),
                tickets,
                offers,
                book,
                "standard",
                trace=True,
                flip=key if book == "C" else None,
            )
            diff = cents(state["profit"]) - cents(original[book]["profit"])
            direct = sum(cents(v["net"]) for v in log.holdings if v["event"] == key) - cents(event[book])
            versus = cents(case["economics"]["spread"]) + (diff if book == "C" else -diff)
            rows.append(
                dict(
                    book=book,
                    event=key,
                    before=before,
                    after=key in log.admitted,
                    profit=state["profit"],
                    difference=diff / 100,
                    direct=direct / 100,
                    downstream=(diff - direct) / 100,
                    versus=versus / 100,
                )
            )
    return rows


def omissions(tape: Tape, band: Sample, tickets: dict[str, Row], offers: dict[str, Row]) -> list[Row]:
    rows = []
    for by, label, drop in exclusions(list(offers.values())):
        subset = [e for e in band.events if e.key not in drop]
        net = {
            k: run(tape, band.start, band.end, subset, set(), tickets, offers, k, "standard")[0]["profit"]
            for k in ("C", *LINKED)
        }
        rows.append(
            dict(
                by=by,
                value=label,
                **net,
                spread=round(net["C"] - net["R"], 2),
                hold=round(net["C"] - net["K"], 2),
                universal=round(net["C"] - net["V"], 2),
            )
        )
    return rows


def verdict(s: Row, control: Row) -> Row:
    comparison = s["capacity"]
    profit = s["stats"]["C"]["profit"]
    direction = s["economics"]["spread"]
    matched = s["equal"]["R"]["matched"]
    stop = min(profit, direction, matched) <= 0
    return dict(
        status="stop" if stop else "insufficient",
        stop=stop,
        promotion_allowed=False,
        profit=profit,
        direction=direction,
        matched=matched,
        **{k: comparison[k] for k in ("skip", "refill", "order")},
        sparse=any(comparison[k] for k in ("sparse", "change_sparse", "order_sparse")),
        above_random=profit > control["median"],
        above_simple=all(profit > s["stats"][key]["profit"] for key in ("K", "V")),
        drawdown_flag=s["stats"]["C"]["drawdown"] > min(s["stats"]["R"]["drawdown"], 0.15),
    )
