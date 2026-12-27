"""Reuse the original slot, auction, fee and settlement ledger. Decisions change only named seats."""

from __future__ import annotations

import random
from collections import defaultdict
from statistics import median, quantiles

from qp.research.leaders import SEATS
from qp.research.leaders.account import Account, Journal
from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.personal.report import Row
from qp.research.return_sources.diagnostics import SEED
from qp.research.trend.signals import digest

from . import BOOKS, CASES, RANDOM_PATHS, REVIEW
from .signals import Instructions

Masks = dict[str, tuple[str, ...]]


class Portfolio(Account):
    def __init__(self, tape: Tape, book: str, case: str, *, draw: bool = False, trace: bool = False):
        if book not in BOOKS or case not in CASES:
            raise ValueError("unknown persistence ledger")
        base = book if book in ("M", "F") else "A"
        pricing = case if case == "double" or (book == "P" and case != "lag_all") else "standard"
        super().__init__(tape, base, pricing, draw=draw, trace=trace)
        self.late = self.late or case == "lag_all"
        self.excluded: Masks = {}
        self.due: dict[int, list[tuple[str, tuple[str, ...]]]] = defaultdict(list)

    def include_seat(self, event: Event, code: str) -> bool:
        return code not in self.excluded.get(event.key, ())

    def exits(self) -> None:
        for key, codes in self.due.get(self.i, []):
            for code in codes:
                lot = self.lots.get(code)
                if lot is None or lot.event != key:
                    continue
                if self.i <= lot.entered:
                    raise ValueError("premature review")
                lot.due = self.i
        super().exits()


def aligned(tape: Tape, event: Event, records: tuple[Row, ...], offset: int) -> bool:
    return len(records) == SEATS and all(
        x["event"] == event.key
        and x["origin"] == event.seal
        and x["offset"] == offset
        and x["asof"] == tape.stamp(event.t + offset)
        and x["slot"] == i + 1
        and x["code"] == event.picks["A"][i]
        and x["peer"] == event.picks["M"][i]
        for i, x in enumerate(records)
    )


def run(
    tape: Tape,
    lo: int,
    hi: int,
    events: list[Event],
    ends: set[int],
    tickets: dict[str, Instructions],
    book: str,
    case: str,
    *,
    draw: bool = False,
    trace: bool = False,
    mask: Masks | None = None,
) -> tuple[Row, Journal]:
    if (
        lo < 1
        or hi < lo
        or len({e.key for e in events}) != len(events)
        or (mask is not None and (book not in ("P", "D") or set(mask) != {e.key for e in events}))
    ):
        raise ValueError("invalid date range or control")
    acc = Portfolio(tape, book, case, draw=draw, trace=trace)
    schedule: dict[int, list[Event]] = defaultdict(list)
    substitutes: Masks | None = {} if book == "X" else None
    censored: list[Event] = []
    for e in events:
        at = e.t + 1
        if not lo <= at <= hi:
            raise ValueError("foreign entry")
        scheduled = at + int(acc.late)
        orders = tickets[e.key]
        if not aligned(tape, e, orders.first, 0):
            raise ValueError("orders from another roster or date")
        if scheduled > hi:
            censored.append(e)
            continue
        schedule[scheduled].append(e)
        if book in ("D", "E") and at + REVIEW > hi:
            continue
        planned = orders.skipped(book)
        if mask is not None:
            chosen = mask[e.key]
            if len(set(chosen)) != len(planned) or len(chosen) != len(planned) or not set(chosen) <= set(e.picks["A"]):
                raise ValueError("mismatched random control")
            planned = chosen
        if book in ("D", "E"):
            if book == "D" and not aligned(tape, e, orders.review, REVIEW):
                raise ValueError("invalid review clock")
            acc.due[at + REVIEW].append((e.key, planned if book == "D" else e.picks["A"]))
        else:
            acc.excluded[e.key] = planned
        if substitutes is not None:
            substitutes[e.key] = orders.substitutes()
    for i in range(lo, hi + 1):
        acc.advance(i, schedule.get(i, []), i in ends or i == hi, i in ends, substitutes)
    for e in censored:
        codes = tickets[e.key].substitutes() if book == "X" else e.picks[book if book in ("M", "F") else "A"]
        for c in codes:
            if c in tickets[e.key].skipped(book) and book in ("P", "S", "X"):
                acc.issue("filter", e.key, c, "held_cash")
            else:
                acc.issue("clock", e.key, c, "late_beyond_window")
    return acc.summary(), acc.journal


def random_control(
    tape: Tape, lo: int, hi: int, events: list[Event], tickets: dict[str, Instructions], book: str, target: float
) -> tuple[Row, list[Row]]:
    if book not in ("P", "D"):
        raise ValueError("unknown null comparison")
    seed = SEED + int(book == "D")
    rng = random.Random(seed)
    rows = []
    counts = {e.key: len(tickets[e.key].skipped(book)) for e in events}
    for trial in range(1, RANDOM_PATHS + 1):
        mask = {e.key: tuple(rng.sample(e.picks["A"], counts[e.key])) for e in events}
        stats, _ = run(tape, lo, hi, events, set(), tickets, book, "standard", mask=mask)
        rows.append(
            dict(
                book=book,
                trial=trial,
                mask_sha256=digest(mask),
                **{
                    k: stats[k]
                    for k in ("profit", "drawdown", "costs", "mean_exposure", "buys", "blocked", "retries", "open_lots")
                },
            )
        )
    x = [r["profit"] for r in rows]
    bounds = quantiles(x, n=40, method="inclusive")
    return dict(
        book=book,
        seed=seed,
        paths=len(rows),
        planned=sum(counts.values()),
        target=target,
        median=median(x),
        at_least=sum(v >= target for v in x),
        equal=x.count(target),
        low=bounds[0],
        high=bounds[-1],
        median_exposure=median(r["mean_exposure"] for r in rows),
    ), rows
