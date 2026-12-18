"""Canonical return convention shared by kernel outcomes and research validation.

Definitions (``RETURN_CONVENTION_VERSION``):

* ``gross_return`` = exit close / entry open - 1 (asset price return, no costs).
* ``net_return`` = final account equity / initial notional - 1.  The account starts
  with ``notional`` cash, buys the largest whole-lot position whose buy amount plus
  actual commission (both the minimum-fee and proportional-fee constraints) fits in
  cash at ``entry_open * (1 + slippage)``, keeps unspent cash, and sells at
  ``exit_close * (1 - slippage)`` minus commission and any stamp duty.  Unspent cash
  is part of final equity, so the return is an account return on the fixed notional.
* ``benchmark_return`` = the same round-trip calculation applied to the benchmark's
  entry open and exit close with the same notional, lot size, commission, minimum
  commission, slippage and stamp-duty parameters.  If the benchmark cannot fund one
  lot it is ``None`` and ``excess_return`` is ``None``.
* ``excess_return`` = ``net_return - benchmark_return`` (both net of the same costs).

The explicit six-metric output contract (``return_metrics``) names both excess
comparisons unambiguously:

* ``gross_return`` — asset price return without costs;
* ``net_return`` — account equity return after costs on the initial notional;
* ``benchmark_gross_return`` — benchmark price return without costs;
* ``benchmark_net_return`` — benchmark return under the same costs and lot rules;
* ``excess_vs_gross_benchmark`` — ``net_return - benchmark_gross_return``;
* ``excess_vs_net_benchmark`` — ``net_return - benchmark_net_return``.

For backward compatibility ``benchmark_return`` aliases ``benchmark_net_return``
and ``excess_return`` aliases ``excess_vs_net_benchmark``.

``LEGACY_RETURN_CONVENTION`` marks rows written before this convention: net return
on deployed cash and benchmark gross return.  Legacy rows are kept immutable and are
not silently recomputed by the default reconciliation path.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal

RETURN_CONVENTION_VERSION = "equity_net_same_cost_v1"
LEGACY_RETURN_CONVENTION = "legacy_deployed_gross_benchmark_v0"
DEFAULT_LOT_SIZE = 100


@dataclass(frozen=True)
class ReturnLedger:
    """Exact cost and cash ledger for one round trip."""

    convention: str
    entry_open: float
    exit_close: float
    entry_fill: float
    exit_fill: float
    shares: int
    buy_amount: float
    buy_fee: float
    cash_after_buy: float
    sell_amount: float
    sell_fee: float
    final_equity: float
    gross_return: float
    gross_return_on_notional: float
    invested_fraction: float
    fees_return: float
    slippage_return: float
    net_return: float


@dataclass(frozen=True)
class BenchmarkReturn:
    """Canonical benchmark return pair (gross diagnostic and net comparison)."""

    gross_return: float | None
    net_return: float | None
    ledger: ReturnLedger | None


def compute_ledger(
    entry_open: float,
    exit_close: float,
    *,
    notional: float,
    lot_size: int = DEFAULT_LOT_SIZE,
    commission_rate: float = 0.0003,
    min_commission: float = 5.0,
    slippage_rate: float = 0.0005,
    stamp_duty_rate: float = 0.0,
) -> ReturnLedger | None:
    """Return the funded whole-lot round-trip ledger, or None if one lot is unaffordable."""

    if (
        not all(
            isinstance(value, (int, float)) and math.isfinite(float(value))
            for value in (
                entry_open,
                exit_close,
                notional,
                commission_rate,
                min_commission,
                slippage_rate,
                stamp_duty_rate,
            )
        )
        or entry_open <= 0
        or exit_close <= 0
        or notional <= 0
        or commission_rate < 0
        or min_commission < 0
        or slippage_rate < 0
        or stamp_duty_rate < 0
        or not isinstance(lot_size, int)
        or lot_size <= 0
    ):
        return None

    entry_fill = float(entry_open) * (1.0 + float(slippage_rate))
    if not (0 < entry_fill < math.inf) or notional / entry_fill > 2**53:
        return None

    capital = Decimal(str(notional))
    min_fee = Decimal(str(min_commission))
    lot_cost = Decimal(str(entry_open)) * (1 + Decimal(str(slippage_rate))) * Decimal(lot_size)
    if lot_cost <= 0:
        return None
    commission_factor = Decimal(1) + Decimal(str(commission_rate))
    lots = min((capital - min_fee) // lot_cost, capital // (lot_cost * commission_factor))
    if lots < 1:
        return None
    shares = int(lots) * lot_size

    buy_amount = entry_fill * shares
    buy_fee = max(float(min_commission), buy_amount * float(commission_rate))
    cash_raw = float(notional) - buy_amount - buy_fee
    cash_after_buy = max(0.0, cash_raw)

    exit_fill = float(exit_close) * (1.0 - float(slippage_rate))
    sell_amount = shares * exit_fill
    sell_fee = max(float(min_commission), sell_amount * float(commission_rate)) + sell_amount * float(stamp_duty_rate)
    if not all(math.isfinite(value) for value in (buy_amount, buy_fee, sell_amount, sell_fee, exit_fill)):
        raise ValueError("non-finite sale proceeds")
    final_equity = cash_after_buy + sell_amount - sell_fee
    gross_return = float(exit_close) / float(entry_open) - 1.0
    net_return = final_equity / float(notional) - 1.0
    gross_return_on_notional = shares * (float(exit_close) - float(entry_open)) / float(notional)
    invested_fraction = buy_amount / float(notional)
    fees_return = (buy_fee + sell_fee) / float(notional)
    slippage_return = (
        shares * float(entry_open) * float(slippage_rate) + shares * float(exit_close) * float(slippage_rate)
    ) / float(notional)
    return ReturnLedger(
        convention=RETURN_CONVENTION_VERSION,
        entry_open=float(entry_open),
        exit_close=float(exit_close),
        entry_fill=entry_fill,
        exit_fill=exit_fill,
        shares=shares,
        buy_amount=buy_amount,
        buy_fee=buy_fee,
        cash_after_buy=cash_after_buy,
        sell_amount=sell_amount,
        sell_fee=sell_fee,
        final_equity=final_equity,
        gross_return=gross_return,
        gross_return_on_notional=gross_return_on_notional,
        invested_fraction=invested_fraction,
        fees_return=fees_return,
        slippage_return=slippage_return,
        net_return=net_return,
    )


def compute_benchmark_return(
    entry_open: float | None,
    exit_close: float | None,
    *,
    notional: float,
    lot_size: int = DEFAULT_LOT_SIZE,
    commission_rate: float = 0.0003,
    min_commission: float = 5.0,
    slippage_rate: float = 0.0005,
    stamp_duty_rate: float = 0.0,
) -> BenchmarkReturn:
    """Return benchmark gross and same-cost net returns for the same window."""

    if (
        entry_open is None
        or exit_close is None
        or not all(
            isinstance(value, (int, float)) and math.isfinite(float(value)) for value in (entry_open, exit_close)
        )
        or entry_open <= 0
        or exit_close <= 0
    ):
        return BenchmarkReturn(None, None, None)
    gross = float(exit_close) / float(entry_open) - 1.0
    ledger = compute_ledger(
        float(entry_open),
        float(exit_close),
        notional=notional,
        lot_size=lot_size,
        commission_rate=commission_rate,
        min_commission=min_commission,
        slippage_rate=slippage_rate,
        stamp_duty_rate=stamp_duty_rate,
    )
    return BenchmarkReturn(gross, ledger.net_return if ledger is not None else None, ledger)


def compute_excess(net_return: float | None, benchmark_net_return: float | None) -> float | None:
    """Excess return is strategy net minus benchmark net, or None if either is missing."""

    if net_return is None or benchmark_net_return is None:
        return None
    return float(net_return) - float(benchmark_net_return)


def return_metrics(
    *,
    gross_return: float | None,
    net_return: float | None,
    benchmark_gross_return: float | None,
    benchmark_net_return: float | None,
) -> dict[str, float | None]:
    """Return the canonical six-metric contract with explicit benchmark naming."""

    return {
        "gross_return": None if gross_return is None else float(gross_return),
        "net_return": None if net_return is None else float(net_return),
        "benchmark_gross_return": None if benchmark_gross_return is None else float(benchmark_gross_return),
        "benchmark_net_return": None if benchmark_net_return is None else float(benchmark_net_return),
        "excess_vs_gross_benchmark": compute_excess(net_return, benchmark_gross_return),
        "excess_vs_net_benchmark": compute_excess(net_return, benchmark_net_return),
    }
