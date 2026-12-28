"""Release a reserved slot only after the entire funded group has actually sold."""

from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass, field
from statistics import median, quantiles

from qp.research.leaders import HOLD, SLOTS
from qp.research.leaders.signals import Event, allocate
from qp.research.leaders.tape import Tape
from qp.research.personal.report import Row
from qp.research.restart.portfolio import FixedExpiry
from qp.research.return_sources.diagnostics import SEED
from qp.research.rotation.portfolio import Ledger
from qp.research.trend.signals import digest

from . import BOOKS, CASES, RANDOM_PATHS
from .signals import clocks


@dataclass
class Log(Ledger):
    admitted: set[str] = field(default_factory=set)
    released: dict[str, str] = field(default_factory=dict)


def horizon(ticket: Row, book: str) -> int:
    first, confirmed = clocks(ticket["reviews"])
    if (first, confirmed) != (ticket["first"], ticket["confirmed"]):
        raise ValueError("changed exit clock")
    return {"F": 5, "T": 10, "X": 10, "Q": 15, "K": HOLD, "S": first or HOLD}.get(book, confirmed or HOLD)


def eligible(events: list[Event], hi: int, tickets: dict[str, Row]) -> dict[str, int]:
    return {e.key: horizon(tickets[e.key], "R") for e in events if e.picks and e.t + 1 + HOLD <= hi}


def run(
    tape: Tape,
    lo: int,
    hi: int,
    events: list[Event],
    ends: set[int],
    tickets: dict[str, Row],
    book: str,
    case: str,
    *,
    draw: bool = False,
    trace: bool = False,
    null: dict[str, int] | None = None,
) -> tuple[Row, Log]:
    if lo < 1 or lo > hi or book not in BOOKS or case not in CASES:
        raise ValueError("invalid clock or comparison")
    plan = allocate(events, lo, hi)
    if len(plan) != len(events):
        raise ValueError("entry outside evaluation")
    if null is not None:
        expected = eligible(events, hi, tickets)
        if (
            book != "R"
            or case != "standard"
            or draw
            or null.keys() != expected.keys()
            or sorted(null.values()) != sorted(expected.values())
        ):
            raise ValueError("invalid permutation")
    acc = FixedExpiry(tape, "A", case, draw, trace)
    log = Log()
    acc.journal = log
    acc.adverse = book == "R" and case == "adverse"
    lag = int(case == "lag_all")
    delay = lag + int(book == "R" and case == "delay")
    reuse = book in ("R", "X")
    reserved: dict[str, Event] = {}
    schedule: dict[int, list[Event]] = defaultdict(list)
    reviews: dict[int, list[tuple[Event, Row]]] = defaultdict(list)
    signals: dict[int, list[Event]] = defaultdict(list)
    for e in events:
        if e.common >= 5 and e.picks:
            signals[e.t + 1].append(e)
    signaled: set[str] = set()
    for i in range(lo, hi + 1):
        # Admissions for this open must precede today's auction, including when orders lag.
        for e in signals.get(i, []):
            reserved = {g: s for g, s in reserved.items() if s.t + 1 + HOLD > i}
            if e.group in reserved or len(reserved) >= SLOTS:
                continue
            x = tickets[e.key]
            if (
                x["origin"] != e.seal
                or x["signal"] != tape.stamp(e.t)
                or tuple(x["codes"]) != e.picks["A"]
                or any(v["asof"] != tape.stamp(e.t + v["offset"]) for v in x["reviews"])
            ):
                raise ValueError("changed roster or review date")
            log.admitted.add(e.key)
            reserved[e.group] = e
            schedule[i + lag].append(e)
            if book in ("S", "D", "R") and (null is None or e.key not in null):
                for review in x["reviews"]:
                    reviews[e.t + review["offset"]].append((e, review))
            else:
                days = null[e.key] if null is not None and e.key in null else horizon(x, book)
                if days < HOLD:
                    acc.due[i + days + delay].append((e.key, e.picks["A"]))
        before = {p.event for p in acc.lots.values()} if reuse else set()
        acc.advance(i, schedule.get(i, []), i in ends or i == hi, i in ends, None)
        # Only after this close can a dynamic order be created for a later auction.
        for e, review in reviews.get(i, []):
            active = review["regime"] == "fade" if book == "S" else review["trigger"]
            if active and e.key not in signaled:
                acc.due[i + 1 + delay].append((e.key, e.picks["A"]))
                signaled.add(e.key)
        if before and i < hi:
            flat = before.difference(p.event for p in acc.lots.values())
            for group, s in list(reserved.items()):
                if s.key in flat and i + 1 < s.t + 1 + HOLD:
                    log.released[s.key] = tape.stamp(i + 1)
                    del reserved[group]
    if not reuse and log.admitted != {k for k, v in plan.items() if v == "admitted"}:
        raise ValueError("original schedule changed")
    return acc.summary(), log


def random_control(
    tape: Tape, lo: int, hi: int, events: list[Event], tickets: dict[str, Row], target: float
) -> tuple[Row, list[Row]]:
    original = eligible(events, hi, tickets)
    rng = random.Random(SEED)
    rows = []
    for trial in range(1, RANDOM_PATHS + 1):
        schedule = list(original.values())
        rng.shuffle(schedule)
        mask = dict(zip(original, schedule, strict=True))
        state, log = run(tape, lo, hi, events, set(), tickets, "R", "standard", null=mask)
        rows.append(
            dict(
                trial=trial,
                mask_sha256=digest(mask),
                admitted=len(log.admitted),
                freed=len(log.released),
                **{
                    k: state[k]
                    for k in ("profit", "drawdown", "costs", "mean_exposure", "buys", "blocked", "retries", "open_lots")
                },
            )
        )
    values = [r["profit"] for r in rows]
    q = quantiles(values, n=40, method="inclusive")
    return dict(
        seed=SEED,
        paths=len(values),
        unique=len({r["mask_sha256"] for r in rows}),
        pool=len(original),
        planned=sum(v < HOLD for v in original.values()),
        target=target,
        median=median(values),
        at_least=sum(v >= target for v in values),
        equal=values.count(target),
        low=q[0],
        high=q[-1],
        median_exposure=median(r["mean_exposure"] for r in rows),
    ), rows
