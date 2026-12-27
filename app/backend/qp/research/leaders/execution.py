"""Cash in integer fen, price ticks in mills. Opening-auction limits use the previous close."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from qp.research.industry import BY_CODE

from .tape import Distribution, Tape


def value(qty: int, price: int) -> int:
    return (qty * price + 5) // 10


def money(amount: Decimal) -> int:
    return int((amount * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def per(amount: int, numerator: int, denominator: int = 100_000) -> int:
    return (amount * numerator + denominator // 2) // denominator


@dataclass(frozen=True, slots=True)
class Fees:
    commission: int
    transfer: int
    stamp: int
    slippage: int

    def total(self) -> int:
        return self.commission + self.transfer + self.stamp + self.slippage


def charges(day: str, stock: bool, sell: bool, amount: int, double: bool, adverse: bool) -> Fees:
    if amount <= 0:
        raise ValueError("nonpositive trade")
    factor = 2 if double else 1
    return Fees(
        max(500 * factor, per(amount, 30 * factor)),
        per(amount, 1 if day >= "2022-04-29" else 2) if stock else 0,
        per(amount, 50 if day >= "2023-08-28" else 100) if stock and sell else 0,
        per(amount, (100 if stock else 50) * factor + 100 * int(adverse)),
    )


def quantity(day: str, stock: bool, budget: int, limit: int, double: bool, adverse: bool, half: bool) -> int:
    if limit <= 0 or budget < 0:
        raise ValueError("invalid order budget")
    lots = budget // value(100, limit)
    while lots:
        amount = value(lots * 100, limit)
        if amount + charges(day, stock, False, amount, double, adverse).total() <= budget:
            break
        lots -= 1
    return ((lots // 2) if half else lots) * 100


def collar(previous: int, sell: bool, stock: bool) -> int:
    tick = 10 if stock else 1
    if previous <= 0 or previous % tick:
        raise ValueError("invalid previous tick")
    return ((previous * 96 + 100 * tick - 1) // (100 * tick) if sell else previous * 104 // (100 * tick)) * tick


def refusal(tape: Tape, i: int, c: str, sell: bool, limit: int) -> str:
    if (i, c) in tape.actions:
        return "ex_date"
    if not limit:
        return "no_reference"
    quote = tape.quote(i, c)
    if quote is None:
        return "no_open"
    if quote.opening < limit if sell else quote.opening > limit:
        return "outside_limit"
    return ""


@dataclass(slots=True)
class Lot:
    event: str
    group: str
    code: str
    entered: int
    due: int
    qty: int
    mark: int
    cost: int
    fees: int
    gross_cash: int = 0
    withheld: int = 0
    missing: int = 0
    discrepancies: int = 0

    def invested(self) -> int:
        return value(self.qty, self.mark)

    def ex(self, action: Distribution) -> tuple[int, int]:
        if not action.known:
            raise ValueError("unverified distribution")
        original = self.qty
        cash = money(action.cash * original)
        tax = money((action.cash + action.bonus) * original * Decimal("0.20")) if self.code not in BY_CODE else 0
        self.gross_cash += cash
        self.withheld += tax
        self.qty = int(original * (1 + action.bonus + action.capital))
        if self.qty < 1:
            raise ValueError("invalid share conversion")
        return cash, tax
