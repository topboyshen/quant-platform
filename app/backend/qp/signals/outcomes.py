"""M4.4 forward-only outcome collection (SHADOW).

For every persisted target decision this module records horizons 1/3/5/10/20 trading
days later.  The execution model follows the legacy ``SwingOutcomeEvaluator`` because
the shadow compare matrix (C6) compares dates, fill status and returns against the
legacy rows:

* the entry session is the first trading session after the decision date and the
  entry price is that session's open plus slippage;
* the exit price is the horizon session's close minus slippage;
* benchmark 510300 uses the same entry open / exit close convention;
* commission is 0.03% (minimum 5 CNY), slippage 0.05%, stamp duty 0 for ETFs;
* a missing entry/exit bar or an unexecutable limit-up gap is recorded as
  ``unfilled`` with a reason - never as a zero return;
* a stored ``reference_close`` that does not quantize to the same 4-decimal
  price as the valid same-symbol decision-day close is not a fill: the horizon
  is ``uncertain`` with reason ``price_basis_conflict`` and a null net return.
  An overnight open gap is not that check. If that decision-day bar is absent
  or not valid OHLC, the close comparison is skipped — an earlier bar is not a
  substitute.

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
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import cast, func, literal, select, text, union_all
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from qp.market.kline import DailyBar, KlineFetcher, KlineResult, bar_invalid_reason
from qp.models.chain import ChainOutcome
from qp.models.market import TradingDay
from qp.models.signals import DecisionOutcome, TargetDecision
from qp.signals import chain
from qp.signals.eod import now_cst
from qp.signals.return_roles import role_for_decision, stamp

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
# Explicit labels are compared only when both are passed into ``evaluate_decision``.
# ``unknown``, ``uncertain`` and ``not_provided`` are not explicit and do not
# contradict ``raw``. ``TargetDecision`` and ``KlineResult`` have no price_basis
# field; none is inferred from a source name or an open gap.
REFERENCE_CLOSE_QUANTUM = Decimal("0.0001")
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
    benchmark_return = None
    if benchmark_entry is not None and benchmark_exit is not None:
        benchmark_return = float(benchmark_exit.close) / float(benchmark_entry.open) - 1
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
    entry_fill = entry_open * (1 + settings.slippage_rate)
    exit_fill = exit_close * (1 - settings.slippage_rate)
    shares = math.floor(settings.notional / entry_fill / 100) * 100
    if shares <= 0:
        return _unfilled(
            decision,
            horizon=horizon,
            as_of=as_of,
            entry_date=entry_bar.date,
            reason="notional_below_one_board_lot",
            settings=settings,
        )
    buy_amount = entry_fill * shares
    sell_amount = exit_fill * shares
    buy_fee = max(buy_amount * settings.commission_rate, settings.min_commission)
    sell_fee = (
        max(sell_amount * settings.commission_rate, settings.min_commission) + sell_amount * settings.stamp_duty_rate
    )
    cash_in = buy_amount + buy_fee
    cash_out = sell_amount - sell_fee
    gross_return = exit_close / entry_open - 1
    net_return = cash_out / cash_in - 1
    benchmark_return = float(benchmark_exit.close) / float(benchmark_entry.open) - 1
    window = [bar for bar in code_bars if entry_bar.date <= bar.date <= exit_bar.date]
    mfe = max(float(bar.high) for bar in window) / entry_fill - 1
    mae = min(float(bar.low) for bar in window) / entry_fill - 1
    fee_return = (buy_fee + sell_fee) / cash_in
    slippage_return = max(0.0, gross_return - net_return - fee_return)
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
        "excess_return": net_return - benchmark_return,
        "fill_status": "filled",
        "fill_reason": "next_session_open",
        "details": {
            "evaluation_as_of": as_of.isoformat(),
            "benchmark_code": settings.benchmark_code,
            "entry_open": entry_open,
            "entry_fill": entry_fill,
            "exit_close": exit_close,
            "exit_fill": exit_fill,
            "shares": shares,
            "prior_close": prior_close,
            "gap_return": entry_open / prior_close - 1,
            "mfe": mfe,
            "mae": mae,
            "fees_return": fee_return,
            "slippage_return": slippage_return,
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
        evidence.update(
            {
                "reference_close": reference_value,
                "reference_close_q": None if reference_q is None else str(reference_q),
                "compared_close": compared,
                "compared_close_q": None if compared_q is None else str(compared_q),
                "compared_bar_date": selected.date.isoformat(),
                "compared_bar_rule": "decision_date_close",
                "abs_diff": abs(reference_value - compared),
            }
        )
        if reference_q is not None and compared_q is not None and reference_q != compared_q:
            kinds.append("reference_close_mismatch")
    decision_basis = _explicit_price_basis(decision.get("price_basis"))
    series_basis = _explicit_price_basis(code_price_basis)
    if decision_basis is not None and series_basis is not None and decision_basis.casefold() != series_basis.casefold():
        kinds.append("explicit_price_basis_mismatch")
        evidence["decision_price_basis"] = decision_basis
        evidence["series_price_basis"] = series_basis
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

    ``code_price_basis`` is an explicit label supplied by the caller. It is not
    read from ``KlineResult`` or ``TargetDecision``. Unknown labels are ignored.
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
    prior_rows = [bar for bar in code_bars if bar.date <= decision_date]
    if reference is not None:
        prior_close: float | None = float(reference)
    elif prior_rows:
        prior_close = float(prior_rows[-1].close)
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
        previous_exit_close = next((float(bar.close) for bar in reversed(code_bars) if bar.date < exit_bar.date), None)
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
        if previous_exit_close is not None and _sealed_limit_down(exit_bar, previous_exit_close, settings):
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
    for row in results:
        row["details"]["window_basis"] = basis
    return results


def _persist(session: Session, rows: Sequence[dict[str, Any]]) -> dict[int, str]:
    """Insert missing horizons; return ``{horizon: fill_status}`` for inserted rows."""
    inserted: dict[int, str] = {}
    for row in rows:
        payload = {
            "decision_id": row["decision_id"],
            "horizon_sessions": row["horizon_sessions"],
            "entry_date": row["entry_date"],
            "exit_date": row["exit_date"],
            "entry_price": row["entry_price"],
            "exit_price": row["exit_price"],
            "gross_return": row["gross_return"],
            "net_return": row["net_return"],
            "benchmark_return": row["benchmark_return"],
            "excess_return": row["excess_return"],
            "fill_status": row["fill_status"],
            "fill_reason": row["fill_reason"],
            "details": row["details"],
        }
        stmt = (
            pg_insert(DecisionOutcome)
            .values(**payload)
            .on_conflict_do_nothing(index_elements=["decision_id", "horizon_sessions"])
            .returning(DecisionOutcome.horizon_sessions)
        )
        if session.execute(stmt).first() is not None:
            inserted[int(row["horizon_sessions"])] = str(row["fill_status"])
    return inserted


def _pending_decisions(
    session: Session,
    *,
    limit: int,
    decision_date: dt.date | None = None,
    allowed_only: bool = False,
    as_of: dt.date | None = None,
) -> list[TargetDecision]:
    counts = (
        select(DecisionOutcome.decision_id.label("decision_id"), func.count().label("n"))
        .group_by(DecisionOutcome.decision_id)
        .subquery()
    )
    stmt = (
        select(TargetDecision)
        .outerjoin(counts, counts.c.decision_id == TargetDecision.id)
        .where(func.coalesce(counts.c.n, 0) < len(HORIZONS))
    )
    if decision_date is not None:
        stmt = stmt.where(TargetDecision.decision_date == decision_date)
    if allowed_only:
        # record-chain semantics: only allowed signals materialise results
        stmt = stmt.where(TargetDecision.decision_state == "allowed")
    if allowed_only and as_of is not None:
        # due-date queue: never let old incomplete decisions consume the limit
        stmt = stmt.order_by(TargetDecision.decision_date, TargetDecision.code).limit(5000)
        return _filter_due(session, list(session.execute(stmt).scalars()), as_of)[: max(1, int(limit))]
    stmt = stmt.order_by(TargetDecision.decision_date, TargetDecision.code).limit(max(1, int(limit)))
    return list(session.execute(stmt).scalars())


def _filter_due(session: Session, decisions: Sequence[TargetDecision], as_of: dt.date) -> list[TargetDecision]:
    if not decisions:
        return []
    ids = [decision.id for decision in decisions]
    completed: dict[int, set[int]] = {}
    for decision_id, horizon in session.execute(
        select(DecisionOutcome.decision_id, DecisionOutcome.horizon_sessions).where(
            DecisionOutcome.decision_id.in_(ids)
        )
    ):
        completed.setdefault(int(decision_id), set()).add(int(horizon))
    start = min(decision.decision_date for decision in decisions)
    days = list(
        session.scalars(
            select(TradingDay.date)
            .where(
                TradingDay.origin == "qp",
                TradingDay.is_open.is_(True),
                TradingDay.date > start,
                TradingDay.date <= as_of,
            )
            .order_by(TradingDay.date)
        ).all()
    )
    due: list[TargetDecision] = []
    for decision in decisions:
        sessions = sum(1 for day in days if day > decision.decision_date)
        if any(horizon <= sessions and horizon not in completed.get(decision.id, set()) for horizon in HORIZONS):
            due.append(decision)
    return due


def _completed_horizons(session: Session, decision_ids: Sequence[int]) -> dict[int, set[int]]:
    if not decision_ids:
        return {}
    result: dict[int, set[int]] = {}
    for decision_id, horizon in session.execute(
        select(DecisionOutcome.decision_id, DecisionOutcome.horizon_sessions).where(
            DecisionOutcome.decision_id.in_(decision_ids)
        )
    ):
        result.setdefault(int(decision_id), set()).add(int(horizon))
    return result


def load_trading_sessions(session: Session, *, decision_dates: Iterable[dt.date], as_of: dt.date) -> list[dt.date]:
    """Open ``qp`` sessions after the earliest decision, bounded by ``as_of``.

    Empty is ambiguous: the calendar may be missing, or it may be usable and
    simply have no open day in ``(decision, as_of]`` yet. Writers must use
    ``calendar_coverage`` to tell those apart. This function does not invent
    sessions from target or benchmark bars. ``evaluate_decision`` still falls
    back to benchmark dates only when its caller passes ``sessions=None``.
    """
    dates = list(decision_dates)
    if not dates:
        return []
    start = min(dates)
    # A calendar that begins after the decision cannot prove the next session.
    # Return empty so evaluate_pending and reconcile_recorded skip instead of
    # falling back to benchmark dates. evaluate_decision shifts only when the
    # caller passes sessions=None.
    first = session.scalar(select(func.min(TradingDay.date)).where(TradingDay.origin == "qp"))
    if first is None or first > start:
        return []
    return list(
        session.scalars(
            select(TradingDay.date)
            .where(
                TradingDay.origin == "qp",
                TradingDay.is_open.is_(True),
                TradingDay.date > start,
                TradingDay.date <= as_of,
            )
            .order_by(TradingDay.date)
        ).all()
    )


def weekday_calendar_holes(session: Session, *, start: dt.date, as_of: dt.date) -> list[dt.date]:
    """Weekdays in ``(start, as_of]`` with no ``qp`` trading-day row at all.

    An explicit ``is_open=False`` row is a recorded closure, not a hole. This does
    not invent sessions and does not read target or benchmark bars. A weekend
    without a row is not a hole: the Dolt calendar stores those as closed rows,
    and a missing weekend must not be required here.
    """
    known = set(
        session.scalars(
            select(TradingDay.date).where(
                TradingDay.origin == "qp",
                TradingDay.date > start,
                TradingDay.date <= as_of,
            )
        ).all()
    )
    holes: list[dt.date] = []
    cursor = start + dt.timedelta(days=1)
    while cursor <= as_of:
        if cursor.weekday() < 5 and cursor not in known:
            holes.append(cursor)
        cursor += dt.timedelta(days=1)
    return holes


def calendar_coverage(
    session: Session, *, decision_dates: Iterable[dt.date], as_of: dt.date
) -> tuple[str, list[dt.date], list[dt.date]]:
    """Classify a qp calendar window without inventing sessions.

    ``missing`` means there are no qp rows, or the first row is after the
    earliest decision. ``incomplete`` means a weekday in ``(decision, as_of]``
    has no row. ``not_mature`` means the calendar can prove the span and has no
    weekday hole, but no open day has arrived yet, including a recorded
    ``is_open=False`` stretch. ``ready`` returns those open days.
    """
    dates = list(decision_dates)
    if not dates:
        return "ready", [], []
    start = min(dates)
    first = session.scalar(select(func.min(TradingDay.date)).where(TradingDay.origin == "qp"))
    if first is None or first > start:
        return "missing", [], []
    holes = weekday_calendar_holes(session, start=start, as_of=as_of)
    if holes:
        return "incomplete", [], holes
    sessions = list(
        session.scalars(
            select(TradingDay.date)
            .where(
                TradingDay.origin == "qp",
                TradingDay.is_open.is_(True),
                TradingDay.date > start,
                TradingDay.date <= as_of,
            )
            .order_by(TradingDay.date)
        ).all()
    )
    if not sessions:
        return "not_mature", [], []
    return "ready", sessions, []


def rejection_map(rejected: Iterable[dict]) -> dict[dt.date, str]:
    reasons: dict[dt.date, str] = {}
    for item in rejected:
        try:
            reasons[dt.date.fromisoformat(str(item["date"])[:10])] = str(item["reason"])
        except (KeyError, ValueError):
            continue
    return reasons


def frame_for(
    fetcher: Any,
    code: str,
    *,
    as_of: dt.date,
    invalid: list[dict[str, Any]] | None = None,
) -> tuple[list[DailyBar], dict[dt.date, str]]:
    """Fetch and normalise one symbol, reporting rejected rows with its identity."""
    result = fetcher.get(code)
    if not isinstance(result, KlineResult):
        raise TypeError("outcome fetcher must return KlineResult")
    local: list[dict] = []
    bars = normalise_bars(result.bars, as_of=as_of, rejected=local)
    source = getattr(result, "source", "") or ""
    rejected = list(getattr(result, "rejected", []) or []) + [
        {"code": code, "source": source, **item} for item in local
    ]
    if invalid is not None:
        invalid.extend(rejected)
    return bars, rejection_map(rejected)


def evaluate_pending(
    session: Session,
    *,
    as_of: dt.date | None = None,
    limit: int = 500,
    fetcher: Any | None = None,
    decision_date: dt.date | None = None,
    settings: OutcomeSettings | None = None,
) -> dict[str, Any]:
    """Collect matured outcomes for pending decisions; idempotent per horizon."""
    settings = settings or OutcomeSettings()
    as_of = as_of or now_cst().date()
    fetcher = fetcher or KlineFetcher(days=DEFAULT_HISTORY_DAYS)
    chain_on = chain.enabled()
    if chain_on:
        chain.reconcile_expired(session, as_of=as_of)
    decisions = _pending_decisions(
        session, limit=limit, decision_date=decision_date, allowed_only=chain_on, as_of=as_of
    )
    summary: dict[str, Any] = {
        "checked": 0,
        "inserted": 0,
        "not_mature": 0,
        "waiting_data": 0,
        "unfilled": 0,
        "failed": 0,
        "benchmark_ok": False,
        "as_of": as_of.isoformat(),
        "benchmark_code": settings.benchmark_code,
        "benchmark_source": None,
        "benchmark_attempts": [],
        "benchmark_error": None,
        "window_basis": None,
        "invalid_bars": [],
        "invalid_bar_count": 0,
        "data_gaps": [],
        "data_gap_count": 0,
    }
    if not decisions:
        summary["benchmark_ok"] = True
        return summary
    # A missing calendar must not fall through to benchmark dates. A complete
    # calendar with no open day yet is not mature, not missing.
    coverage, sessions_for_eval, holes = calendar_coverage(
        session, decision_dates=[decision.decision_date for decision in decisions], as_of=as_of
    )
    if coverage == "missing":
        summary["skipped"] = "trading_calendar_missing"
        return summary
    if coverage == "incomplete":
        summary["skipped"] = "trading_calendar_incomplete"
        summary["calendar_holes"] = [day.isoformat() for day in holes[:DETAIL_LIMIT]]
        return summary
    if coverage == "not_mature":
        summary["benchmark_ok"] = True
        return summary
    summary["window_basis"] = WINDOW_CALENDAR
    invalid_bars: list[dict[str, Any]] = []
    all_gaps: list[dict[str, Any]] = []
    try:
        result = fetcher.get(settings.benchmark_code)
        if not isinstance(result, KlineResult):
            raise TypeError("outcome fetcher must return KlineResult")
        local: list[dict] = []
        benchmark = normalise_bars(result.bars, as_of=as_of, rejected=local)
        source = result.source or ""
        benchmark_rejected = list(getattr(result, "rejected", []) or []) + [
            {"code": settings.benchmark_code, "source": source, **item} for item in local
        ]
        invalid_bars.extend(benchmark_rejected)
        benchmark_rejections = rejection_map(benchmark_rejected)
        summary["benchmark_source"] = result.source or None
        summary["benchmark_attempts"] = result.attempts or []
    except Exception as exc:
        benchmark = []
        benchmark_rejections = {}
        summary["benchmark_error"] = type(exc).__name__
    if not benchmark:
        summary["failed"] = len(decisions)
        summary["invalid_bars"] = invalid_bars[:DETAIL_LIMIT]
        summary["invalid_bar_count"] = len(invalid_bars)
        return summary
    summary["benchmark_ok"] = True
    completed = _completed_horizons(session, [decision.id for decision in decisions])
    frames: dict[str, tuple[list[DailyBar], dict[dt.date, str]]] = {}
    for decision in decisions:
        summary["checked"] += 1
        try:
            if decision.code not in frames:
                frames[decision.code] = frame_for(fetcher, decision.code, as_of=as_of, invalid=invalid_bars)
            code_bars, code_rejections = frames[decision.code]
            payload = {
                "decision_id": decision.id,
                "decision_date": decision.decision_date,
                "reference_close": (float(decision.reference_close) if decision.reference_close is not None else None),
                "completed_horizons": completed.get(decision.id, set()),
            }
            gaps: list[dict[str, Any]] = []
            outcomes = evaluate_decision(
                payload,
                code_bars=code_bars,
                benchmark_bars=benchmark,
                as_of=as_of,
                settings=settings,
                sessions=sessions_for_eval,
                code_rejections=code_rejections,
                benchmark_rejections=benchmark_rejections,
                data_gaps=gaps,
            )
            for gap in gaps:
                gap["code"] = decision.code
            all_gaps.extend(gaps)
            if not outcomes:
                summary["not_mature"] += 1
                if gaps:
                    summary["waiting_data"] += 1
                continue
            role = role_for_decision(decision.decision_state, decision.risk_action)
            for row in outcomes:
                row["details"] = stamp(row.get("details"), role)
            inserted = _persist(session, outcomes)
            summary["inserted"] += len(inserted)
            summary["unfilled"] += sum(1 for status in inserted.values() if status == "unfilled")
            if chain_on and inserted:
                uid = chain.decision_uid_for(session, decision.decision_date, decision.code)
                if uid:
                    by_horizon = {row["horizon_sessions"]: row for row in outcomes}
                    for horizon in inserted:
                        chain.append_outcome_revision(
                            session,
                            decision_uid=uid,
                            horizon=int(horizon),
                            row=by_horizon[int(horizon)],
                            expected=chain.expected_maturity(session, uid, int(horizon)),
                            as_of=as_of,
                        )
        except Exception:
            summary["failed"] += 1
    summary["invalid_bars"] = invalid_bars[:DETAIL_LIMIT]
    summary["invalid_bar_count"] = len(invalid_bars)
    summary["data_gaps"] = all_gaps[:DETAIL_LIMIT]
    summary["data_gap_count"] = len(all_gaps)
    return summary


_PUBLISHED_NUMBERS = {
    "entry_price": ChainOutcome.entry_fill.type,
    "exit_price": ChainOutcome.exit_fill.type,
    "gross_return": ChainOutcome.gross_return.type,
    "net_return": ChainOutcome.net_return.type,
    "benchmark_return": ChainOutcome.benchmark_return.type,
    "excess_return": ChainOutcome.excess_return.type,
}


def _apply_storage_precision(session: Session, rows: dict[int, dict[str, Any]]) -> None:
    """Use the writer's PostgreSQL casts, once per decision, for both comparison and append."""
    if not rows:
        return
    projections = [
        select(
            literal(horizon).label("horizon"),
            *(cast(row[name], sql_type).label(name) for name, sql_type in _PUBLISHED_NUMBERS.items()),
        )
        for horizon, row in rows.items()
    ]
    for stored in session.execute(union_all(*projections)).mappings():
        rows[stored["horizon"]].update({name: stored[name] for name in _PUBLISHED_NUMBERS})


def _published_metrics(row: Mapping[str, Any]) -> dict[str, Any]:
    """Project an effective chain row or a new result to the fields the writer publishes."""
    state = row.get("execution_state") or ("filled" if row["fill_status"] == "filled" else "unfilled")
    metrics = {
        "fill_status": state,
        "result_state": row.get("result_state", "matured" if state == "filled" else "invalid"),
        "fill_reason": row["fill_reason"],
        "entry_date": row["entry_date"].isoformat() if row["entry_date"] else None,
        "exit_date": row["exit_date"].isoformat() if row["exit_date"] else None,
    }
    for field in _PUBLISHED_NUMBERS:
        metrics[field] = None if row[field] is None else format(row[field], "f")
    return metrics


def reconcile_recorded(
    session: Session,
    *,
    as_of: dt.date | None = None,
    limit: int = 200,
    fetcher: Any | None = None,
    decision_date: dt.date | None = None,
    settings: OutcomeSettings | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Compare recorded outcomes with the calendar window and append chain revisions.

    ``decision_outcome`` is never updated. A horizon whose current published
    result differs from the calendar-based recomputation gets an append-only
    ``chain_outcome`` revision, so ``data_gaps`` that later fill in stay traceable
    and repeated runs do not append the same correction twice.  ``dry_run`` only
    lists the affected rows (impact assessment before a release).
    """
    settings = settings or OutcomeSettings()
    as_of = as_of or now_cst().date()
    summary: dict[str, Any] = {
        "ok": False,
        "dry_run": dry_run,
        "checked": 0,
        "affected": 0,
        "revised": 0,
        "would_revise": 0,
        "unchanged": 0,
        "waiting_data": 0,
        "unavailable": 0,
        "failed": 0,
        "window_basis": WINDOW_CALENDAR,
        "affected_rows": [],
        "data_gap_count": 0,
    }
    if not chain.enabled():
        summary["skipped"] = "record_chain_disabled"
        return summary
    fetcher = fetcher or KlineFetcher(days=DEFAULT_HISTORY_DAYS)
    stmt = (
        select(TargetDecision)
        .join(DecisionOutcome, DecisionOutcome.decision_id == TargetDecision.id)
        .where(TargetDecision.decision_state == "allowed")
        .distinct()
        .order_by(TargetDecision.decision_date, TargetDecision.code)
        .limit(max(1, int(limit)))
    )
    if decision_date is not None:
        stmt = stmt.where(TargetDecision.decision_date == decision_date)
    decisions = list(session.execute(stmt).scalars())
    if not decisions:
        summary["ok"] = True
        return summary
    coverage, sessions, holes = calendar_coverage(
        session, decision_dates=[decision.decision_date for decision in decisions], as_of=as_of
    )
    if coverage == "missing":
        summary["skipped"] = "trading_calendar_missing"
        return summary
    if coverage == "incomplete":
        summary["skipped"] = "trading_calendar_incomplete"
        return summary
    if coverage == "not_mature":
        summary["ok"] = True
        return summary
    invalid_bars: list[dict[str, Any]] = []
    try:
        result = fetcher.get(settings.benchmark_code)
        if not isinstance(result, KlineResult):
            raise TypeError("outcome fetcher must return KlineResult")
        local: list[dict] = []
        benchmark = normalise_bars(result.bars, as_of=as_of, rejected=local)
        benchmark_rejections = rejection_map(
            list(getattr(result, "rejected", []) or [])
            + [{"code": settings.benchmark_code, "source": result.source or "", **item} for item in local]
        )
    except Exception as exc:
        benchmark = []
        benchmark_rejections = {}
        summary["benchmark_error"] = type(exc).__name__
    if not benchmark:
        summary["skipped"] = "benchmark_unavailable"
        return summary
    gaps: list[dict[str, Any]] = []
    affected_rows: list[dict[str, Any]] = []
    frames: dict[str, tuple[list[DailyBar], dict[dt.date, str]]] = {}
    for decision in decisions:
        summary["checked"] += 1
        try:
            if decision.code not in frames:
                frames[decision.code] = frame_for(fetcher, decision.code, as_of=as_of, invalid=invalid_bars)
            code_bars, code_rejections = frames[decision.code]
            recorded = (
                select(DecisionOutcome)
                .where(DecisionOutcome.decision_id == decision.id)
                .order_by(DecisionOutcome.horizon_sessions)
            )
            # Serialize competing reconciliations before reading the effective revisions.
            stored_rows = session.scalars(recorded if dry_run else recorded.with_for_update()).all()
            stored = {int(row.horizon_sessions): row for row in stored_rows}
            decision_gaps: list[dict[str, Any]] = []
            recomputed = {
                int(row["horizon_sessions"]): row
                for row in evaluate_decision(
                    {
                        "decision_id": decision.id,
                        "decision_date": decision.decision_date,
                        "reference_close": (
                            float(decision.reference_close) if decision.reference_close is not None else None
                        ),
                        "completed_horizons": set(),
                    },
                    code_bars=code_bars,
                    benchmark_bars=benchmark,
                    as_of=as_of,
                    settings=settings,
                    sessions=sessions,
                    code_rejections=code_rejections,
                    benchmark_rejections=benchmark_rejections,
                    data_gaps=decision_gaps,
                )
            }
            _apply_storage_precision(session, recomputed)
            gaps.extend(decision_gaps)
            uid = chain.decision_uid_for(session, decision.decision_date, decision.code)
            current = {
                r["horizon_sessions"]: r
                for r in session.execute(
                    text("""
                        SELECT horizon_sessions, revision, expected_maturity_date, execution_state, result_state,
                               entry_date, exit_date, fill_reason, entry_fill AS entry_price, exit_fill AS exit_price,
                               gross_return, net_return, benchmark_return, excess_return
                        FROM signals.chain_decision_current_outcome WHERE decision_uid = :uid
                    """),
                    {"uid": uid},
                ).mappings()
            }
            for horizon, row in sorted(recomputed.items()):
                stored_row = stored.get(horizon)
                if stored_row is None:
                    continue
                latest = current.get(horizon)
                if latest is None:
                    summary["unavailable"] += 1
                    continue
                before = _published_metrics(latest)
                after = _published_metrics(row)
                if before == after:
                    summary["unchanged"] += 1
                    continue
                summary["affected"] += 1
                detail = {
                    "decision_id": decision.id,
                    "code": decision.code,
                    "horizon": horizon,
                    "stored": {
                        "entry_date": stored_row.entry_date.isoformat() if stored_row.entry_date else None,
                        "exit_date": stored_row.exit_date.isoformat() if stored_row.exit_date else None,
                        "fill_status": stored_row.fill_status,
                    },
                    "latest_revision": latest["revision"],
                    "published": before,
                    "recomputed": {**after, "fill_status": row["fill_status"]},
                }
                affected_rows.append(detail)
                if dry_run:
                    summary["would_revise"] += 1
                    continue
                if chain.append_outcome_revision(
                    session,
                    decision_uid=uid,
                    horizon=horizon,
                    row=row,
                    expected=latest["expected_maturity_date"],
                    as_of=as_of,
                ):
                    summary["revised"] += 1
                else:
                    summary["unavailable"] += 1
            for horizon in stored:
                if horizon not in recomputed:
                    summary["waiting_data"] += 1
        except Exception:
            summary["failed"] += 1
    summary["ok"] = summary["failed"] == 0
    summary["affected_rows"] = affected_rows[:DETAIL_LIMIT]
    summary["data_gap_count"] = len(gaps)
    summary["invalid_bar_count"] = len(invalid_bars)
    return summary
