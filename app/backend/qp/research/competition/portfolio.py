"""Commit sector reservations before the auction. Update them only after actual exits."""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from statistics import median, quantiles

from qp.research.leaders import HOLD
from qp.research.leaders.signals import Event, allocate
from qp.research.leaders.tape import Tape
from qp.research.patience.portfolio import Log as ReservationLog
from qp.research.patience.portfolio import release
from qp.research.personal.report import Row
from qp.research.rebound import FIRST, SECOND
from qp.research.restart.portfolio import FixedExpiry
from qp.research.return_sources.diagnostics import SEED
from qp.research.trend.signals import digest

from . import BOOKS, CASES, RANDOM_PATHS
from .signals import Candidate, candidate, decide

Labels = dict[str, tuple[bool, float]]


@dataclass
class Log(ReservationLog):
    decisions: dict[str, Row] = field(default_factory=dict)
    calendar: dict[int, set[str]] = field(default_factory=dict)


def entry_lag(book: str, case: str) -> int:
    return int(case == "lag_all" or (case == "delay" and book == "C"))


def grouped(events: list[Event], offers: dict[str, Row]) -> dict[str, list[str]]:
    years: dict[str, list[str]] = defaultdict(list)
    for e in events:
        if e.picks and offers[e.key]["qualifies"]:
            years[offers[e.key]["entry"][:4]].append(e.key)
    return dict(sorted(years.items()))


def mark(item: Candidate, labels: Labels | None, flip: str | None) -> Candidate:
    if labels is not None and item.qualified:
        active, strength = labels[item.key]
        return replace(item, active=active, strength=strength)
    if item.key == flip:
        return replace(item, active=not item.active)
    return item


def check_labels(years: dict[str, list[str]], offers: dict[str, Row], labels: Labels) -> None:
    if set(labels) != {k for keys in years.values() for k in keys}:
        raise ValueError("wrong permutation pool")
    for keys in years.values():
        if Counter(labels[k] for k in keys) != Counter((offers[k]["active"], offers[k]["strength"]) for k in keys):
            raise ValueError("labels must stay in their entry year")


def run(
    tape: Tape,
    lo: int,
    hi: int,
    events: list[Event],
    ends: set[int],
    tickets: dict[str, Row],
    offers: dict[str, Row],
    book: str,
    case: str,
    *,
    draw: bool = False,
    trace: bool = False,
    shadow: dict[int, set[str]] | None = None,
    labels: Labels | None = None,
    flip: str | None = None,
) -> tuple[Row, Log]:
    if (
        lo < 1
        or lo > hi
        or book not in BOOKS
        or case not in CASES
        or (book == "P") != (shadow is not None)
        or len(allocate(events, lo, hi)) != len(events)
    ):
        raise ValueError("bad window or reservation plan")
    if labels is not None or flip is not None:
        if book != "C" or case != "standard" or draw or (labels is not None and flip is not None):
            raise ValueError("outside the control experiment")
        years = grouped(events, offers)
        if labels is not None:
            check_labels(years, offers, labels)
        elif not any(flip in keys for keys in years.values()):
            raise ValueError("unknown decision")
    lag = entry_lag(book, case)
    delay = int(case == "lag_all")
    log = Log()
    acc = FixedExpiry(tape, "A", case, draw, trace)
    acc.journal = log
    acc.adverse = book == "C" and case == "adverse"
    reserved: dict[str, Event] = {}
    batches: dict[int, list[Event]] = defaultdict(list)
    orders: dict[int, list[Event]] = defaultdict(list)
    reviews: dict[int, list[Event]] = defaultdict(list)
    for e in events:
        if e.picks:
            batches[e.t + 1].append(e)
    for i in range(lo, hi + 1):
        if i in batches:
            reserved = {k: v for k, v in reserved.items() if v.t + 1 + HOLD > i}
            batch = {e.key: e for e in batches[i]}
            if any(offers[k]["entry"] != tape.stamp(i) or offers[k]["signal"] != tape.stamp(i - 1) for k in batch):
                raise ValueError("decision made on wrong day")
            items = [mark(candidate(e, offers[k]), labels, flip) for k, e in batch.items()]
            # P receives only today's pre-open reservation keys. No fills or returns cross ledgers.
            today = shadow[i] if shadow is not None else None
            choices = decide(items, {k: e.key for k, e in reserved.items()}, book, today)
            if trace:
                log.decisions.update(choices)
            log.calendar[i] = {k for k, v in choices.items() if v["admitted"]}
            for key, v in choices.items():
                if not v["admitted"]:
                    continue
                event = batch[key]
                reserved[event.group] = event
                log.admitted.add(key)
                orders[i + lag].append(event)
                reviews[event.t + FIRST].append(event)
        held = {p.event for p in acc.lots.values()}
        acc.advance(i, orders.get(i, []), i in ends or i == hi, i in ends, None)
        for event in reviews.get(i, []):
            x = tickets[event.key]
            if (
                x["event"] != event.key
                or x["origin"] != event.seal
                or x["asof"] != tape.stamp(i)
                or tuple(x["codes"]) != event.picks["A"]
                or x["eligible"] != (x["state"] in ("coil", "weak"))
            ):
                raise ValueError("unbound exit review")
            if book == "V" or (book != "K" and x["eligible"]):
                acc.due[event.t + SECOND + 1 + delay].append((event.key, event.picks["A"]))
        if held and i < hi and book != "K":
            sold = held.difference(p.event for p in acc.lots.values())
            if sold:
                release(log, reserved, sold, i, hi, tape.stamp(i + 1))
    for event in orders.get(hi + 1, []):
        for c in event.picks["A"]:
            acc.issue("clock", event.key, c, "late_beyond_window")
    if book == "K" and log.admitted != {k for k, v in allocate(events, lo, hi).items() if v == "admitted"}:
        raise ValueError("original allocation changed")
    if trace:
        buys = Counter(x["event"] for x in log.trades if x["side"] == "buy")
        for key, choice in log.decisions.items():
            choice.update(buys=buys[key], released=log.released.get(key), slot_days=log.saved.get(key, 0))
    return acc.summary(), log


def random_control(
    tape: Tape, lo: int, hi: int, events: list[Event], tickets: dict[str, Row], offers: dict[str, Row], target: float
) -> tuple[Row, list[Row]]:
    years = grouped(events, offers)
    rng = random.Random(SEED)
    rows = []
    for trial in range(1, RANDOM_PATHS + 1):
        labels: Labels = {}
        for keys in years.values():
            values = [(offers[k]["active"], offers[k]["strength"]) for k in keys]
            rng.shuffle(values)
            labels.update(zip(keys, values, strict=True))
        stats, log = run(tape, lo, hi, events, set(), tickets, offers, "C", "standard", labels=labels)
        rows.append(
            dict(
                trial=trial,
                mask_sha256=digest([[k, *v] for k, v in labels.items()]),
                admitted=len(log.admitted),
                freed=len(log.released),
                **{
                    k: stats[k]
                    for k in ("profit", "drawdown", "mean_exposure", "costs", "buys", "blocked", "retries", "open_lots")
                },
            )
        )
    profits = [x["profit"] for x in rows]
    q = quantiles(profits, n=40, method="inclusive")
    return dict(
        seed=SEED,
        paths=len(rows),
        unique=len({x["mask_sha256"] for x in rows}),
        pool=sum(map(len, years.values())),
        planned=sum(offers[k]["active"] for keys in years.values() for k in keys),
        target=target,
        low=q[0],
        median=median(profits),
        high=q[-1],
        equal=profits.count(target),
        at_least=sum(x >= target for x in profits),
        median_exposure=median(x["mean_exposure"] for x in rows),
    ), rows
