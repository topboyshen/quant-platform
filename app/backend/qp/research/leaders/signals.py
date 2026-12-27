"""At-close evidence and deterministic allocation. No account or outcome is an input."""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import fmean

from qp.research.industry import BY_CODE
from qp.research.industry.members import dated, members
from qp.research.industry.panel import Panel, combined
from qp.research.industry.signals import Observation
from qp.research.personal.ledger import INITIAL
from qp.research.personal.report import Row
from qp.research.trend.signals import digest

from . import HOLD, MIN_AMOUNT, MIN_MEMBERS, PROTOCOL, SEATS, SLOTS
from .tape import Tape


@dataclass(frozen=True)
class Event:
    t: int
    key: str
    group: str
    common: int
    etf: str
    picks: dict[str, tuple[str, ...]]
    members: dict[str, Row]
    seal: str

    def eligible(self) -> list[str]:
        return sorted(c for c, r in self.members.items() if not r["reason"])


@dataclass
class Sample:
    start: int
    end: int
    daily: list[Row]
    events: list[Event]
    complete: dict[str, tuple[int, int]]


def eligibility(c: str, label: str, conflict: bool, valid: bool, weight: float, amount: float, close: int) -> str:
    if not c.startswith(("00", "60")):
        return "board"
    if not valid or close <= 0:
        return "history"
    if weight <= 0:
        return "weight"
    if conflict:
        return "conflict"
    if "ST" in label.upper() or "退" in label:
        return "warning"
    if amount < MIN_AMOUNT:
        return "amount"
    if close * 100 * 6 * SEATS > INITIAL * 1000:
        return "lot"
    return ""


def distance(a: Row, b: Row) -> float:
    return abs(math.log(a["weight"] / b["weight"])) + abs(math.log(a["amount"] / b["amount"]))


def rank(pool: dict[str, Row], etf: str) -> dict[str, tuple[str, ...]]:
    available = sorted(c for c, r in pool.items() if not r["reason"])
    if not available:
        return {}
    orders = {}
    for key, period in (("A", "early"), ("L", "late"), ("R", "whole")):
        average = fmean(pool[c][period] for c in available)
        codes = sorted(available, key=lambda c: (-pool[c][period], c))
        for i, c in enumerate(codes, 1):
            pool[c][period + "_rank"] = i
            pool[c][period + "_relative"] = pool[c][period] - average
        orders[key] = tuple(codes[:SEATS])
    if len(available) < MIN_MEMBERS:
        return {}
    peers = set(available).difference(orders["A"])
    matched = []
    for c in orders["A"]:
        peer = min(peers, key=lambda m: (distance(pool[c], pool[m]), m))
        peers.remove(peer)
        matched.append(peer)
        pool[c]["peer"] = peer
        pool[c]["distance"] = distance(pool[c], pool[peer])
    return {**orders, "M": tuple(matched), "F": (etf,)}


def event_at(tape: Tape, panel: Panel, obs: Observation, t: int, etf: str) -> Event:
    g = BY_CODE[etf]
    info = panel.lookup[obs.day][g]
    published, snapshot = dated(info["published"]), dated(info["snapshot"])
    if not (published < obs.day and snapshot <= tape.stocks.dates[t - 5] and tape.stocks.dates[t] == obs.day):
        raise ValueError("unavailable membership")
    group = combined(g, members(tape.stocks, published, snapshot))
    rows = {}
    key = str(obs.day) + "/" + etf
    valid_codes = []
    for m in group:
        c = m.code
        if c in rows:
            raise ValueError("duplicate in roster")
        name, conflict = tape.names[published, c]
        s = m.series
        ok = s is not None and s.valid(t)
        q = tape.quote(t, c) if ok else None
        amount = 0.0
        early = late = whole = None
        if ok and s is not None:
            valid_codes.append(c)
            amount = (s.traded[t + 1] - s.traded[t - 19]) * 50
            early = s.price[t - 5] / s.price[t - 20] - 1
            late = s.price[t] / s.price[t - 5] - 1
            whole = s.price[t] / s.price[t - 20] - 1
        reason = eligibility(c, name, conflict, ok, m.weight, amount, q.close if q else 0)
        rows[c] = dict(
            event=key,
            group=g,
            published=str(published),
            snapshot=str(snapshot),
            code=c,
            name=name,
            weight=m.weight,
            amount=amount if ok else None,
            close=q.close / 1000 if q else None,
            early=early,
            late=late,
            whole=whole,
            reason=reason,
        )
    if digest(valid_codes) != info["members_sha256"] or len(rows) != info["members"] or not info["diffusion"]:
        raise ValueError("cohort differs from previously confirmed membership")
    picks = rank(rows, etf)
    seal = digest(dict(protocol=PROTOCOL, source=obs.record["seal"], rows=rows, picks=picks))
    return Event(t, key, g, len(obs.ranked["D"]), etf, picks, rows, seal)


def sample(tape: Tape, panel: Panel, signals: list[Observation], limits: tuple[str, str]) -> Sample:
    dates = tape.stocks.dates
    lo, hi = (dates.index(dated(d)) for d in limits)
    observations = {s.day: s for s in signals}
    if len(observations) != len(signals) or lo < 80 or lo >= hi:
        raise ValueError("invalid clock")
    events = []
    daily = []
    complete = {}
    previous = None
    for t in range(lo - 1, hi):
        obs = observations[dates[t]]
        ordered = obs.ranked["D"]
        new = [c for c in ordered if obs.rows[c]["transition"] == "onset"]
        batch = []
        for c in new:
            if not (obs.rows[c]["leader"] and obs.rows[c]["common"]):
                raise ValueError("onset outside confirmation")
            e = event_at(tape, panel, obs, t, c)
            events.append(e)
            batch.append(e.seal)
        row = dict(
            signal=str(dates[t]),
            execution=str(dates[t + 1]),
            common=len(ordered),
            leaders=obs.record["leaders"],
            onsets=new,
            events=batch,
            source=obs.record["seal"],
            previous=previous,
        )
        previous = digest(row)
        daily.append(dict(**row, seal=previous))
    for name, days in tape.market.complete_months.items():
        if dates[lo] <= days[0] and days[-1] <= dates[hi]:
            complete[name] = (dates.index(days[0]), dates.index(days[-1]))
    return Sample(lo, hi, daily, events, complete)


def allocate(events: list[Event], lo: int, hi: int) -> dict[str, str]:
    """Positions occupy [entry, entry + HOLD). A failed fill never frees a slot early."""
    decisions = {}
    occupied: dict[str, int] = {}
    past = -1
    for e in events:
        at = e.t + 1
        if not lo <= at <= hi:
            continue
        if e.key in decisions or at < past:
            raise ValueError("events out of order")
        past = at
        occupied = {g: end for g, end in occupied.items() if end > at}
        if e.common < 5:
            why = "thin_market"
        elif not e.picks:
            why = "thin_group"
        elif e.group in occupied:
            why = "overlap"
        elif len(occupied) >= SLOTS:
            why = "capacity"
        else:
            why = "admitted"
            occupied[e.group] = at + HOLD
        decisions[e.key] = why
    return decisions
