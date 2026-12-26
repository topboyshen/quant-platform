"""Day-ahead sizing for the six portfolios in research/RETURN-SOURCES.md."""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import stdev

from qp.research.personal.ledger import Account, Scenario
from qp.research.personal.market import Date, Market
from qp.research.personal.report import Row

BUDGET = 0.10
LOOKBACK = 60
ANNUAL = 252
BOOKS = ("M", "E", "Mr", "Er", "Mc", "Ec")
SCALED = ("Mr", "Er")
STRESS = (0.05, 0.10, 0.15)


def annual_volatility(returns: list[float]) -> float:
    if len(returns) < 2 or not all(math.isfinite(r) for r in returns):
        raise ValueError("insufficient or invalid return series")
    return stdev(returns) * math.sqrt(ANNUAL)


def size(vol: float) -> float:
    if not math.isfinite(vol) or vol < 0:
        raise ValueError("invalid volatility")
    return BUDGET / vol if vol > BUDGET else 1.0


@dataclass(frozen=True)
class Estimate:
    signal: Date
    momentum: float
    equal: float

    def scale(self, key: str) -> float:
        if key not in BOOKS:
            raise ValueError("unknown portfolio")
        if key in ("M", "E"):
            return 1.0
        m, e = size(self.momentum), size(self.equal)
        if key in ("Mc", "Ec"):
            return min(m, e)
        return m if key == "Mr" else e


def estimate(market: Market, history: list[Date], day: Date) -> Estimate:
    """History includes the signal close and excludes execution-day prices."""
    signal, ranked = market.signals[day]
    if (
        len(history) != LOOKBACK + 1
        or history[-1] != signal
        or signal >= day
        or any(a >= b for a, b in zip(history, history[1:], strict=False))
        or len(ranked) < 8
        or len(ranked) != len(set(ranked))
    ):
        raise ValueError("invalid risk window or universe")
    m, e = [], []
    for a, b in zip(history, history[1:], strict=False):
        try:
            returns = [market.bars[b][c].adjusted_close / market.bars[a][c].adjusted_close - 1 for c in ranked]
        except (KeyError, ZeroDivisionError) as exc:
            raise ValueError("risk window has a missing price") from exc
        if any(not math.isfinite(x) or x <= -1 for x in returns):
            raise ValueError("invalid risk input")
        m.append(math.fsum(returns[:8]) / 8)
        e.append(math.fsum(returns) / len(returns))
    return Estimate(signal, annual_volatility(m), annual_volatility(e))


def schedule(market: Market) -> dict[Date, Estimate]:
    days = sorted(market.bars)
    if days[-len(market.sessions) :] != market.sessions:
        raise ValueError("risk calendar mismatch")
    where = {d: i for i, d in enumerate(days)}
    out = {}
    for day in sorted(market.signals):
        index = where[day]
        out[day] = estimate(market, days[max(0, index - LOOKBACK - 1) : index], day)
    return out


class Portfolio(Account):
    """Same trades, fees, distributions, settlement and cash limits as the monthly ledger."""

    def __init__(
        self,
        market: Market,
        plans: dict[Date, Estimate],
        key: str,
        cost: int,
        withdraw: bool = False,
        *,
        track: bool = False,
    ):
        if key not in BOOKS:
            raise ValueError("unknown portfolio")
        super().__init__(market, Scenario("c13" if key.startswith("M") else "ew20", cost, withdraw))
        self.plans = plans
        self.key = key
        self.track = track
        self.daily: list[Row] = []
        self.orders: list[Row] = []
        self.turnover = 0.0
        self.contributions: list[dict[str, float]] = []

    def _target_fraction(self) -> float:
        plan = self.plans[self.day]
        if plan.signal != self.market.signals[self.day][0]:
            raise ValueError("sizing and ranking date mismatch")
        return plan.scale(self.key)

    def _close(self, payment: float | None) -> None:
        if not self.track:
            super()._close(payment)
            return
        # Start with the prior close (unchanged across an external month boundary).
        marks = {c: n * self.last[c] for c, n in self.held.items()}
        changes = dict(self.month.changes)
        fees, slip, tail = self.month.commission, self.month.slippage, self.month.rounding
        start = len(self.month.events)
        before = self.balance
        super()._close(payment)
        if self.rule.withdraw or before <= 0 or self.balance <= 0:
            raise ValueError("continuous risk measures require an invested, flow-free account")
        by_code = {
            c: self.month.changes[c]
            - changes.get(c, 0.0)
            + self.held.get(c, 0) * self.last.get(c, 0.0)
            - marks.get(c, 0.0)
            for c in sorted(self.month.changes)
        }
        fee, impact, rounding = self.month.commission - fees, self.month.slippage - slip, self.month.rounding - tail
        if abs(math.fsum(by_code.values()) - fee - impact + rounding - (self.balance - before)) > 1e-5:
            raise ValueError("daily security contributions do not reconcile")
        self.contributions.append(by_code)
        events = self.month.events[start:]
        turnover = math.fsum(t["price"] * t["qty"] for t in events if t["kind"] in ("buy", "sell")) / before
        self.turnover += turnover
        plan = self.plans[self.day] if any(t["kind"] == "rebalance" for t in events) else None
        for event in events:
            if event["kind"] != "rebalance":
                self.orders.append({"book": self.key, **event})
        self.daily.append(
            {
                "book": self.key,
                "day": str(self.day),
                "nav": round(self.balance, 6),
                "cash": self.cash,
                "receivable": round(self.receivable, 4),
                "commission": fee,
                "slippage": impact,
                "rounding": rounding,
                "pnl": round(self.balance - before, 6),
                "return": self.balance / before - 1,
                "exposure": (self.balance - self.cash - self.receivable) / self.balance,
                "turnover": turnover,
                "drawdown": max(0.0, 1 - self.balance / self.assets.high),
                "signal": str(plan.signal) if plan else None,
                "forecast": (plan.momentum if self.key.startswith("M") else plan.equal) if plan else None,
                "target": plan.scale(self.key) if plan else None,
            }
        )
