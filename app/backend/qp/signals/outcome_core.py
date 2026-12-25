"""M4.4 forward-only outcome collection (SHADOW).

For every persisted target decision this module records horizons 1/3/5/10/20 trading
days later. The execution model follows the legacy ``SwingOutcomeEvaluator``.

* the entry session is the first trading session after the decision date and the
  entry price is that session's open plus slippage;
* the exit price is the horizon session's close minus slippage;
* benchmark 510300 uses the same entry open / exit close convention;
* commission is 0.03% (minimum 5 CNY), slippage 0.05%, stamp duty 0 for ETFs;
* a missing entry/exit bar or an unexecutable limit-up gap is recorded as
  ``unfilled`` with a reason - never as a zero return;
* a missing or rejected previous session's close for a multi-day exit leaves
  the horizon pending. An earlier quote cannot establish a limit-down exit;
* a stored ``reference_close`` that does not quantize to the same price as the
  valid same-symbol decision-day close is not a fill: the horizon is
  ``uncertain`` with reason ``price_basis_conflict`` and a null net return.
  The comparison quantum follows the stored reference: a reference that is
  exactly a cent value came from a feed that publishes the latest adjusted
  session at 0.01 and is compared at 0.01; a stored reference with non-zero
  sub-cent digits is compared at 0.0001. An overnight open gap is not that
  check. If that
  decision-day bar is absent or not valid OHLC, the close comparison is
  skipped — an earlier bar is not a substitute.

``evaluate_pending`` and ``reconcile_recorded`` skip and do not write when the
``qp`` calendar is missing or unusable.  Only ``evaluate_decision`` still follows
benchmark dates, and only when the caller passes ``sessions=None``; that legacy
shift is unchanged.  When a session list is supplied, benchmark bars only supply
prices: a missing or invalid benchmark bar is a data gap and does not move the
window.

OHLC validity is shared with the fetch path (``qp.market.kline.bar_invalid_reason``):
rows where high < low or open/close fall outside [low, high] are rejected and the
reason is carried into the outcome status instead of being used for a return.

Rows are append-only: ``(decision_id, horizon_sessions)`` is unique and re-runs only
fill horizons that are still missing.  Multiple horizons of one decision are one trade
observed at several holding periods, never several trades.  Corrections to rows that
were already written are appended to the record chain by ``reconcile_recorded``; the
``decision_outcome`` row itself is never rewritten.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from qp.market.kline import DailyBar, bar_invalid_reason
from qp.signals.return_convention import (
    DEFAULT_LOT_SIZE,
    RETURN_CONVENTION_VERSION,
    compute_benchmark_return,
    compute_excess,
    compute_ledger,
    return_metrics,
)

HORIZONS: tuple[int, ...] = (1, 3, 5, 10, 20)
DEFAULT_BENCHMARK = "510300"
DEFAULT_HISTORY_DAYS = 420
WINDOW_CALENDAR = "calendar"
WINDOW_BENCHMARK = "benchmark_bars"
DETAIL_LIMIT = 100


@dataclass(frozen=True)
class OutcomeSettings:
    benchmark_code: str = DEFAULT_BENCHMARK
    notional: float = 100_000.0
    commission_rate: float = 0.0003
    min_commission: float = 5.0
    slippage_rate: float = 0.0005
    stamp_duty_rate: float = 0.0  # ETF default: stamp duty exempt
    limit_up_unfilled_ratio: float = 0.095
    limit_down_unfilled_ratio: float = 0.095
    one_tick_range_ratio: float = 0.002
    lot_size: int = DEFAULT_LOT_SIZE


# Stored ``target_decision.reference_close`` is Numeric(18, 4). On the fill path
# it is compared with the valid same-symbol decision-day close from the series
# passed to ``evaluate_decision``. Not the entry open, not a future bar, not an
# earlier bar, and not the benchmark close. An ordinary overnight gap can still fill.
#
# ``qp.signals.eod.evaluate_target`` stores ``last.close`` and, for a normal
# executable decision, requires ``last.date == decision_date``. The stored
# reference is therefore that decision-day close. Outcome bars that omit the
# decision day must not be compared with an earlier close: a normal cross-day
# move would look like a basis conflict. No valid same-day bar means this
# comparison is skipped. Other missing-bar and benchmark-gap handling is unchanged.
#
# Validity is ``bar_invalid_reason``, applied here so a direct ``evaluate_decision``
# caller cannot supply an incoherent OHLC row as the reference close. The last
# valid decision-day row wins if the series repeats that date.
#
# Rounding boundary: both prices are converted with ``Decimal(str(value))`` and
# quantized half-up (away from zero) to 0.0001. They match only when those
# stored units are equal. A remainder of 0.00004 rounds back to the lower unit
# and matches; a remainder of exactly 0.00005 rounds away and conflicts with
# the lower stored price. Example: reference 1.0800 matches close 1.08004 and
# conflicts with close 1.08005.
#
# Source quantization: Tencent's qfq daily feed publishes the latest adjusted
# session rounded to cents. It returns the current session as ``2.89`` and
# republishes it as ``2.891`` once a newer session exists (verified 2026-12-14).
# A stored reference that is exactly a cent value is therefore compared at 0.01,
# not at 0.0001. The same 0.01 half-up boundary applies: 2.8900 matches
# 2.887-2.892 but conflicts with 2.896. A stored reference with non-zero
# sub-cent digits keeps the exact 0.0001 comparison above. The rule keys off the
# stored value, not a source name; Eastmoney cannot be checked from nnG8 (KL-001).
#
# Explicit labels are compared only when both are passed into ``evaluate_decision``.
# ``unknown``, ``uncertain`` and ``not_provided`` are not explicit and do not
# contradict ``raw``. Callers pass the decision reference and fetched series
# separately. No label is inferred from a source name or an open gap.
REFERENCE_CLOSE_QUANTUM = Decimal("0.0001")
SOURCE_PRICE_QUANTUM = Decimal("0.01")
PRICE_BASIS_CONFLICT_REASON = "price_basis_conflict"
_NON_EXPLICIT_PRICE_BASIS = frozenset({"unknown", "uncertain", "not_provided"})


def _as_date(value: Any) -> dt.date:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value)[:10])


def normalise_bars(bars: Iterable[DailyBar], *, as_of: dt.date, rejected: list[dict] | None = None) -> list[DailyBar]:
    """Keep observable, coherent bars, unique by date (last wins), ascending.

    ``rejected`` receives ``{date, reason}`` for every row dropped by the shared
    OHLC check; callers add the symbol and source when they report the gap.
    """
    seen: dict[dt.date, DailyBar] = {}
    for bar in bars:
        if bar.date > as_of:
            continue
        reason = bar_invalid_reason(bar)
        if reason is not None:
            if rejected is not None:
                rejected.append({"date": bar.date.isoformat(), "reason": reason})
            continue
        seen[bar.date] = bar
    return [seen[day] for day in sorted(seen)]


def _unfilled(
    decision: dict[str, Any],
    *,
    horizon: int,
    as_of: dt.date,
    entry_date: dt.date,
    reason: str,
    settings: OutcomeSettings,
) -> dict[str, Any]:
    return {
        "decision_id": decision["decision_id"],
        "horizon_sessions": horizon,
        "evaluation_as_of": as_of,
        "entry_date": entry_date,
        "exit_date": None,
        "entry_price": None,
        "exit_price": None,
        "gross_return": None,
        "net_return": None,
        "benchmark_return": None,
        "excess_return": None,
        "fill_status": "unfilled",
        "fill_reason": reason,
        "details": {
            "evaluation_as_of": as_of.isoformat(),
            "benchmark_code": settings.benchmark_code,
            "fill_reason": reason,
        },
    }


def _uncertain(
    decision: dict[str, Any],
    *,
    horizon: int,
    as_of: dt.date,
    entry_bar: DailyBar,
    exit_date: dt.date,
    prior_close: float,
    reason: str,
    settings: OutcomeSettings,
) -> dict[str, Any]:
    entry_open = float(entry_bar.open)
    return {
        "decision_id": decision["decision_id"],
        "horizon_sessions": horizon,
        "evaluation_as_of": as_of,
        "entry_date": entry_bar.date,
        "exit_date": exit_date,
        "entry_price": entry_open,
        "exit_price": None,
        "gross_return": None,
        "net_return": None,
        "benchmark_return": None,
        "excess_return": None,
        "fill_status": "uncertain",
        "fill_reason": reason,
        "details": {
            "evaluation_as_of": as_of.isoformat(),
            "benchmark_code": settings.benchmark_code,
            "entry_open": entry_open,
            "prior_close": prior_close,
            "gap_return": entry_open / prior_close - 1,
            "day_range_ratio": (float(entry_bar.high) - float(entry_bar.low)) / entry_open,
            "queue_state": "uncertain",
            "daily_bar_cannot_confirm_fill": True,
            "price_basis": "uncertain",
            "fill_reason": reason,
        },
    }


def _pending_exit(
    decision: dict[str, Any],
    *,
    horizon: int,
    as_of: dt.date,
    entry_bar: DailyBar,
    exit_bar: DailyBar,
    benchmark_entry: DailyBar | None,
    benchmark_exit: DailyBar | None,
    prior_close: float,
    settings: OutcomeSettings,
) -> dict[str, Any]:
    entry_open = float(entry_bar.open)
    exit_close = float(exit_bar.close)
    entry_fill = entry_open * (1 + settings.slippage_rate)
    # Pending/unfilled rows do not carry a gross benchmark return under the canonical
    # convention; benchmark_return is a same-cost net comparison only for matured rows.
    benchmark_return = None
    return {
        "decision_id": decision["decision_id"],
        "horizon_sessions": horizon,
        "evaluation_as_of": as_of,
        "entry_date": entry_bar.date,
        "exit_date": exit_bar.date,
        "entry_price": entry_open,
        "exit_price": None,
        "gross_return": None,
        "net_return": None,
        "benchmark_return": benchmark_return,
        "excess_return": None,
        "fill_status": "unfilled",
        "fill_reason": "limit_down_no_executable_liquidity",
        "details": {
            "evaluation_as_of": as_of.isoformat(),
            "benchmark_code": settings.benchmark_code,
            "entry_open": entry_open,
            "entry_fill": entry_fill,
            "exit_close": exit_close,
            "exit_fill": None,
            "exit_state": "pending",
            "position_retained": True,
            "unrealized_return": exit_close / entry_fill - 1,
            "prior_close": prior_close,
            "price_basis": "uncertain",
            "fill_reason": "limit_down_no_executable_liquidity",
        },
    }


def _one_tick_limit_move(entry_bar: DailyBar, prior_close: float, settings: OutcomeSettings) -> bool:
    gap = float(entry_bar.open) / prior_close - 1
    day_range = (float(entry_bar.high) - float(entry_bar.low)) / float(entry_bar.open)
    return abs(gap) >= settings.limit_up_unfilled_ratio and day_range <= settings.one_tick_range_ratio


def _sealed_limit_down(exit_bar: DailyBar, previous_close: float, settings: OutcomeSettings) -> bool:
    sealed = float(exit_bar.high) <= float(exit_bar.low) * 1.000001
    return sealed and float(exit_bar.close) / previous_close - 1 <= -settings.limit_down_unfilled_ratio


def _filled(
    decision: dict[str, Any],
    *,
    code_bars: Sequence[DailyBar],
    entry_bar: DailyBar,
    exit_bar: DailyBar,
    benchmark_entry: DailyBar,
    benchmark_exit: DailyBar,
    prior_close: float,
    horizon: int,
    as_of: dt.date,
    settings: OutcomeSettings,
) -> dict[str, Any]:
    entry_open = float(entry_bar.open)
    exit_close = float(exit_bar.close)
    params = {
        "notional": settings.notional,
        "commission_rate": settings.commission_rate,
        "min_commission": settings.min_commission,
        "slippage_rate": settings.slippage_rate,
        "stamp_duty_rate": settings.stamp_duty_rate,
    }
    ledger = compute_ledger(entry_open, exit_close, lot_size=settings.lot_size, **params)
    if ledger is None:
        return _unfilled(
            decision,
            horizon=horizon,
            as_of=as_of,
            entry_date=entry_bar.date,
            reason="notional_below_one_board_lot",
            settings=settings,
        )
    entry_fill = ledger.entry_fill
    exit_fill = ledger.exit_fill
    shares = ledger.shares
    benchmark_result = compute_benchmark_return(
        float(benchmark_entry.open), float(benchmark_exit.close), lot_size=settings.lot_size, **params
    )
    benchmark_ledger = benchmark_result.ledger
    benchmark_return = benchmark_result.net_return
    gross_return = ledger.gross_return
    net_return = ledger.net_return
    excess_return = compute_excess(net_return, benchmark_return)
    metrics = return_metrics(
        gross_return=gross_return,
        net_return=net_return,
        benchmark_gross_return=benchmark_result.gross_return,
        benchmark_net_return=benchmark_return,
    )
    window = [bar for bar in code_bars if entry_bar.date <= bar.date <= exit_bar.date]
    mfe = max(float(bar.high) for bar in window) / entry_fill - 1
    mae = min(float(bar.low) for bar in window) / entry_fill - 1
    return {
        "decision_id": decision["decision_id"],
        "horizon_sessions": horizon,
        "evaluation_as_of": as_of,
        "entry_date": entry_bar.date,
        "exit_date": exit_bar.date,
        "entry_price": entry_open,
        "exit_price": exit_close,
        "gross_return": gross_return,
        "net_return": net_return,
        "benchmark_return": benchmark_return,
        "excess_return": excess_return,
        "fill_status": "filled",
        "fill_reason": "next_session_open",
        "return_convention": RETURN_CONVENTION_VERSION,
        "details": {
            "evaluation_as_of": as_of.isoformat(),
            "benchmark_code": settings.benchmark_code,
            "entry_open": entry_open,
            "entry_fill": entry_fill,
            "exit_close": exit_close,
            "exit_fill": exit_fill,
            "shares": shares,
            "buy_amount": ledger.buy_amount,
            "buy_fee": ledger.buy_fee,
            "sell_amount": ledger.sell_amount,
            "sell_fee": ledger.sell_fee,
            "cash_after_buy": ledger.cash_after_buy,
            "final_equity": ledger.final_equity,
            "gross_return_on_notional": ledger.gross_return_on_notional,
            "invested_fraction": ledger.invested_fraction,
            "fees_return": ledger.fees_return,
            "slippage_return": ledger.slippage_return,
            "return_convention": RETURN_CONVENTION_VERSION,
            **metrics,
            "benchmark_gross_return": benchmark_result.gross_return,
            "benchmark_entry_open": float(benchmark_entry.open),
            "benchmark_entry_fill": benchmark_ledger.entry_fill if benchmark_ledger is not None else None,
            "benchmark_exit_close": float(benchmark_exit.close),
            "benchmark_exit_fill": benchmark_ledger.exit_fill if benchmark_ledger is not None else None,
            "benchmark_shares": benchmark_ledger.shares if benchmark_ledger is not None else None,
            "prior_close": prior_close,
            "gap_return": entry_open / prior_close - 1,
            "mfe": mfe,
            "mae": mae,
            "price_basis": "raw" if decision.get("price_basis") == "raw" else "uncertain",
            "price_basis_source": decision.get("price_basis") or "not_provided",
            "fill_reason": "next_session_open",
        },
    }


def _window_dates(
    decision_date: dt.date,
    benchmark_bars: Sequence[DailyBar],
    as_of: dt.date,
    sessions: Sequence[dt.date] | None,
) -> list[dt.date]:
    source = sessions if sessions is not None else [bar.date for bar in benchmark_bars]
    return sorted({day for day in source if decision_date < day <= as_of})


def previous_exit_date(decision_date: dt.date, window: Sequence[dt.date], horizon: int) -> dt.date:
    """The session preceding the exit, using the same calendar as the horizon."""
    return window[horizon - 2] if horizon > 1 else decision_date


def _missing_bar_reason(
    day: dt.date,
    rejections: Mapping[dt.date, str] | None,
    *,
    default: str,
    prefix: str,
) -> str:
    reason = (rejections or {}).get(day)
    return f"{prefix}:{reason}" if reason else default


def _record_benchmark_gaps(
    decision: dict[str, Any],
    *,
    horizon: int,
    entry_date: dt.date,
    exit_date: dt.date,
    benchmark_by_date: Mapping[dt.date, DailyBar],
    benchmark_rejections: Mapping[dt.date, str] | None,
    data_gaps: list[dict[str, Any]] | None,
) -> bool:
    """Record missing benchmark bars for one horizon; return True when absent."""
    missing: dict[dt.date, list[str]] = {}
    for side, day in (("entry", entry_date), ("exit", exit_date)):
        if day not in benchmark_by_date:
            missing.setdefault(day, []).append(side)
    for day, sides in sorted(missing.items()):
        invalid = (benchmark_rejections or {}).get(day)
        gap: dict[str, Any] = {
            "decision_id": decision["decision_id"],
            "horizon": horizon,
            "date": day.isoformat(),
            "sides": sides,
            "reason": "benchmark_bar_invalid" if invalid else "benchmark_bar_missing",
        }
        if invalid:
            gap["invalid_reason"] = invalid
        if data_gaps is not None:
            data_gaps.append(gap)
    return bool(missing)


def _explicit_price_basis(value: Any) -> str | None:
    """Return a caller-supplied basis label, or None when the side did not give one.

    ``unknown``, ``uncertain`` and ``not_provided`` mean the basis was not
    established. They are not an explicit contradiction of ``raw`` or ``qfq``.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or text.casefold() in _NON_EXPLICIT_PRICE_BASIS:
        return None
    return text


def _quantize_reference_close(value: float) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not number.is_finite():
        return None
    return number.quantize(REFERENCE_CLOSE_QUANTUM, rounding=ROUND_HALF_UP)


def _close_comparison_quantum(reference_close: float) -> Decimal:
    """Quantum at which a stored reference is compared with the decision-day close.

    A reference exactly representable in cents is what a feed that quantizes the
    latest adjusted session to 0.01 stored (verified for Tencent qfq). It is only
    known to that precision, so comparing it at 0.0001 would turn the later 0.001
    republish of the same session into a false ``price_basis_conflict``.
    """
    number = _quantize_reference_close(reference_close)
    if number is None:
        return REFERENCE_CLOSE_QUANTUM
    if number == number.quantize(SOURCE_PRICE_QUANTUM, rounding=ROUND_HALF_UP):
        return SOURCE_PRICE_QUANTUM
    return REFERENCE_CLOSE_QUANTUM


def _decision_day_close(code_bars: Sequence[DailyBar], decision_date: dt.date) -> DailyBar | None:
    """Last valid same-symbol bar on the decision date, or None.

    Invalid OHLC is ignored even when the caller did not pre-filter the series.
    Bars before or after the decision date are not a substitute.
    """
    selected: DailyBar | None = None
    for bar in code_bars:
        if bar.date != decision_date or bar_invalid_reason(bar) is not None:
            continue
        selected = bar
    return selected


def decision_close_matches_reference(
    code_bars: Sequence[DailyBar],
    decision_date: dt.date,
    reference_close: float | None,
    *,
    reference_price_basis: str | None = None,
    code_price_basis: str | None = None,
) -> bool:
    """Require a matching same-day quote and, when known, its reference basis."""
    if reference_close is None:
        return False
    reference_basis = _explicit_price_basis(reference_price_basis)
    if reference_basis is not None:
        series_basis = _explicit_price_basis(code_price_basis)
        if series_basis is None or reference_basis.casefold() != series_basis.casefold():
            return False
    selected = _decision_day_close(code_bars, decision_date)
    if selected is None:
        return False
    reference = _quantize_reference_close(reference_close)
    compared = _quantize_reference_close(selected.close)
    if reference is None or compared is None or reference <= 0:
        return False
    quantum = _close_comparison_quantum(reference_close)
    return reference.quantize(quantum, rounding=ROUND_HALF_UP) == compared.quantize(quantum, rounding=ROUND_HALF_UP)


def _price_basis_conflict(
    decision: Mapping[str, Any],
    code_bars: Sequence[DailyBar],
    decision_date: dt.date,
    *,
    code_price_basis: str | None,
) -> dict[str, Any] | None:
    """Evidence that this entry must not be recorded as a confirmed fill.

    A close mismatch is ``reference_close_mismatch``. An explicit label mismatch
    is ``explicit_price_basis_mismatch`` and is raised only when both the
    decision payload and the entry series provide a non-empty ``price_basis``.
    """
    selected = _decision_day_close(code_bars, decision_date)
    kinds: list[str] = []
    evidence: dict[str, Any] = {
        "price_basis": "conflict",
        "price_basis_conflict": True,
        "quantum": str(REFERENCE_CLOSE_QUANTUM),
        "rounding": "ROUND_HALF_UP",
        "tolerance_rule": (
            "match iff both prices quantize half-up to the same Numeric(18, 4) unit; "
            "a remainder of 0.00004 matches the lower unit, exactly 0.00005 conflicts"
        ),
    }
    reference = decision.get("reference_close")
    if reference is not None and selected is not None:
        reference_value = float(reference)
        compared = float(selected.close)
        reference_q = _quantize_reference_close(reference_value)
        compared_q = _quantize_reference_close(compared)
        quantum = _close_comparison_quantum(reference_value)
        effective_rule = (
            "match iff both prices quantize half-up to the same 0.01 unit; the stored reference "
            "is a cent-quantized feed value, so a 0.001 republish of the same session does not conflict"
            if quantum == SOURCE_PRICE_QUANTUM
            else (
                "match iff both prices quantize half-up to the same Numeric(18, 4) unit; "
                "a remainder of 0.00004 matches the lower unit, exactly 0.00005 conflicts"
            )
        )
        evidence.update(
            {
                "reference_close": reference_value,
                "reference_close_q": None if reference_q is None else str(reference_q),
                "compared_close": compared,
                "compared_close_q": None if compared_q is None else str(compared_q),
                "reference_close_effective_q": (
                    None if reference_q is None else str(reference_q.quantize(quantum, rounding=ROUND_HALF_UP))
                ),
                "compared_close_effective_q": (
                    None if compared_q is None else str(compared_q.quantize(quantum, rounding=ROUND_HALF_UP))
                ),
                "quantum": str(quantum),
                "tolerance_rule": effective_rule,
                "compared_bar_date": selected.date.isoformat(),
                "compared_bar_rule": "decision_date_close",
                "abs_diff": abs(reference_value - compared),
            }
        )
        if reference_q is not None and compared_q is not None:
            if reference_q.quantize(quantum, rounding=ROUND_HALF_UP) != compared_q.quantize(
                quantum, rounding=ROUND_HALF_UP
            ):
                kinds.append("reference_close_mismatch")
    decision_basis = _explicit_price_basis(decision.get("price_basis"))
    series_basis = _explicit_price_basis(code_price_basis)
    if decision_basis is not None and series_basis is not None and decision_basis.casefold() != series_basis.casefold():
        kinds.append("explicit_price_basis_mismatch")
        evidence["decision_price_basis"] = decision_basis
        evidence["series_price_basis"] = series_basis
    if decision.get("require_price_basis") and (decision_basis is None or series_basis is None):
        kinds.append("price_basis_missing")
    if not kinds:
        return None
    evidence["conflict_kind"] = kinds[0]
    evidence["conflict_kinds"] = kinds
    return evidence


def _price_basis_conflict_row(
    decision: dict[str, Any],
    *,
    horizon: int,
    as_of: dt.date,
    entry_bar: DailyBar,
    exit_date: dt.date,
    settings: OutcomeSettings,
    evidence: Mapping[str, Any],
) -> dict[str, Any]:
    """Non-confirmed horizon. Distinct from the one-tick queue reason."""
    return {
        "decision_id": decision["decision_id"],
        "horizon_sessions": horizon,
        "evaluation_as_of": as_of,
        "entry_date": entry_bar.date,
        "exit_date": exit_date,
        "entry_price": None,
        "exit_price": None,
        "gross_return": None,
        "net_return": None,
        "benchmark_return": None,
        "excess_return": None,
        "fill_status": "uncertain",
        "fill_reason": PRICE_BASIS_CONFLICT_REASON,
        "details": {
            "evaluation_as_of": as_of.isoformat(),
            "benchmark_code": settings.benchmark_code,
            "fill_reason": PRICE_BASIS_CONFLICT_REASON,
            "observed_entry_open": float(entry_bar.open),
            "queue_state": None,
            "daily_bar_cannot_confirm_fill": True,
            **evidence,
        },
    }


def evaluate_decision(
    decision: dict[str, Any],
    *,
    code_bars: Sequence[DailyBar],
    benchmark_bars: Sequence[DailyBar],
    as_of: dt.date,
    settings: OutcomeSettings | None = None,
    sessions: Sequence[dt.date] | None = None,
    code_rejections: Mapping[dt.date, str] | None = None,
    benchmark_rejections: Mapping[dt.date, str] | None = None,
    data_gaps: list[dict[str, Any]] | None = None,
    code_price_basis: str | None = None,
) -> list[dict[str, Any]]:
    """Return the matured, not-yet-recorded horizons for one decision.

    ``sessions`` is the canonical trading-session sequence (decision date excluded,
    ``as_of`` bounded).  Without it the evaluator falls back to benchmark bar dates,
    which preserves legacy row-level parity but shifts windows when a benchmark day
    is missing.  A missing or rejected benchmark bar at a horizon's entry/exit date
    appends a structured entry to ``data_gaps`` and leaves the horizon unrecorded.

    ``code_price_basis`` is the label of the actual symbol series. The decision
    payload may independently provide the stored reference's ``price_basis``.
    Unknown labels are ignored.
    The close comparison uses the stored reference and the valid decision-day
    bar in ``code_bars``; if that bar is missing, the comparison is skipped.
    """
    settings = settings or OutcomeSettings()
    decision_date = _as_date(decision["decision_date"])
    completed = {int(value) for value in (decision.get("completed_horizons") or set())}
    window = _window_dates(decision_date, benchmark_bars, as_of, sessions)
    basis = WINDOW_CALENDAR if sessions is not None else WINDOW_BENCHMARK
    if not window:
        return []
    code_by_date = {bar.date: bar for bar in code_bars}
    benchmark_by_date = {bar.date: bar for bar in benchmark_bars}
    entry_date = window[0]
    entry_bar = code_by_date.get(entry_date)
    reference = decision.get("reference_close")
    decision_bar = _decision_day_close(code_bars, decision_date)
    if reference is not None:
        prior_close: float | None = float(reference)
    elif decision_bar is not None:
        prior_close = float(decision_bar.close)
    else:
        prior_close = None

    # Limit-up and the one-tick queue both divide by prior_close. When the stored
    # reference is that prior_close and it conflicts with the decision-day close,
    # those reasons are not trustworthy and must not hide the basis conflict.
    # Missing entry/exit bars and benchmark gaps keep their existing reasons.
    # Once entry, exit and benchmark are present, the conflict is recorded before
    # a sealed limit-down can be treated as an open position.
    conflict = _price_basis_conflict(
        decision,
        code_bars,
        decision_date,
        code_price_basis=code_price_basis,
    )
    terminal_unfilled_reason = ""
    terminal_uncertain_reason = ""
    if entry_bar is None:
        terminal_unfilled_reason = _missing_bar_reason(
            entry_date,
            code_rejections,
            default="suspended_or_no_next_session_bar",
            prefix="entry_bar_invalid",
        )
    elif prior_close is None or prior_close <= 0:
        terminal_unfilled_reason = "decision_reference_close_missing"
    elif conflict is None and (
        float(entry_bar.open) / prior_close - 1 >= settings.limit_up_unfilled_ratio
        and float(entry_bar.low) >= float(entry_bar.open) * 0.999
    ):
        terminal_unfilled_reason = "limit_up_no_executable_liquidity"
    elif conflict is None and _one_tick_limit_move(entry_bar, prior_close, settings):
        terminal_uncertain_reason = "queue_uncertain"

    results: list[dict[str, Any]] = []
    for horizon in HORIZONS:
        if horizon in completed or len(window) < horizon:
            continue
        exit_date = window[horizon - 1]
        if _record_benchmark_gaps(
            decision,
            horizon=horizon,
            entry_date=entry_date,
            exit_date=exit_date,
            benchmark_by_date=benchmark_by_date,
            benchmark_rejections=benchmark_rejections,
            data_gaps=data_gaps,
        ):
            continue
        if terminal_unfilled_reason:
            results.append(
                _unfilled(
                    decision,
                    horizon=horizon,
                    as_of=as_of,
                    entry_date=entry_bar.date if entry_bar is not None else entry_date,
                    reason=terminal_unfilled_reason,
                    settings=settings,
                )
            )
            continue
        if terminal_uncertain_reason:
            assert entry_bar is not None and prior_close is not None
            results.append(
                _uncertain(
                    decision,
                    horizon=horizon,
                    as_of=as_of,
                    entry_bar=entry_bar,
                    exit_date=exit_date,
                    prior_close=prior_close,
                    reason=terminal_uncertain_reason,
                    settings=settings,
                )
            )
            continue
        exit_bar = code_by_date.get(exit_date)
        if exit_bar is None:
            results.append(
                _unfilled(
                    decision,
                    horizon=horizon,
                    as_of=as_of,
                    entry_date=entry_date,
                    reason=_missing_bar_reason(
                        exit_date,
                        code_rejections,
                        default="exit_bar_missing_or_suspended",
                        prefix="exit_bar_invalid",
                    ),
                    settings=settings,
                )
            )
            continue
        benchmark_entry = benchmark_by_date[entry_date]
        benchmark_exit = benchmark_by_date[exit_date]
        assert prior_close is not None and entry_bar is not None
        # Entry and exit bars and the benchmark are present. A basis conflict
        # means the entry was not confirmed, so it must be recorded before any
        # path that assumes the position exists (_pending_exit or _filled).
        # The sealed-limit-down rule itself is unchanged when there is no conflict.
        if conflict is not None:
            results.append(
                _price_basis_conflict_row(
                    decision,
                    horizon=horizon,
                    as_of=as_of,
                    entry_bar=entry_bar,
                    exit_date=exit_date,
                    settings=settings,
                    evidence=conflict,
                )
            )
            continue
        previous_date = previous_exit_date(decision_date, window, horizon)
        previous_bar = code_by_date.get(previous_date)
        # The stored reference is the decision-day close and can only serve
        # as the previous close for the same-session round trip.
        if horizon == 1:
            previous_exit_close = float(decision_bar.close) if decision_bar is not None else prior_close
        elif previous_bar is None or bar_invalid_reason(previous_bar) is not None:
            if data_gaps is not None:
                invalid = previous_bar is not None or previous_date in (code_rejections or {})
                data_gaps.append(
                    {
                        "decision_id": decision["decision_id"],
                        "horizon": horizon,
                        "date": previous_date.isoformat(),
                        "sides": ["previous_close"],
                        "reason": "target_previous_close_invalid" if invalid else "target_previous_close_missing",
                    }
                )
            continue
        else:
            previous_exit_close = float(previous_bar.close)
        if _sealed_limit_down(exit_bar, previous_exit_close, settings):
            results.append(
                _pending_exit(
                    decision,
                    horizon=horizon,
                    as_of=as_of,
                    entry_bar=entry_bar,
                    exit_bar=exit_bar,
                    benchmark_entry=benchmark_entry,
                    benchmark_exit=benchmark_exit,
                    prior_close=prior_close,
                    settings=settings,
                )
            )
            continue
        results.append(
            _filled(
                decision,
                code_bars=code_bars,
                entry_bar=entry_bar,
                exit_bar=exit_bar,
                benchmark_entry=benchmark_entry,
                benchmark_exit=benchmark_exit,
                prior_close=prior_close,
                horizon=horizon,
                as_of=as_of,
                settings=settings,
            )
        )
    decision_basis = _explicit_price_basis(decision.get("price_basis"))
    series_basis = _explicit_price_basis(code_price_basis)
    for row in results:
        details = row["details"]
        details["window_basis"] = basis
        details["return_convention"] = RETURN_CONVENTION_VERSION
        row.setdefault("return_convention", RETURN_CONVENTION_VERSION)
        if decision_basis is not None:
            details["decision_price_basis"] = decision_basis
        if series_basis is not None:
            details["series_price_basis"] = series_basis
    return results
