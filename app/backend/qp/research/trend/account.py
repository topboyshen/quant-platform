"""Cash ledgers for the fixed set of controls, including unfilled risk reductions."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod

from qp.research.full_cost.account import ADVERSE, DOUBLE, STANDARD, Book, History
from qp.research.personal.ledger import LOT
from qp.research.personal.market import Date, Market
from qp.research.personal.report import Row
from qp.research.return_sources.risk import size

from .signals import BENCH, Plan, Tape

BOOKS = ("M", "T", "K", "L")
CASES = ("standard", "double", "adverse", "late", "partial")


class ExecutionLedger(Book, ABC):
    """Common opening orders and closing receipts, independent of the selection rule."""

    def __init__(
        self,
        market: Market,
        key: str,
        case: str,
        *,
        candidate: bool,
        history: History | None,
        withdraw: bool,
        track: bool,
    ):
        if case not in CASES:
            raise ValueError("unknown trading assumption")
        rates = DOUBLE if case == "double" else ADVERSE if candidate and case == "adverse" else STANDARD
        # Without a risk forecast this book uses external decisions. Subclasses supply them.
        super().__init__(
            market,
            ("L" if key == "L" else "Mr") if history else "G",
            rates,
            history=history,
            decisions=None if history else {},
            withdraw=withdraw,
            track=track,
        )
        self.key, self.case = key, case
        self.late = candidate and case == "late"
        self.partial = candidate and case == "partial"
        self.ceilings: dict[str, int] = {}
        self.remaining: tuple[str, ...] = ()
        self.level = 0.0 if self.late else 1.0
        self.base = 0.0
        self.slots = 8
        self.details: Row = {}
        self.orders: list[Row] = []
        self.shortfalls = 0

    def _rebalance_due(self) -> bool:
        return True

    def _open(self, day: Date, deposit: float, fund: bool) -> None:
        self.details = {}
        self.orders = []
        super()._open(day, deposit, fund)

    def _targets(self) -> dict[str, int]:
        """Keep empty slots in cash. An unavailable opening cannot be a fill."""
        value = max(0.0, self._mark() - self.reserved - self.receivable)
        budget = value * self.base * self.level * (1 - 2 * (self.fee + self.slip))
        targets = {}
        for c in sorted(self.held.keys() | set(self.remaining)):
            n = self.held.get(c, 0)
            q = 0
            if c in self.remaining and budget:
                # The ex-day conversion ratio is known only at the close. A new
                # position has no prior holding to mark, even if an old price is cached.
                if not n and (c in self.conversions or c not in self.market.bars[self.day]):
                    self.issue(c, "rebalance_unfilled")
                    self.shortfalls += 1
                    self.orders.append(
                        {"code": c, "requested": None, "filled": 0, "value": None, "purpose": "rebalance"}
                    )
                    continue
                q = math.floor(budget * (1 / self.slots) / (self._price(c) * (1 + self.slip)) / LOT) * LOT
                if not q:
                    self.issue(c, "below_lot")
                if q and n % LOT:
                    q = n + math.trunc((q - n) / LOT) * LOT
            targets[c] = q
        return targets

    def _trade(self, targets: dict[str, int]) -> None:
        before = self.held.copy()
        allowed: dict[str, int] = {}
        for c, q in sorted(targets.items()):
            held = before.get(c, 0)
            delta = q - held
            if not delta:
                continue
            if not self._tradable(c):
                self.issue(c, "rebalance_unfilled")
                continue
            if self.partial:
                limit = LOT * math.ceil(abs(delta) / (2 * LOT))
                if limit < abs(delta):
                    self.issue(c, "partial")
                    q = held + (limit if delta > 0 else -limit)
            allowed[c] = q
        self._execute(allowed)
        self.ceilings = {}
        for c, q in sorted(targets.items()):
            n = before.get(c, 0)
            held = self.held.get(c, 0)
            if n == q:
                continue
            if q != held:
                self.shortfalls += 1
                if q < held:
                    self.ceilings[c] = q
            if self.track:
                self.orders.append(
                    {
                        "code": c,
                        "requested": q - n,
                        "filled": held - n,
                        "value": abs(q - held) * self._price(c),
                        "purpose": self.reasons.get(c, "rebalance"),
                    }
                )

    def _close(self, payment: float | None) -> None:
        start = len(self.month.events)
        super()._close(payment)
        events = self.month.events[start:]
        for event in events:
            if event["kind"] == "conversion" and event["code"] in self.ceilings:
                c = event["code"]
                # Floor the retained limit to lots measured from the converted holding.
                n = self.held[c]
                q = math.floor(self.ceilings[c] * event["ratio"])
                self.ceilings[c] = max(0, n - LOT * math.ceil((n - q) / LOT))
        if self.track:
            daily = self.daily[-1]
            daily.update(
                self.details,
                ceilings=self.ceilings.copy(),
                unfilled_value=math.fsum(o["value"] or 0 for o in self.orders),
                unpriced=sum(o["value"] is None for o in self.orders),
                exposure=daily["invested"] / daily["nav"],
                buys=sum(e["qty"] for e in events if e["kind"] == "buy"),
                sells=sum(e["qty"] for e in events if e["kind"] == "sell"),
            )

    @abstractmethod
    def _rebalance(self) -> None:
        """Translate only the previous close's information into orders."""


class Ledger(ExecutionLedger):
    """One account per path. Signal decisions never depend on this account's returns."""

    def __init__(
        self, tape: Tape, plans: dict[Date, Plan], key: str, case: str, *, withdraw: bool = False, track: bool = False
    ):
        if key not in (*BOOKS, "B") or case not in CASES:
            raise ValueError("unknown portfolio or trading assumption")
        super().__init__(
            tape.market, key, case, candidate=key == "T", history=tape.history, withdraw=withdraw, track=track
        )
        self.plans = plans

    def _plan(self) -> tuple[Plan | None, set[str] | None]:
        current = self.plans[self.day]
        sig = current.signal
        if sig.day >= self.day or (self.current_index and sig.day != self.market.sessions[self.current_index - 1]):
            raise ValueError("invalid trading clock")
        eligible = set(sig.ranked) if sig.valid else None
        if self.late:
            queued = self.plans[self.market.sessions[self.current_index - 1]] if self.session else None
            return queued if sig.valid else None, eligible
        return current if sig.valid else None, eligible

    def _trim(self, eligible: set[str]) -> tuple[dict[str, int], float]:
        assert self.history is not None
        kept = {c: n for c, n in self.original.items() if c in eligible}
        if kept and self.prev_investible <= 0:
            raise ValueError("missing investible capital")
        weights = {c: n * self.last[c] / self.prev_investible for c, n in kept.items()}
        vol = self.history.retained_vol(self.day, weights)
        ratio = size(vol)
        desired = {}
        for c, n in kept.items():
            limit = max(0, n - LOT * math.ceil(n * (1 - ratio) / LOT))
            if limit < self.held.get(c, 0):
                desired[c] = limit
                self.reasons[c] = "risk_trim"
        return desired, vol

    def _rebalance(self) -> None:
        plan, eligible = self._plan()
        if eligible is not None and self.key != "B":
            self.remaining = tuple(c for c in self.remaining if c in eligible)
        targets = {c: min(q, self.held[c]) for c, q in self.ceilings.items() if c in self.held}
        self.reasons = {c: "retry" for c in targets}
        mode = "retry" if targets else "hold"
        vol = None
        if self.key == "B":
            if not self.session:
                self.remaining, self.base, self.slots = (BENCH,), 1.0, 1
                mode = "rebuild"
        elif plan and plan.signal.valid and eligible is not None:
            assert self.history is not None
            if self.key == "L":
                if self.session % 60 == 0:
                    self.remaining = plan.signal.ranked
                    self.slots = len(self.remaining)
                    vol = self.history.plans[self.day].equal
                    self.base = size(vol)
                    mode = "rebuild"
                elif self.session % 20 == 0:
                    trimmed, vol = self._trim(eligible)
                    for c, q in trimmed.items():
                        targets[c] = min(q, targets.get(c, q))
                    mode = "reduce_only"
            else:
                level = plan.level if self.key == "T" else 0.5 if self.key == "K" else 1.0
                if plan.reselect or (self.key == "T" and level != self.level):
                    self.remaining = tuple(c for c in plan.basket if c in eligible)
                    self.base = plan.base
                    self.level = level
                    mode = "rebuild" if plan.reselect else "switch"
        if mode in ("rebuild", "switch"):
            self.reasons = {}
            targets = self._targets()
        if eligible is not None and self.key != "B":
            for c in self.held.keys() - eligible:
                targets[c] = 0
                self.reasons[c] = "forced_exit"
                if mode == "hold":
                    mode = "forced_exit"
        if targets or self.ceilings or mode != "hold":
            self._trade(targets)
        if self.track:
            self.details = {
                "mode": mode,
                "decision": str(plan.signal.day) if plan and plan.signal.valid else None,
                "level": self.level,
                "base": self.base,
                "basket": list(self.remaining),
                "target": self.base * self.level * len(self.remaining) / self.slots
                if self.key != "L" or mode == "rebuild"
                else None,
                "forecast": vol,
                "orders": self.orders,
                "targets": targets,
            }
            if mode != "hold":
                self.checks.append({"day": str(self.day), **self.details})
