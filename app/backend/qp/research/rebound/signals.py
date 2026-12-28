"""Seal the two prefixes independently. No end-of-hold label is accepted here."""

from __future__ import annotations

from math import isfinite
from statistics import fmean

from qp.research.industry import GROUPS
from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.persistence.signals import last_six
from qp.research.personal.report import Row
from qp.research.rotation.signals import fund, industry
from qp.research.trend.signals import digest

from . import FIRST, PROTOCOL, SECOND


def openings(tape: Tape, e: Event, last: int, limit: int) -> list[Row]:
    def read(i: int, c: str) -> float | None:
        if i > last:
            return None
        q = tape.quote(i, c)
        return q.adjusted_open if q else None

    return [dict(event=e.key, code=c, opens=[read(e.t + i, c) for i in range(1, limit + 1)]) for c in e.picks["A"]]


def path(seats: list[Row], length: int) -> list[float | None]:
    if len(seats) != 3 or len({s["code"] for s in seats}) != 3 or any(len(s["opens"]) != length for s in seats):
        raise ValueError("wrong roster or clock")
    prices = [s["opens"] for s in seats]
    if any(v is not None and (not isfinite(v) or v <= 0) for p in prices for v in p):
        raise ValueError("invalid opening")
    return [
        None if any(p[0] is None or p[i] is None for p in prices) else fmean((p[i] - p[0]) / p[0] for p in prices)
        for i in range(length)
    ]


def screen(curve: list[float | None], review: Row) -> Row:
    if len(curve) != FIRST or curve[0] not in (None, 0.0):
        raise ValueError("need exactly eleven openings")
    start, end = curve[:6], curve[5:]

    def span(segment: list[float | None]) -> Row | None:
        group = [x for x in segment if x is not None]
        if len(group) != 6:
            return None
        return dict(low=min(group), high=max(group), width=max(group) - min(group))

    left, right = span(start), span(end)
    ten = curve[-1]
    losing = None if ten is None else ten < 0
    tight = right["width"] < left["width"] if right and left else None
    floor = right["low"] >= left["low"] if right and left else None
    breadth = None if review["regime"] == "unknown" else review["regime"] == "continue"
    votes = sum(bool(x) for x in (tight, floor, breadth)) if None not in (tight, floor, breadth) else None
    if losing is False:
        state = "clear"
    elif votes is None or losing is None:
        state = "unknown"
    else:
        state = "coil" if votes >= 2 else "weak"
    return dict(
        ten=ten,
        losing=losing,
        left=left,
        right=right,
        tight=tight,
        floor=floor,
        breadth=breadth,
        votes=votes,
        state=state,
        eligible=state in ("coil", "weak"),
    )


def freeze(tape: Tape, e: Event, admission: str, last: int) -> tuple[Row, list[Row]]:
    codes = list(e.picks["A"])
    at = e.t + FIRST
    end = at - 1
    peers = {}
    for c in e.eligible():
        if c not in codes:
            part = last_six(tape.stocks.prices[c], end) if end <= last else None
            peers[c] = part[0] if part else []
    prices = fund(tape, end - 5, e.etf) if end <= last else []
    review = industry(prices, [], peers)
    prefix = path(openings(tape, e, last, FIRST), FIRST)
    data: Row = dict(
        event=e.key,
        origin=e.seal,
        signal=tape.stamp(e.t),
        entry=tape.stamp(e.t + 1),
        asof=tape.stamp(at) if at <= last else None,
        peer_asof=tape.stamp(end) if end <= last else None,
        protocol=PROTOCOL,
        codes=codes,
        names=[e.members[c]["name"] for c in codes],
        admission=admission,
        group=e.group,
        name=GROUPS[e.group][1],
        etf=e.etf,
        review=review,
        prefix=prefix,
        **screen(prefix, review),
    )
    return dict(data, seal=digest(data)), [dict(event=e.key, code=c, prices=v) for c, v in peers.items()]


def scan(curve: list[float | None]) -> Row:
    """Use only the uninterrupted opening path. Missing data never proves a failure."""
    if len(curve) < FIRST or len(curve) > 21:
        raise ValueError("unexpected observation window")
    valid = []
    for v in curve:
        if v is None:
            break
        valid.append(v)
    if len(valid) < FIRST:
        return dict(observed=0, peak=None, pace=None, recover=None, burst=None, reach=None)
    base = valid[:FIRST]
    peak = max(base)
    pace = max(0.0, max(base[j] - base[j - 2] for j in range(2, FIRST)))
    future = range(FIRST, len(valid))
    return dict(
        observed=len(valid) - FIRST,
        peak=peak,
        pace=pace,
        recover=next((j for j in future if valid[j] >= 0), None),
        burst=next((j for j in future if valid[j] > peak and valid[j] - valid[j - 2] > pace), None),
        reach=next((j for j in future if round(valid[j], 14) >= 0.10), None),
    )


def checkpoint(ticket: Row, curve: list[float | None], asof: str | None) -> Row:
    if len(curve) != SECOND or curve[:FIRST] != ticket["prefix"]:
        raise ValueError("changed first review")
    study = scan(curve)
    if asof is None and curve[-1] is not None:
        raise ValueError("undated confirmation")
    active = (study["burst"] is not None) if asof and study["observed"] == SECOND - FIRST else None
    record = dict(event=ticket["event"], prior=ticket["seal"], asof=asof, curve=curve, active=active, **study)
    return dict(record, seal=digest(record))


def confirm(tape: Tape, e: Event, ticket: Row, last: int) -> Row:
    at = e.t + SECOND
    return checkpoint(ticket, path(openings(tape, e, last, SECOND), SECOND), tape.stamp(at) if at <= last else None)
