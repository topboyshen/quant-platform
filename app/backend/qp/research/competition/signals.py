"""Seal competition evidence at the confirmation close. Never pass returns or reviews to the allocator."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass

from qp.research.industry import GROUPS
from qp.research.industry.panel import Panel
from qp.research.industry.signals import Observation
from qp.research.leaders import SLOTS
from qp.research.leaders.signals import Event
from qp.research.personal.report import Row
from qp.research.trend.signals import digest

from . import BOOKS, PROTOCOL


def strength(share: float | None, old: float | None) -> float | None:
    if share is None and old is None:
        return None
    if share is None or old is None or not (0 < share <= 1 and 0 < old <= 1) or not math.isfinite(share / old):
        raise ValueError("invalid turnover fractions")
    return round(share / old, 10)


def snapshot(panel: Panel, obs: Observation) -> list[Row]:
    rows = []
    for g, (etf, _) in sorted(GROUPS.items()):
        r = panel.lookup[obs.day][g]
        stamp = digest(r)
        fund = obs.rows[etf]
        if (
            stamp != fund["industry_sha256"]
            or r["active"] is not fund["active"]
            or r["day"] != str(obs.day)
            or fund["day"] != r["day"]
        ):
            raise ValueError("unsealed sector")
        rows.append(
            dict(
                group=g,
                etf=etf,
                share=r["share"],
                prior_share=r["prior_share"],
                active=r["active"],
                strength=strength(r["share"], r["prior_share"]),
                leader=fund["leader"],
                common=fund["common"],
                source=stamp,
            )
        )
    return rows


def offers_for(events: list[Event], field: list[Row], signal: str, entry: str) -> dict[str, Row]:
    """Build one batch. Ties preserve the original order of sector confirmation."""
    by_group = {r["group"]: r for r in field}
    if list(by_group) != sorted(GROUPS) or len(field) != len(GROUPS) or signal >= entry:
        raise ValueError("missing or misdated sector cross section")
    if len({e.group for e in events}) != len(events):
        raise ValueError("two onsets in one sector on the same day")
    root = digest(field)
    result = {}
    ranked = sorted(events, key=lambda e: -(by_group[e.group]["strength"] or 0))
    priority = {e.key: i for i, e in enumerate(ranked, 1)}
    for order, e in enumerate(events, 1):
        r = by_group[e.group]
        share, old = r["share"], r["prior_share"]
        if (
            r["leader"] is not True
            or r["common"] is not True
            or share is None
            or old is None
            or r["strength"] != strength(share, old)
            or r["active"] is not (share > old)
            or r["etf"] != e.etf
            or e.key != signal + "/" + e.etf
            or not e.picks
        ):
            raise ValueError("missing strength at confirmation")
        data = dict(
            event=e.key,
            group=e.group,
            signal=signal,
            entry=entry,
            origin=e.seal,
            share=share,
            prior_share=old,
            active=r["active"],
            strength=r["strength"],
            order=order,
            priority=priority[e.key],
            qualifies=e.common >= 5,
            field_root=root,
            entry_protocol=PROTOCOL,
        )
        result[e.key] = dict(data, evidence=digest(data))
    return result


def form(
    events: list[Event], schedule: list[Row], panel: Panel, observations: list[Observation]
) -> tuple[dict[str, Row], dict[str, list[Row]]]:
    signals = {str(x.day): x for x in observations}
    grouped: dict[str, list[Event]] = defaultdict(list)
    for e in events:
        if e.picks:
            grouped[e.key.split("/")[0]].append(e)
    fields = {}
    offers = {}
    for row in schedule:
        signal = row["signal"]
        if batch := grouped.pop(signal, []):
            info = signals[signal]
            if info.record["seal"] != row["source"]:
                raise ValueError("mismatched confirmation")
            field = snapshot(panel, info)
            offers.update(offers_for(batch, field, signal, row["execution"]))
            fields[signal] = field
    if grouped or list(offers) != [e.key for e in events if e.picks]:
        raise ValueError("unlinked sector decision")
    return offers, fields


@dataclass(frozen=True)
class Candidate:
    key: str
    group: str
    qualified: bool
    active: bool
    strength: float


def candidate(e: Event, offer: Row) -> Candidate:
    if (
        offer["origin"] != e.seal
        or offer["group"] != e.group
        or offer["event"] != e.key
        or offer["qualifies"] is not (e.common >= 5 and bool(e.picks))
    ):
        raise ValueError("mismatched entry")
    return Candidate(e.key, e.group, offer["qualifies"], offer["active"], offer["strength"])


def restriction(item: Candidate, book: str, shadow: set[str] | None) -> str:
    if not item.qualified:
        return "thin_market"
    if book in ("C", "F", "P") and not item.active:
        return "inactive"
    if book == "P" and shadow is not None and item.key not in shadow:
        return "shadow"
    if book == "N" and item.active:
        return "growth"
    return ""


def decide(items: list[Candidate], held: dict[str, str], book: str, shadow: set[str] | None = None) -> dict[str, Row]:
    """Return all decisions, including denials, in visitation order, with no knowledge of the auction."""
    if (
        book not in BOOKS
        or (book == "P") != (shadow is not None)
        or len(held) > SLOTS
        or len(set(held.values())) != len(held)
        or len({x.group for x in items}) != len(items)
        or len({x.key for x in items}) != len(items)
    ):
        raise ValueError("invalid reservation set")
    ranked = sorted(items, key=lambda x: -x.strength) if book in ("C", "D") else items
    blocked = {x.key: restriction(x, book, shadow) for x in ranked}
    free = SLOTS - len(held)
    n = sum(not blocked[x.key] and x.group not in held for x in ranked)
    decisions = {}
    earlier: list[str] = []
    for rank, x in enumerate(ranked, 1):
        reason = blocked[x.key]
        if not reason and x.group in held:
            reason = "overlap"
        if not reason and len(earlier) >= free:
            reason = "capacity"
        decisions[x.key] = dict(
            admitted=not reason,
            reason=reason or "admitted",
            eligible=not blocked[x.key],
            held=list(held.values()),
            earlier=earlier.copy(),
            free=free,
            same=x.group in held,
            contenders=n,
            contest=0 < free < n,
            rank=rank,
        )
        if not reason:
            earlier.append(x.key)
    return decisions
