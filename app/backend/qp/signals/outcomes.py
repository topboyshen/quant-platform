"""M4.4 outcome collection: compatibility facade for the split implementation.

The execution model and decision evaluation live in ``outcome_core``; pending
collection, calendar windows and persistence live in ``outcome_pending``;
recorded-outcome reconciliation lives in ``outcome_reconcile``. This module
preserves the historical ``qp.signals.outcomes`` import surface.
"""

from __future__ import annotations

from qp.signals.outcome_core import (
    DEFAULT_BENCHMARK,
    DEFAULT_HISTORY_DAYS,
    DETAIL_LIMIT,
    HORIZONS,
    PRICE_BASIS_CONFLICT_REASON,
    REFERENCE_CLOSE_QUANTUM,
    WINDOW_BENCHMARK,
    WINDOW_CALENDAR,
    OutcomeSettings,
    _as_date,
    _decision_day_close,
    _explicit_price_basis,
    _filled,
    _missing_bar_reason,
    _one_tick_limit_move,
    _pending_exit,
    _price_basis_conflict,
    _price_basis_conflict_row,
    _quantize_reference_close,
    _record_benchmark_gaps,
    _sealed_limit_down,
    _uncertain,
    _unfilled,
    _window_dates,
    evaluate_decision,
    normalise_bars,
)
from qp.signals.outcome_pending import (
    _completed_horizons,
    _filter_due,
    _pending_decisions,
    _persist,
    calendar_coverage,
    evaluate_pending,
    frame_for,
    load_trading_sessions,
    rejection_map,
    weekday_calendar_holes,
)
from qp.signals.outcome_reconcile import (
    _PUBLISHED_NUMBERS,
    _apply_storage_precision,
    _published_metrics,
    reconcile_recorded,
)

__all__ = [
    "DEFAULT_BENCHMARK",
    "DEFAULT_HISTORY_DAYS",
    "DETAIL_LIMIT",
    "HORIZONS",
    "PRICE_BASIS_CONFLICT_REASON",
    "REFERENCE_CLOSE_QUANTUM",
    "WINDOW_BENCHMARK",
    "WINDOW_CALENDAR",
    "OutcomeSettings",
    "_PUBLISHED_NUMBERS",
    "_apply_storage_precision",
    "_as_date",
    "_completed_horizons",
    "_decision_day_close",
    "_explicit_price_basis",
    "_filled",
    "_filter_due",
    "_missing_bar_reason",
    "_one_tick_limit_move",
    "_pending_decisions",
    "_pending_exit",
    "_persist",
    "_price_basis_conflict",
    "_price_basis_conflict_row",
    "_published_metrics",
    "_quantize_reference_close",
    "_record_benchmark_gaps",
    "_sealed_limit_down",
    "_uncertain",
    "_unfilled",
    "_window_dates",
    "calendar_coverage",
    "evaluate_decision",
    "evaluate_pending",
    "frame_for",
    "load_trading_sessions",
    "normalise_bars",
    "reconcile_recorded",
    "rejection_map",
    "weekday_calendar_holes",
]
