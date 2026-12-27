"""End-of-session evidence, independent of any later execution or valuation."""

from __future__ import annotations

import hashlib
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from qp.research.freeze import open_frozen_dataset
from qp.research.full_cost.account import History
from qp.research.personal.market import Bar, Date, Market, load_market
from qp.research.personal.report import Row, encoded
from qp.research.return_sources.risk import size

from . import PROTOCOL

CLASSES = ("broad", "sector_theme", "dividend")
BENCH = "510300"


def digest(value: Any) -> str:
    return hashlib.sha256(encoded(value)).hexdigest()


def load(root: Path, pin: str, *, history_sessions: int = 252) -> tuple[Market, dict[str, str], Row]:
    market = load_market(root, pin, history_sessions=history_sessions, rank_signals=False)
    frozen = open_frozen_dataset(root, verify=True)
    if frozen.manifest_sha256 != market.manifest:
        raise ValueError("changed input")
    rows = frozen.read_table("instruments").to_pylist()
    dates = {str(r["visible_at"].date()) for r in rows}
    classes = {r["code"]: r["asset_class"] for r in rows if r["asset_class"] in CLASSES}
    if len(dates) != 1 or BENCH not in classes or len(classes) < 8:
        raise ValueError("expected a single fixed diagnostic pool with a benchmark")
    return (
        market,
        classes,
        {
            "snapshot": dates.pop(),
            "all": len(rows),
            "counts": dict(Counter(r["asset_class"] for r in rows)),
            "included": classes,
            "index_identity": "code_proxy",
            "point_in_time": False,
        },
    )


def sma(quotes: list[Bar]) -> float:
    return math.fsum(q.adjusted_close for q in quotes[-60:]) / 60


@dataclass(frozen=True)
class Signal:
    day: Date
    raw: float | None
    confirmed: float | None
    ranked: tuple[str, ...]
    evidence: Row

    @property
    def valid(self) -> bool:
        return self.raw is not None and self.confirmed is not None


def observe(
    days: list[Date],
    bars: dict[Date, dict[str, Bar]],
    indices: dict[str, str],
    prior: Signal | None,
    seen: set[str],
    classes: dict[str, str] | None = None,
) -> tuple[Signal, list[Row]]:
    """Only read the 251-day prefix passed by the caller. A gap interrupts confirmation."""
    if len(days) != 251 or days != sorted(set(days)) or (prior and prior.day != days[-2]):
        raise ValueError("wrong observation sequence")
    day = days[-1]
    reasons: list[str] = []
    quotes = [bars.get(d, {}) for d in days]
    candidates: list[Row] = []
    by_index: dict[str, list[Row]] = defaultdict(list)
    bench = [q[BENCH] for q in quotes[-60:] if BENCH in q and q[BENCH].volume > 0]
    mean = sma(bench) if len(bench) == 60 else None
    if mean is None:
        reasons.append("benchmark")
    if not indices or any(not v for v in indices.values()):
        reasons.append("membership")
    for c, index in sorted(indices.items()):
        series = [q[c] for q in quotes if c in q]
        row: Row = {"day": str(day), "code": c, "index": index, "valid": sum(b.volume > 0 for b in series)}
        candidates.append(row)
        if c not in quotes[-1] and (c in seen or series):
            reasons.append(f"missing:{c}")
            row["status"] = "missing"
        elif c not in quotes[-1]:
            row["status"] = "not_seen"
        elif not quotes[-1][c].volume:
            row["status"] = "halt"
        elif row["valid"] < 251:
            row["status"] = "history"
        else:
            amount = math.fsum(b.amount for b in series[-20:]) / 20
            close, ma = series[-1].adjusted_close, sma(series)
            row.update(
                amount20=amount, close=close, ma60=ma, above=close > ma, momentum=close / series[0].adjusted_close - 1
            )
            if amount < 5_000_000:
                row["status"] = "liquidity"
            else:
                by_index[index].append(row)
    winners = []
    for group in by_index.values():
        group.sort(key=lambda x: (-x["amount20"], x["code"]))
        for i, r in enumerate(group):
            r["status"] = "duplicate_index" if i else "eligible"
        winners.append(group[0])
    winners.sort(key=lambda x: (x["momentum"], x["code"]), reverse=True)
    ranked = tuple(r["code"] for r in winners)
    count = len(ranked)
    if count < 8:
        reasons.append("too_few")
    up = sum(r["above"] for r in winners)
    direction = bench[-1].adjusted_close > mean if mean is not None else None
    raw = None if reasons else (int(bool(direction)) + int(up * 2 > count)) / 2
    confirmed = prior.confirmed if prior else None
    if prior and raw is not None and raw == prior.raw:
        confirmed = raw
    evidence = {
        "day": str(day),
        "raw": raw,
        "confirmed": confirmed,
        "change": raw is not None and confirmed != (prior.confirmed if prior else None),
        "benchmark": bench[-1].adjusted_close if mean is not None else None,
        "ma60": mean,
        "direction": direction,
        "up": up,
        "eligible": count,
        "above_half": up * 2 > count if count else None,
        "coverage": len(set(indices).intersection(quotes[-1])),
        "universe": len(indices),
        "ranked": list(ranked),
        "reasons": reasons,
        "candidates_sha256": digest(candidates),
        "leader": classes[ranked[0]] if ranked and classes else None,
        "previous": prior.evidence["seal"] if prior else None,
        "protocol": PROTOCOL,
    }
    evidence["seal"] = digest(evidence)
    return Signal(day, raw, confirmed, ranked, evidence), candidates


@dataclass(frozen=True)
class Plan:
    signal: Signal
    basket: tuple[str, ...]
    base: float
    level: float
    reselect: bool
    switch: bool

    def record(self) -> Row:
        return {
            "signal": str(self.signal.day),
            "evidence": self.signal.evidence["seal"],
            "basket": list(self.basket),
            "base": self.base,
            "level": self.level,
            "reselect": self.reselect,
            "switch": self.switch,
        }


class Tape:
    """A fixed-pool diagnostic. Repeated window starts reset portfolio clocks, never signal history."""

    def __init__(self, market: Market, classes: dict[str, str]):
        dates = sorted(market.bars)
        warm = len(dates) - len(market.sessions)
        if warm < 252 or dates[warm:] != market.sessions or not classes.keys() <= market.names.keys():
            raise ValueError("misaligned signal history")
        indices = {code: code for code in classes}
        self.classes = classes
        self.observations: list[Signal] = []
        self.candidates: list[Row] = []
        seen: set[str] = set()
        for day in dates[: warm - 2]:
            seen.update(market.bars[day])
        previous = None
        for j in range(warm - 2, len(dates)):
            previous, rows = observe(dates[j - 250 : j + 1], market.bars, indices, previous, seen, classes)
            seen.update(market.bars[dates[j]])
            self.observations.append(previous)
            self.candidates.extend(rows)
        self.before = dict(zip(market.sessions, self.observations[1:-1], strict=True))
        first = next((i for i, d in enumerate(market.sessions) if self.before[d].valid), None)
        if first is None:
            raise ValueError("no common confirmed start")
        dates = market.sessions[first:]
        signals = {d: (self.before[d].day, list(self.before[d].ranked)) for d in dates if self.before[d].valid}
        self.market = replace(
            market,
            sessions=dates,
            signals=signals,
            complete_months={m: v for m, v in market.complete_months.items() if v[0] >= dates[0]},
        )
        self.history = History(self.market)

    def plans(self, days: list[Date]) -> dict[Date, Plan]:
        """The state and budget used by all three momentum books."""
        basket: tuple[str, ...] = ()
        base = 0.0
        level = 1.0
        result = {}
        for i, d in enumerate(days):
            sig = self.before[d]
            if sig.day >= d or (i and sig.day != days[i - 1]):
                raise ValueError("decision must precede the next opening")
            reselect = sig.valid and i % 20 == 0
            switch = sig.valid and sig.confirmed != level
            if sig.valid:
                assert sig.confirmed is not None
                level = sig.confirmed
                if reselect:
                    basket = sig.ranked[:8]
                    base = size(self.history.plans[d].momentum)
                else:
                    basket = tuple(c for c in basket if c in sig.ranked)
            result[d] = Plan(sig, basket, base, level, reselect, switch)
        return result
