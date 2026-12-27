"""Fixed-exposure selection on the existing raw-price execution and settlement engine."""

from __future__ import annotations

from dataclasses import dataclass, replace

from qp.research.personal.market import Date, Market
from qp.research.personal.report import Row
from qp.research.trend.account import ExecutionLedger

from . import BOOKS
from .signals import Observation, plan


@dataclass
class Band:
    name: str
    market: Market
    before: dict[Date, Observation]

    @classmethod
    def select(cls, name: str, limits: tuple[str, str], market: Market, signals: list[Observation]) -> Band:
        lo, hi = map(Date.fromisoformat, limits)
        days = [d for d in market.sessions if lo <= d <= hi]
        if not days or (days[0], days[-1]) != (lo, hi):
            raise ValueError("missing account boundary")
        closes = {sig.day: sig for sig in signals}
        dates = sorted(market.bars)
        if len(closes) != len(signals) or [s.day for s in signals] != dates[-len(signals) :]:
            raise ValueError("duplicate or misaligned signal day")
        begin = dates.index(lo)
        if not begin:
            raise ValueError("missing prior close")
        before = {d: closes[dates[begin + i - 1]] for i, d in enumerate(days)}
        months = {m: ds for m, ds in market.complete_months.items() if lo <= ds[0] and ds[-1] <= hi}
        if len(months) < 12 or next(iter(months.values()))[0] != lo:
            raise ValueError("not enough whole months")
        return cls(
            name,
            replace(
                market,
                sessions=days,
                complete_months=months,
                signals={d: (s.day, list(s.ranked["R"])) for d, s in before.items()},
            ),
            before,
        )

    def decisions(self) -> list[Row]:
        rows: list[Row] = []
        for i, day in enumerate(self.market.sessions):
            rows.append(plan(self.before[day], day, i % 20 == 0, rows[-1]["seal"] if rows else None))
        return rows


class Ledger(ExecutionLedger):
    def __init__(self, band: Band, key: str, case: str, *, withdraw: bool = False, track: bool = False):
        if key not in BOOKS:
            raise ValueError("unknown sector account")
        super().__init__(band.market, key, case, candidate=key == "D", history=None, withdraw=withdraw, track=track)
        self.before = band.before
        self.slots = 3
        self.base = 0.5
        self.level = 1.0

    def _rebalance(self) -> None:
        days = self.market.sessions
        current = self.before[self.day]
        if current.day >= self.day or (self.current_index and current.day != days[self.current_index - 1]):
            raise ValueError("misaligned execution day")
        # In the delayed branch only the rank decision waits. Risk exits use the latest close.
        due = self.session % 20 == int(self.late)
        signal = self.before[days[self.current_index - 1]] if due and self.late else current
        forced = set(current.forced)
        self.remaining = tuple(c for c in self.remaining if c not in forced)
        targets = {c: min(q, self.held[c]) for c, q in self.ceilings.items() if c in self.held}
        self.reasons = {c: "retry" for c in targets}
        mode = "retry" if targets else "hold"
        basket = signal.basket(self.key) if due else ()
        if basket:
            self.slots = len(basket)
            self.remaining = tuple(c for c in basket if c not in forced)
            self.reasons = {}
            targets = self._targets()
            mode = "rebuild"
        for c in sorted(forced & self.held.keys()):
            targets[c] = 0
            self.reasons[c] = "forced_exit"
            if mode == "hold":
                mode = "forced_exit"
        if targets or self.ceilings:
            self._trade(targets)
        if self.track:
            self.details = {
                "mode": mode,
                "decision": str(signal.day) if due else None,
                "risk_close": str(current.day),
                "skipped": due and not basket,
                "basket": list(self.remaining),
                "slots": self.slots,
                "target": self.base * len(self.remaining) / self.slots,
                "orders": self.orders,
                "targets": targets,
            }
            if mode != "hold":
                self.checks.append({"day": str(self.day), **self.details})
