"""Freeze sector, market and ex-trio breadth before observing a single exit or forward price."""

from __future__ import annotations

import math
from dataclasses import dataclass

from qp.research.leaders.signals import Event, Sample
from qp.research.leaders.tape import Tape
from qp.research.persistence import REVIEW
from qp.research.persistence.portfolio import aligned
from qp.research.persistence.signals import Instructions, last_six
from qp.research.personal.report import Row
from qp.research.trend.signals import BENCH, digest

from . import BOOKS, PROTOCOL


def coverage(n: int) -> int:
    return max(5, (4 * n + 4) // 5)


def state(sector: float | None, eligible: int, up: int, down: int, valid: int) -> str:
    if not (0 <= up <= up + down <= valid <= eligible) or (sector is not None and not -1 < sector < math.inf):
        raise ValueError("invalid sector counts or price")
    if sector is None or valid < coverage(eligible):
        return "unknown"
    if sector > 0 and up * 2 > valid:
        return "continue"
    if sector < 0 and down * 2 > valid:
        return "fade"
    return "split"


def change(prices: list[float]) -> float | None:
    if not prices:
        return None
    if len(prices) != REVIEW + 1 or not all(0 < x < math.inf for x in prices):
        raise ValueError("expected six positive adjusted closes")
    return prices[-1] / prices[0] - 1


def fund(tape: Tape, t: int, symbol: str) -> list[float]:
    prices = []
    for i in range(t, t + REVIEW + 1):
        bar = tape.market.bars.get(tape.stocks.dates[i], {}).get(symbol)
        if bar is None or not bar.volume > 0:
            return []
        prices.append(bar.adjusted_close)
    return prices


def industry(sector: list[float], market: list[float], peers: dict[str, list[float]]) -> Row:
    valid = [r for prices in peers.values() if (r := change(prices)) is not None]
    up = sum(r > 0 for r in valid)
    down = sum(r < 0 for r in valid)
    ret, bench = change(sector), change(market)
    return dict(
        sector_prices=sector,
        market_prices=market,
        sector=ret,
        market=bench,
        lag=None if ret is None or bench is None else ret < bench,
        eligible=len(peers),
        needed=coverage(len(peers)),
        valid=len(valid),
        up=up,
        down=down,
        flat=len(valid) - up - down,
        regime=state(ret, len(peers), up, down, len(valid)),
        universe=digest(peers),
    )


def decisions(regime: str, pullback: bool | None, lag: bool | None, warn: bool | None) -> tuple[str, ...]:
    fade = regime == "fade"
    flags = dict(R=fade and pullback, G=fade, B=pullback, H=fade and pullback and lag, D=warn, E=True)
    return tuple(b for b in BOOKS if flags.get(b) is True)


@dataclass(frozen=True)
class Ticket:
    rows: tuple[Row, ...]

    def exit(self, book: str) -> tuple[str, ...]:
        return tuple(r["code"] for r in self.rows if book in r["orders"])


def observe(tape: Tape, e: Event, old: Instructions) -> tuple[list[Row], list[Row]]:
    if not aligned(tape, e, old.review, REVIEW):
        raise ValueError("invalid review date or seats")
    peers = {}
    for c in e.eligible():
        if c not in e.picks["A"]:
            window = last_six(tape.stocks.prices[c], e.t + REVIEW)
            peers[c] = window[0] if window is not None else []
    if len(peers) + len(old.review) != len(e.eligible()):
        raise ValueError("trio outside the frozen pool")
    evidence = industry(fund(tape, e.t, e.etf), fund(tape, e.t, BENCH), peers)
    rows = []
    for old_row in old.review:
        r = change(old_row["prices"])
        draw = None if r is None else r < 0
        orders = decisions(evidence["regime"], draw, evidence["lag"], old_row["warn"])
        rows.append(
            dict(
                event=e.key,
                group=e.group,
                signal=tape.stamp(e.t),
                offset=REVIEW,
                asof=tape.stamp(e.t + REVIEW),
                etf=e.etf,
                slot=old_row["slot"],
                code=old_row["code"],
                name=old_row["name"],
                peer=old_row["peer"],
                origin=e.seal,
                parent=old_row["seal"],
                warn=old_row["warn"],
                prices=old_row["prices"],
                ret5=r,
                pullback=draw,
                orders=orders,
                **evidence,
            )
        )
    return rows, [
        dict(event=e.key, asof=tape.stamp(e.t + REVIEW), code=c, prices=p, ret5=change(p)) for c, p in peers.items()
    ]


def form(tape: Tape, band: Sample, prior: dict[str, Instructions]) -> tuple[list[Row], list[Row], dict[str, Ticket]]:
    signals: list[Row] = []
    breadth: list[Row] = []
    tickets = {}
    for e in band.events:
        if not e.picks:
            continue
        old = prior[e.key]
        if e.t + REVIEW > band.end:
            if old.review:
                raise ValueError("review beyond cutoff")
            tickets[e.key] = Ticket(())
            continue
        rows, peers = observe(tape, e, old)
        breadth.extend(peers)
        signals.extend(rows)
        tickets[e.key] = Ticket(tuple(rows))
    previous = None
    signals.sort(key=lambda x: (x["asof"], x["event"], x["slot"]))
    for row in signals:
        row.update(previous=previous, protocol=PROTOCOL)
        previous = digest(row)
        row["seal"] = previous
    return signals, breadth, tickets
