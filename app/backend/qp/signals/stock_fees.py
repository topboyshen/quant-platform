"""Translate the leaders study's integer-fen costs into shared ledger legs."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from qp.research.leaders.execution import charges, quantity, value

NOTIONAL = Decimal(30_000)
LIMIT = Decimal(90_000)


def rules() -> dict[str, Decimal]:
    return dict(
        notional=NOTIONAL,
        limit=LIMIT,
        transfer_rate=Decimal("0.00001"),
        stamp_duty_rate=Decimal("0.0005"),
        slippage_rate=Decimal("0.001"),
    )


def valid_price(price: Any) -> bool:
    """Only accept raw cent ticks, never a fractional adjusted price."""
    return (
        isinstance(price, Decimal)
        and price.is_finite()
        and Decimal("0.01") <= price < 1_000_000
        and price == price.quantize(Decimal("0.01"))
    )


def leg(day: dt.date, price: Decimal, shares: int, *, sale: bool) -> dict[str, Any]:
    if not valid_price(price) or shares <= 0 or shares % 100:
        raise ValueError("invalid stock price or quantity")
    gross = value(shares, int(price * 1000))
    cost = charges(day.isoformat(), True, sale, gross, False, False)
    # The research convention rounds each cost to fen on the un-slipped
    # turnover. Include slippage in the cash amount exactly once.
    slip = Decimal(cost.slippage) / 100
    amount = Decimal(gross) / 100 + (-slip if sale else slip)
    commission = Decimal(cost.commission) / 100
    transfer = Decimal(cost.transfer) / 100
    stamp = Decimal(cost.stamp) / 100
    return dict(
        price=price,
        shares=shares,
        amount=amount,
        fill=amount / shares,
        slippage=slip,
        commission=commission,
        transfer=transfer,
        stamp=stamp,
        fee=commission + transfer + stamp,
    )


def purchase(day: dt.date, price: Decimal) -> dict[str, Any] | None:
    if not valid_price(price):
        raise ValueError("invalid stock opening price")
    shares = quantity(day.isoformat(), True, int(NOTIONAL * 100), int(price * 1000), False, False, False)
    return leg(day, price, shares, sale=False) if shares else None
