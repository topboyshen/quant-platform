"""Cash-only monthly simulation. No external account access or order submission."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from .market import Date, Market

INITIAL = 300_000.0
MONTHLY = 30_000.0
LOT = 100
INTERVAL = {"c13": 20, "ew20": 20, "ew60": 60}


@dataclass(frozen=True)
class Scenario:
    strategy: str
    cost: int
    withdraw: bool
    basis: str = "raw"

    def __post_init__(self) -> None:
        if (
            self.strategy not in INTERVAL
            or type(self.cost) is not int
            or self.cost not in (1, 2)
            or type(self.withdraw) is not bool
            or self.basis not in ("raw", "legacy")
        ):
            raise ValueError("invalid account scenario")


@dataclass
class Drawdown:
    high: float = INITIAL
    maximum: float = 0.0
    amount: float = 0.0
    peak: str = "initial"
    start: str = ""
    trough: str = ""

    def mark(self, day: Date, value: float) -> None:
        if value > self.high:
            self.high, self.peak = value, str(day)
        fraction = 1 - value / self.high
        if fraction > self.maximum:
            self.maximum, self.amount = fraction, self.high - value
            self.start, self.trough = self.peak, str(day)


@dataclass
class Month:
    start: float
    deposit: float = 0
    paid: float = 0
    commission: float = 0
    slippage: float = 0
    dividend: float = 0
    rounding: float = 0
    changes: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    events: list[dict[str, Any]] = field(default_factory=list)
    issues: list[dict[str, str]] = field(default_factory=list)


class Account:
    def __init__(self, market: Market, scenario: Scenario):
        self.market, self.rule = market, scenario
        self.cash = INITIAL
        self.reserved = self.pending = self.receivable = 0.0
        self.held: dict[str, int] = {}
        self.last: dict[str, float] = {}
        self.slip = 0.0005 * scenario.cost
        self.fee = 0.0003 * scenario.cost
        self.minimum = 5.0 * scenario.cost
        self.buy_extra = self.sell_extra = 0.0
        self.assets = Drawdown()
        self.strategy = Drawdown()
        self.index = self.balance = INITIAL
        self.session = self.current_index = 0
        self.month = Month(INITIAL)
        self.conversions: set[str] = set()
        self.next_index: int | None = None

    def issue(self, code: str, kind: str) -> None:
        detail = {"day": str(self.day), "code": code, "kind": kind}
        if kind in ("rebalance_unfilled", "withdraw_unfilled"):
            bar = self.market.bars[self.day].get(code)
            detail["reason"] = (
                "missing"
                if bar is None
                else "conversion"
                if code in self.conversions
                else "halted"
                if not bar.volume
                else "one_price"
                if bar.locked
                else "fee_exceeds_value"
            )
        self.month.issues.append(detail)

    def event(self, kind: str, **values: Any) -> None:
        self.month.events.append({"day": str(self.day), "kind": kind, **values})

    def _price(self, code: str, close: bool = False) -> float:
        bar = self.market.bars[self.day].get(code)
        if bar is None or (not close and code in self.conversions):
            return self.last[code]
        if self.rule.basis == "legacy":
            return bar.adjusted_close if close else bar.adjusted_open
        return bar.close if close else bar.opening

    def _mark(self, close: bool = False) -> float:
        value = self.cash + self.receivable
        for code, n in self.held.items():
            value += n * self._price(code, close)
        return value

    def _tradable(self, code: str) -> bool:
        quote = self.market.bars[self.day].get(code)
        if quote is None or quote.volume <= 0 or code in self.conversions:
            return False
        return self.rule.basis == "legacy" or not quote.locked

    def _proceeds(self, code: str, qty: int) -> float:
        amount = qty * (self._price(code) * (1 - self.slip))
        return amount - self._charge(amount, False) if qty else 0.0

    def _charge(self, amount: float, buy: bool) -> float:
        return max(amount * self.fee, self.minimum) + amount * (self.buy_extra if buy else self.sell_extra)

    def _fill(self, code: str, delta: int, reason: str) -> None:
        """The only path that changes trade cash. Fees are embedded, never charged again."""
        before = self.held.get(code, 0)
        if not delta or before + delta < 0 or (delta % LOT and delta != -before) or not self._tradable(code):
            raise ValueError("invalid fill quantity or price")
        reference = self._price(code)
        price = reference * (1 + self.slip if delta > 0 else 1 - self.slip)
        amount = abs(delta) * price
        fee = self._charge(amount, delta > 0)
        slip = abs(price - reference) * abs(delta)
        movement = -amount - fee if delta > 0 else amount - fee
        previous = self.cash
        self.cash = round(previous + movement, 4)
        if self.cash < self.reserved - 1e-7:
            raise ValueError("cash overdraft")
        if delta < 0 and self.rule.basis == "raw":
            self.pending += movement
        if before + delta:
            self.held[code] = before + delta
        else:
            self.held.pop(code)
        self.month.commission += fee
        self.month.slippage += slip
        self.month.rounding += self.cash - previous - movement
        self.month.changes[code] -= delta * reference
        self.event(
            "buy" if delta > 0 else "sell",
            code=code,
            qty=abs(delta),
            price=round(price, 8),
            fee=round(fee, 4),
            slippage=round(slip, 4),
            purpose=reason,
            cash=self.cash,
        )

    def _fund(self) -> None:
        """Proportional lot sales. Reserve only cash actually raised, never an IOU."""
        if self.cash < MONTHLY:
            positions = {}
            for c in sorted(self.held):
                if self._tradable(c) and self._proceeds(c, self.held[c]) > 0:
                    positions[c] = self.held[c]
                else:
                    self.issue(c, "withdraw_unfilled")
            capacity = math.fsum(self._proceeds(c, q) for c, q in positions.items())
            if capacity > 0:
                fraction = min(1.0, (MONTHLY - self.cash) / capacity)
                sell = {c: min(n, LOT * math.ceil(n * fraction / LOT)) for c, n in positions.items()}
                while self.cash + math.fsum(self._proceeds(c, q) for c, q in sell.items()) < MONTHLY + 0.01:
                    rest = [c for c, n in positions.items() if n > sell[c]]
                    if not rest:
                        break
                    largest = max(rest, key=lambda c: ((positions[c] - sell[c]) * self._price(c) * (1 - self.slip), c))
                    sell[largest] = min(positions[largest], sell[largest] + LOT)
                for c, q in sell.items():
                    if q:
                        self._fill(c, -q, "withdrawal")
        self.reserved = min(MONTHLY, self.cash)

    def _target_fraction(self) -> float:
        """Fraction of unreserved capital before costs. The original account stays fully invested."""
        return 1.0

    def _rebalance_due(self) -> bool:
        return self.session % INTERVAL[self.rule.strategy] == 0

    def _rebalance(self) -> None:
        signal, ranked = self.market.signals[self.day]
        if (
            signal >= self.day
            or (self.current_index and signal != self.market.sessions[self.current_index - 1])
            or len(ranked) < 8
            or any(c not in self.market.names for c in ranked)
            or len(ranked) != len(set(ranked))
        ):
            raise ValueError("invalid signal date or membership")
        target = ranked[:8] if self.rule.strategy == "c13" else ranked
        desired = self._desired(target)
        self.event("rebalance", signal=str(signal), targets=target)
        self._execute(desired)

    def _desired(self, target: list[str]) -> dict[str, int]:
        codes = sorted(set(target) | self.held.keys())
        # Unpaid dividends cannot finance orders. A withdrawal reserve is never reinvested.
        value = max(0.0, self._mark() - self.reserved - self.receivable)
        fraction = self._target_fraction()
        if not 0 <= fraction <= 1:
            raise ValueError("invalid target exposure")
        budget = value * fraction * (1 - 2 * (self.fee + self.slip))
        desired = {}
        for c in codes:
            if not self._tradable(c):
                self.issue(c, "rebalance_unfilled")
                continue
            qty = 0
            if c in target:
                qty = math.floor(budget * (1 / len(target)) / (self._price(c) * (1 + self.slip)) / LOT) * LOT
                if not qty:
                    self.issue(c, "below_lot")
            held = self.held.get(c, 0)
            # Conversion odd lots can be sold on exit. Otherwise trade full lots
            # toward the target and leave the residual in the account.
            if qty and held % LOT:
                qty = held + math.trunc((qty - held) / LOT) * LOT
            desired[c] = qty
        return desired

    def _execute(self, desired: dict[str, int]) -> None:
        for c, q in desired.items():
            owned = self.held.get(c, 0)
            if q < owned:
                if self._proceeds(c, owned - q) <= 0:
                    self.issue(c, "below_lot")
                else:
                    self._fill(c, q - owned, "rebalance")
        for c, q in desired.items():
            delta = q - self.held.get(c, 0)
            if delta <= 0:
                continue
            price = self._price(c) * (1 + self.slip)
            allowed = (
                math.floor(
                    max(0.0, self.cash - self.reserved - self.minimum) / (price * (1 + self.fee + self.buy_extra)) / LOT
                )
                * LOT
            )
            if allowed < delta:
                self.issue(c, "cash_limited")
            if allowed > 0:
                self._fill(c, min(delta, allowed), "rebalance")

    def _actions(self, original: dict[str, int]) -> None:
        if self.rule.basis == "legacy":
            return
        for action in self.market.actions.get(self.day, []):
            code = action.code
            qty = original.get(code, 0)
            if not qty:
                continue
            if action.kind == "dividend":
                amount = round(action.value * qty, 4)
                self.receivable += amount
                self.month.dividend += amount
                self.month.changes[code] += amount
                self.event("receivable", code=code, qty=qty, amount=amount, confidence=action.confidence)
                self.issue(code, "dividend_pending")
            elif action.kind == "split_or_conversion":
                converted = math.floor(qty * action.value)
                if not converted or code not in self.market.bars[self.day]:
                    raise ValueError("split without a valid post-conversion mark")
                self.held[code] = converted
                self.event(
                    "conversion", code=code, qty=qty, after=converted, ratio=action.value, confidence=action.confidence
                )
                self.issue(code, "conversion_estimated")
            else:
                raise ValueError("unknown action")

    def _flow(self, amount: float) -> None:
        # Split the time-weighted return at each external flow. Withdrawing principal
        # must never be classified as a trading loss, even on the last invested day.
        before = self._mark()
        if self.balance > 0:
            self.index *= before / self.balance
        self.cash = round(self.cash + amount, 4)
        self.balance = self._mark()
        if self.cash < 0:
            raise ValueError("unfunded withdrawal")
        self.event("deposit" if amount > 0 else "withdrawal", amount=abs(amount), cash=self.cash)

    def _open(self, day: Date, deposit: float, fund: bool) -> None:
        self.day = day
        self.pending = 0
        # A split ratio in this archive is inferred from the ex-day close. It
        # cannot change any order size at the open. Freeze the old mark and
        # block that instrument until recalculating shares at the close.
        self.original = self.held.copy()
        self.conversions = {
            a.code
            for a in self.market.actions.get(day, [])
            if a.kind == "split_or_conversion" and self.rule.basis == "raw"
        }
        if deposit:
            if not math.isfinite(deposit) or deposit < 0 or round(deposit, 2) != deposit:
                raise ValueError("invalid deposit")
            self._flow(deposit)
            self.month.deposit += deposit
        if fund:
            self._fund()

    def _close(self, payment: float | None) -> None:
        day = self.day
        if payment is not None:
            self.month.paid = payment
            self.reserved = 0.0
            if self.month.paid:
                self._flow(-self.month.paid)
        if self._rebalance_due() and (self.cash > self.reserved or self.held):
            self._rebalance()
        self._actions(self.original)
        for code in self.held:
            if code not in self.market.bars[day]:
                self.issue(code, "stale_close")
            self.last[code] = self._price(code, True)
        nav = self._mark(True)
        if self.balance > 0:
            self.index *= nav / self.balance
        self.balance = nav
        self.assets.mark(day, nav)
        self.strategy.mark(day, self.index)
        self.session += 1
        self.current_index += 1

    def run_month(self, days: list[Date], deposits: dict[Date, float], *, complete: bool = True) -> dict[str, Any]:
        return post_month([self], days, deposits, complete=complete)[0]

    def _statement(self, days: list[Date], complete: bool) -> dict[str, Any]:
        self.next_index = self.current_index
        m = self.month
        withdraw = complete and self.rule.withdraw
        for c, n in self.held.items():
            m.changes[c] += n * self.last[c]
        net = self.balance - m.start - m.deposit + m.paid
        costs = m.commission + m.slippage
        if abs(net - (math.fsum(m.changes.values()) - costs + m.rounding)) > 0.0001:
            raise ValueError("unreconciled monthly P&L")
        return {
            "month": str(days[-1])[:7],
            "through": str(days[-1]),
            "complete": complete,
            "opening": round(m.start, 4),
            "ending": round(self.balance, 4),
            "deposit": round(m.deposit, 4),
            "paid": m.paid,
            "gap": round((MONTHLY if withdraw else 0) - m.paid, 4),
            "cash": self.cash,
            "available": round(max(0, self.cash - self.pending), 4),
            "invested": round(self.balance - self.cash - self.receivable, 4),
            "receivable": round(self.receivable, 4),
            "dividend": round(m.dividend, 4),
            "gross_ex_dividend": round(math.fsum(m.changes.values()) - m.dividend, 6),
            "net": round(net, 4),
            "commission": round(m.commission, 4),
            "slippage": round(m.slippage, 4),
            "rounding": round(m.rounding, 6),
            "drawdown": round(self.strategy.maximum, 9),
            "drawdown_amount": round(self.strategy.amount, 4),
            "drawdown_from": self.strategy.start,
            "drawdown_to": self.strategy.trough,
            "asset_drawdown": round(self.assets.maximum, 9),
            "asset_drop": round(self.assets.amount, 4),
            "asset_from": self.assets.start,
            "asset_to": self.assets.trough,
            "unit": round(self.index / INITIAL, 10),
            "issues": m.issues,
            "events": m.events,
            "positions": {c: [q, self.last[c]] for c, q in self.held.items()},
            "attribution": {c: round(v, 6) for c, v in sorted(m.changes.items())},
        }


def post_month(
    accounts: list[Account], days: list[Date], deposits: dict[Date, float], *, complete: bool
) -> list[dict[str, Any]]:
    """Post one account independently or multiple accounts with equal external flows.

    Each book first raises its target. Only at payment time is the common
    transfer capped by the least funded book. No future balance is consulted.
    """
    if not accounts or len(set(accounts)) != len(accounts):
        raise ValueError("empty or repeated account group")
    market, rule = accounts[0].market, accounts[0].rule
    if not days or days != sorted(set(days)) or str(days[0])[:7] != str(days[-1])[:7]:
        raise ValueError("misordered statement dates")
    month = str(days[0])[:7]
    begin = market.sessions.index(days[0])
    stop = begin + len(days)
    if (
        days != market.sessions[begin:stop]
        or (begin and str(market.sessions[begin - 1])[:7] == month)
        or (stop < len(market.sessions) and str(market.sessions[stop])[:7] == month)
        or complete != (month in market.complete_months)
    ):
        raise ValueError("partial or off-calendar statement")
    withdraw = complete and rule.withdraw
    reserve_day = -2 if rule.basis == "raw" else -1
    if withdraw and len(days) < abs(reserve_day):
        raise ValueError("no settlement session")
    for a in accounts:
        if (
            a.market is not market
            or a.rule.withdraw != rule.withdraw
            or a.rule.cost != rule.cost
            or a.rule.basis != rule.basis
            or a.next_index not in (None, begin)
        ):
            raise ValueError("incompatible or repeated statement")
        a.current_index = begin
        a.month = Month(a.balance)
        for code, qty in a.held.items():
            a.month.changes[code] -= qty * a.last[code]
    for day in days:
        for a in accounts:
            a._open(day, deposits.get(day, 0), withdraw and day == days[reserve_day])
        # Sale cash from a previous session has settled by today's open.
        payment = min(MONTHLY, *(a.cash for a in accounts)) if withdraw and day == days[-1] else None
        for a in accounts:
            a._close(payment)
    return [a._statement(days, complete) for a in accounts]
