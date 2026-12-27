"""Retain each three-seat budget and the original expiry, including in delayed-entry stress tests."""

from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import replace
from statistics import median, quantiles

from qp.research.leaders import HOLD
from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.persistence import REVIEW
from qp.research.persistence.portfolio import Masks
from qp.research.personal.report import Row
from qp.research.return_sources.diagnostics import SEED
from qp.research.rotation.portfolio import Account, Ledger
from qp.research.trend.signals import digest

from . import BOOKS, CASES, CHECK, RANDOM_PATHS


class FixedExpiry(Account):
    def __init__(self, tape: Tape, book: str, case: str, draw: bool, trace: bool):
        if book not in BOOKS or case not in CASES:
            raise ValueError("unknown test")
        super().__init__(tape, "A", "double" if case == "double" else "standard", draw, trace)
        self.adverse = case == "adverse" and book == "S"

    def entries(self, events: list[Event], random: Masks | None) -> None:
        if not events:
            return
        # The auction routine uses yesterday as the order date and sizes all three slots.
        super().entries([replace(e, t=self.i - 1) for e in events], random)
        for e in events:
            for c in e.picks["A"]:
                lot = self.lots.get(c)
                if lot and lot.event == e.key and lot.entered == self.i:
                    lot.due = e.t + 1 + HOLD
                    if lot.due <= self.i:
                        raise ValueError("expired order")


def offset(book: str, case: str) -> int:
    check = {"A": 0, "I": REVIEW}.get(book, CHECK)
    return check + 1 + int(case == "lag_all" or (case == "delay" and book == "S"))


def selected(ticket: Row, book: str) -> tuple[str, ...]:
    return tuple(s["code"] for s in ticket["seats"] if book in s["orders"])


def pool_for(events: list[Event], tickets: dict[str, Row], hi: int) -> tuple[list[tuple[str, str]], int]:
    valid = [e for e in events if e.t + CHECK + 1 <= hi]
    return (
        [(e.key, c) for e in valid for c in selected(tickets[e.key], "W")],
        sum(len(selected(tickets[e.key], "S")) for e in valid),
    )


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
    null: set[tuple[str, str]] | None = None,
) -> tuple[Row, Ledger]:
    if lo < 1 or hi < lo or len({e.key for e in events}) != len(events):
        raise ValueError("invalid clock or duplicate admission")
    acc = FixedExpiry(tape, book, case, draw, trace)
    if null is not None:
        pool, n = pool_for(events, tickets, hi)
        if book != "S" or case != "standard" or draw or len(null) != n or not null.issubset(pool):
            raise ValueError("invalid random comparison")
    schedule: dict[int, list[Event]] = defaultdict(list)
    for e in events:
        ticket = tickets[e.key]
        if (
            not lo <= e.t + 1 <= hi
            or ticket["origin"] != e.seal
            or ticket["signal"] != tape.stamp(e.t)
            or selected(ticket, "A") != e.picks["A"]
        ):
            raise ValueError("shifted roster or clock")
        at = e.t + offset(book, case)
        if at > hi:
            continue
        chosen = selected(ticket, book) if null is None else tuple(c for c in e.picks["A"] if (e.key, c) in null)
        acc.excluded[e.key] = tuple(c for c in e.picks["A"] if c not in chosen)
        schedule[at].append(e)
    for i in range(lo, hi + 1):
        acc.advance(i, schedule.get(i, []), i in ends or i == hi, i in ends, None)
    return acc.summary(), acc.journal


def random_control(
    tape: Tape, lo: int, hi: int, events: list[Event], tickets: dict[str, Row], target: float
) -> tuple[Row, list[Row]]:
    rng = random.Random(SEED)
    pool, planned = pool_for(events, tickets, hi)
    rows = []
    for trial in range(1, RANDOM_PATHS + 1):
        chosen = set(rng.sample(pool, planned))
        state, _ = run(tape, lo, hi, events, set(), tickets, "S", "standard", null=chosen)
        rows.append(
            dict(
                trial=trial,
                mask_sha256=digest(sorted(chosen)),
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
        planned=planned,
        pool=len(pool),
        target=target,
        median=median(values),
        at_least=sum(v >= target for v in values),
        equal=values.count(target),
        low=q[0],
        high=q[-1],
        median_exposure=median(r["mean_exposure"] for r in rows),
    ), rows
