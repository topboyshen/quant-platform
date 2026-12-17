"""Natural daily research freeze pipeline for continuous dual-engine observation."""

from .builder import (
    DEFAULT_CALENDAR_START,
    DEFAULT_WINDOW_START,
    NATURAL_BUILD_VERSION,
    build_risk_days,
    fetch_daily_bars,
    fetch_macro_series,
    generate_weekly_events,
    run_daily_freeze,
)
from .errors import NaturalBuildError, NaturalFreezeError, NaturalSourceError
from .service import build_daily_natural_dataset, open_calendar_dates

__all__ = [
    "DEFAULT_CALENDAR_START",
    "DEFAULT_WINDOW_START",
    "NATURAL_BUILD_VERSION",
    "NaturalBuildError",
    "NaturalFreezeError",
    "NaturalSourceError",
    "build_daily_natural_dataset",
    "build_risk_days",
    "fetch_daily_bars",
    "fetch_macro_series",
    "generate_weekly_events",
    "open_calendar_dates",
    "run_daily_freeze",
]
