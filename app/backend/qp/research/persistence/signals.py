"""Closed-bar evidence. No execution, holdings, realized ranks or prior performance are inputs."""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import fmean, median

from qp.research.industry.members import Series, Stocks
from qp.research.leaders import SEATS
from qp.research.leaders.signals import Event, Sample, allocate
from qp.research.personal.report import Row
from qp.research.trend.signals import digest

from . import MIN_PEERS, PROTOCOL, REVIEW


def last_six(history: Series, s: int) -> tuple[list[float], list[float]] | None:
    if s < 5 or s >= len(history.price):
        raise ValueError("clock outside the visible history")
    if history.gaps[s + 1] != history.gaps[s - 5]:
        return None
    prices = list(history.price[s - 5 : s + 1])
    turnover = [(history.traded[i + 1] - history.traded[i]) * 1000 for i in range(s - 4, s + 1)]
    return prices, turnover


def classify(prices: list[float], turnover: list[float], peer_median: float | None, peers: int) -> Row:
    if (len(prices), len(turnover)) not in ((6, 5), (0, 0)) or not all(
        x > 0 and math.isfinite(x) for x in prices + turnover
    ):
        raise ValueError("bad signal window")
    if peers < 0 or (peer_median is not None and not math.isfinite(peer_median)):
        raise ValueError("bad breadth")
    blank = dict(
        ret5=None,
        mean5=None,
        up=None,
        down=None,
        relative=None,
        below=None,
        heavy=None,
        score=None,
        state="unknown",
        warn=None,
    )
    if not prices or peers < MIN_PEERS or peer_median is None:
        return blank
    change = prices[-1] / prices[0] - 1
    average = fmean(prices[1:])
    up = math.fsum(v for j, v in enumerate(turnover) if prices[j + 1] > prices[j])
    down = math.fsum(v for j, v in enumerate(turnover) if prices[j + 1] < prices[j])
    weak = change < peer_median
    below = prices[-1] < average
    heavy = down > up
    grade = sum((weak, below, heavy))
    return dict(
        ret5=change,
        mean5=average,
        up=up,
        down=down,
        relative=weak,
        below=below,
        heavy=heavy,
        score=grade,
        state=("sustained", "mixed", "warning", "warning")[grade],
        warn=grade >= 2,
    )


def observe(stocks: Stocks, e: Event, offset: int) -> list[Row]:
    if offset not in (0, REVIEW) or not e.picks or len(e.picks["A"]) != SEATS:
        raise ValueError("invalid decision")
    s = e.t + offset
    pool = e.eligible()
    by_code = {c: last_six(stocks.prices[c], s) for c in pool}
    valid = [(c, v[0][-1] / v[0][0] - 1) for c, v in by_code.items() if v is not None]
    center = median(v for _, v in valid) if valid else None
    identity = digest(valid)
    observations = []
    for i, c in enumerate(e.picks["A"]):
        prices, turnover = by_code[c] or ([], [])
        observations.append(
            dict(
                event=e.key,
                origin=e.seal,
                group=e.group,
                offset=offset,
                slot=i + 1,
                code=c,
                name=e.members[c]["name"],
                peer=e.picks["M"][i],
                signal=str(stocks.dates[e.t]),
                asof=str(stocks.dates[s]),
                eligible=len(pool),
                peers=len(valid),
                median=center,
                universe=identity,
                prices=prices,
                amounts=turnover,
                **classify(prices, turnover, center, len(valid)),
            )
        )
    return observations


@dataclass(frozen=True)
class Instructions:
    """One site's decisions. Only use 'exit' on or after the review execution date."""

    first: tuple[Row, ...]
    review: tuple[Row, ...]

    def skipped(self, book: str) -> tuple[str, ...]:
        if book == "D":
            return tuple(x["code"] for x in self.review if x["warn"] is True)
        if book == "X":
            return tuple(x["code"] for x in self.first if x["warn"] is None)
        if book == "S":
            return tuple(x["code"] for x in self.first if x["relative"] is not False)
        if book == "P":
            return tuple(x["code"] for x in self.first if x["warn"] is not False)
        return ()

    def substitutes(self) -> tuple[str, ...]:
        return tuple(x["peer"] if x["warn"] else x["code"] for x in self.first)


def form(stocks: Stocks, band: Sample) -> tuple[list[Row], list[Row], dict[str, Instructions]]:
    decision = allocate(band.events, band.start, band.end)
    facts = []
    rows = []
    tickets = {}
    seen = set()
    for e in band.events:
        if e.key in seen or not band.start <= e.t + 1 <= band.end:
            raise ValueError("duplicate or foreign decision")
        seen.add(e.key)
        facts.append(
            dict(
                event=e.key,
                group=e.group,
                signal=str(stocks.dates[e.t]),
                entry=str(stocks.dates[e.t + 1]),
                admission=decision[e.key],
                picks=e.picks,
                seal=e.seal,
                common=e.common,
                eligible=len(e.eligible()),
                members=len(e.members),
                etf=e.etf,
                names={c: e.members[c]["name"] for key, codes in e.picks.items() if key != "F" for c in codes},
            )
        )
        if not e.picks:
            continue
        first = observe(stocks, e, 0)
        review = observe(stocks, e, REVIEW) if e.t + REVIEW <= band.end else []
        tickets[e.key] = Instructions(tuple(first), tuple(review))
        rows.extend(first + review)
    previous = None
    rows.sort(key=lambda x: (x["asof"], x["event"], x["slot"]))
    for r in rows:
        r.update(previous=previous, protocol=PROTOCOL)
        previous = digest(r)
        r["seal"] = previous
    return facts, rows, tickets
