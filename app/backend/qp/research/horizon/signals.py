"""Measure consecutive, non-overlapping five-session declines on the original peer set."""

from __future__ import annotations

from qp.research.industry import GROUPS
from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.persistence.signals import last_six
from qp.research.personal.report import Row
from qp.research.rotation.signals import fund, industry
from qp.research.trend.signals import digest

from . import PROTOCOL, REVIEWS


def clocks(reviews: list[Row]) -> tuple[int | None, int | None]:
    first = confirmed = None
    previous = False
    for i, r in enumerate(reviews):
        fade = r["regime"] == "fade"
        if i >= len(REVIEWS) or r["offset"] != REVIEWS[i] or r["trigger"] != (previous and fade):
            raise ValueError("misaligned consecutive reviews")
        if fade:
            first = first or r["offset"]
            if previous:
                confirmed = confirmed or r["offset"]
        previous = fade
    return first, confirmed


def freeze(tape: Tape, e: Event, admission: str, last: int) -> tuple[Row, list[Row]]:
    codes = list(e.picks["A"])
    eligible = e.eligible()
    reviews: list[Row] = []
    evidence = []
    for offset in REVIEWS:
        until = e.t + offset
        if until > last:
            break
        peers = {}
        for c in eligible:
            if c in codes:
                continue
            window = last_six(tape.stocks.prices[c], until)
            peers[c] = window[0] if window else []
            evidence.append(dict(event=e.key, offset=offset, code=c, prices=peers[c]))
        snapshot = industry(fund(tape, until - 5, e.etf), [], peers)
        row = {k: v for k, v in snapshot.items() if k not in ("sector_prices", "market_prices", "lag", "market")}
        both = bool(reviews) and reviews[-1]["regime"] == row["regime"] == "fade"
        reviews.append(dict(offset=offset, asof=tape.stamp(until), trigger=both, **row))
    first, confirmed = clocks(reviews)
    record: Row = dict(
        event=e.key,
        signal=tape.stamp(e.t),
        entry=tape.stamp(e.t + 1),
        group=e.group,
        etf=e.etf,
        name=GROUPS[e.group][1],
        origin=e.seal,
        admission=admission,
        eligible=len(eligible),
        codes=codes,
        names=[e.members[c]["name"] for c in codes],
        reviews=reviews,
        first=first,
        confirmed=confirmed,
        protocol=PROTOCOL,
    )
    return dict(record, seal=digest(record)), evidence
