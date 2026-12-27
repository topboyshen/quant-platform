"""Replay a fresh decision separately from a funded, next-day replacement."""

from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import replace
from statistics import median, quantiles

from qp.research.leaders.account import DRAW
from qp.research.leaders.execution import Fees, Lot, value
from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.persistence import REVIEW
from qp.research.persistence.portfolio import Masks
from qp.research.personal.report import Row
from qp.research.restart.portfolio import FixedExpiry
from qp.research.return_sources.diagnostics import SEED
from qp.research.rotation.portfolio import Account, Ledger
from qp.research.trend.signals import digest

from . import BOOKS, CASES, RANDOM_PATHS
from .signals import replace_codes


class Funded(Account):
    """Sell once. Only a realized sale finances the corresponding next-session opening bid."""

    def __init__(self, tape: Tape, case: str, draw: bool, trace: bool):
        super().__init__(tape, "A", "double" if case == "double" else "standard", draw, trace)
        self.late = case == "lag_all"
        self.requests: dict[int, list[tuple[Event, str, str]]] = defaultdict(list)
        self.proceeds: dict[tuple[str, str], int] = {}
        self.funding: dict[tuple[str, str], int] = {}

    def trade(self, lot: Lot, sell: bool, limit: int, price: int, fee: Fees) -> None:
        if sell:
            self.proceeds[lot.event, lot.code] = value(lot.qty, price) - fee.total()
        super().trade(lot, sell, limit, price, fee)

    def exits(self) -> None:
        # Unlike final liquidation a blocked rotation is NOT retried the next morning.
        self.proceeds.clear()
        attempts = []
        for e, c, _ in self.requests.get(self.i, []):
            lot = self.lots.get(c)
            if lot and lot.event == e.key:
                attempts.append((lot, lot.due))
                lot.due = self.i
        super().exits()
        for lot, due in attempts:
            lot.due = due

    def entries(self, events: list[Event], random: Masks | None) -> None:
        if random is not None:
            raise ValueError("no funded random replacements")
        room = max(0, self.nav // 2 - sum(x.invested() for x in self.lots.values()))
        group_room: dict[str, int] = {}
        opening_cash = self.available
        free = max(0, self.available - (DRAW if self.draw else 0))
        reserved = 0
        for e, old, c in self.requests.get(self.i - 1, []):
            net = self.funding.get((e.key, old))
            if net is None:
                continue
            if e.group not in group_room:
                held = sum(x.invested() for x in self.lots.values() if x.group == e.group)
                group_room[e.group] = max(0, self.nav // 6 - held)
            budget = max(0, min(net, self.nav // 18, group_room[e.group], room, free, int(e.members[c]["amount"] / 10)))
            # Reserve the full limit even for a failed purchase, before any new groups.
            reserved += budget
            room -= budget
            free -= budget
            group_room[e.group] -= budget
            if c in self.lots:
                self.issue("buy", e.key, c, "unclosed")
                continue
            self.buy_seat(e, c, True, budget)
        self.funding = self.proceeds.copy()
        self.enter_groups(events, None, room, reserved - (opening_cash - self.available))


def offset(book: str, case: str) -> int:
    start = 1 if book in ("D", "K") else REVIEW + 1
    return start + int(case == "lag_all" or (book == "H" and case == "delay"))


def pool_for(events: list[Event], tickets: dict[str, Row], hi: int) -> Masks:
    return {
        e.key: tuple(s["code"] for s in tickets[e.key]["seats"] if s["valid"] and s["role"] != "old")
        for e in events
        if e.t + REVIEW + 1 <= hi and tickets[e.key]["ready"]
    }


def substitute(ticket: Row, chosen: tuple[str, ...]) -> list[str]:
    pairs = [dict(out=p["out"], into=c) for p, c in zip(ticket["pairs"], chosen, strict=True)]
    return replace_codes(ticket["orders"]["O"], pairs)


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
    null: Masks | None = None,
) -> tuple[Row, Ledger]:
    if lo < 1 or lo > hi or len({x.key for x in events}) != len(events) or book not in BOOKS or case not in CASES:
        raise ValueError("invalid admissions or book")
    if null is not None:
        allowed = pool_for(events, tickets, hi)
        if (
            book != "H"
            or case != "standard"
            or draw
            or set(null) != set(allowed)
            or any(
                len(v) != len(tickets[k]["pairs"]) or len(set(v)) != len(v) or not set(v) <= set(allowed[k])
                for k, v in null.items()
            )
        ):
            raise ValueError("invalid random comparison")
    acc = Funded(tape, case, draw, trace) if book == "D" else FixedExpiry(tape, "A", case, draw, trace)
    acc.adverse = book == "H" and case == "adverse"
    schedule: dict[int, list[Event]] = defaultdict(list)
    for e in events:
        x = tickets[e.key]
        if (
            not lo <= e.t + 1 <= hi
            or x["origin"] != e.seal
            or x["signal"] != tape.stamp(e.t)
            or tuple(x["orders"]["O"]) != e.picks["A"]
        ):
            raise ValueError("shifted original roster or clock")
        at = e.t + offset(book, case)
        if at > hi:
            continue
        if isinstance(acc, Funded):
            schedule[at].append(e)
            for pair in x["pairs"]:
                acc.requests[e.t + REVIEW + 1 + int(acc.late)].append((e, pair["out"], pair["into"]))
        else:
            codes = substitute(x, null[e.key]) if null is not None and e.key in null else x["orders"][book]
            if book == "I":
                acc.excluded[e.key] = tuple(c for c in e.picks["A"] if c not in codes)
                codes = e.picks["A"]
            schedule[at].append(replace(e, picks={"A": tuple(codes)}))
    for i in range(lo, hi + 1):
        acc.advance(i, schedule.get(i, []), i in ends or i == hi, i in ends, None)
    return acc.summary(), acc.journal


def random_control(
    tape: Tape, lo: int, hi: int, events: list[Event], tickets: dict[str, Row], target: float
) -> tuple[Row, list[Row]]:
    pools = pool_for(events, tickets, hi)
    rng = random.Random(SEED)
    rows = []
    for trial in range(1, RANDOM_PATHS + 1):
        mask = {k: tuple(rng.sample(v, len(tickets[k]["pairs"]))) for k, v in pools.items()}
        state, _ = run(tape, lo, hi, events, set(), tickets, "H", "standard", null=mask)
        rows.append(
            dict(
                trial=trial,
                mask_sha256=digest(mask),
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
        planned=sum(len(tickets[key]["pairs"]) for key in pools),
        pool=sum(map(len, pools.values())),
        target=target,
        median=median(values),
        at_least=sum(v >= target for v in values),
        equal=values.count(target),
        low=q[0],
        high=q[-1],
        median_exposure=median(r["mean_exposure"] for r in rows),
    ), rows
