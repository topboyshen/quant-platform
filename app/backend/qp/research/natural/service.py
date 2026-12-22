"""Database-coupled orchestration for the daily natural freeze snapshot."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from qp.market.http import fetch as http_fetch
from qp.models.market import TradingDay
from qp.signals.universe import TARGETS, Target

from .builder import (
    DEFAULT_CALENDAR_START,
    DEFAULT_WINDOW_START,
    NATURAL_BUILD_VERSION,
    fetch_daily_bars,
    fetch_macro_series,
    run_daily_freeze,
)
from .errors import NaturalBuildError


def open_calendar_dates(
    session: Session,
    *,
    start: dt.date,
    end: dt.date,
    origin: str = "qp",
) -> list[dt.date]:
    rows = session.scalars(
        select(TradingDay.date)
        .where(
            TradingDay.origin == origin,
            TradingDay.is_open.is_(True),
            TradingDay.date >= start,
            TradingDay.date <= end,
        )
        .order_by(TradingDay.date)
    )
    return sorted(set(rows))


def build_daily_natural_dataset(
    *,
    session: Session,
    as_of: dt.date,
    root: Path | str,
    window_start: dt.date = DEFAULT_WINDOW_START,
    calendar_start: dt.date = DEFAULT_CALENDAR_START,
    targets: tuple[Target, ...] = TARGETS,
    fetch_fn: Callable[..., Any] = http_fetch,
    schedule_provenance: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Create (or reuse) the immutable natural source bundle and frozen dataset."""

    root = Path(root)
    code_version: dict[str, Any] = {"natural_build": NATURAL_BUILD_VERSION}
    if schedule_provenance is not None:
        code_version["schedule_provenance"] = dict(schedule_provenance)
    # Resolve the current calendar before any reuse decision: an existing dataset
    # must still match the current open-session identity and business day.
    open_dates = open_calendar_dates(session, start=calendar_start, end=as_of)
    if as_of not in open_dates:
        raise NaturalBuildError(f"{as_of.isoformat()} is not an open session in the qp calendar")
    dataset_dir = root / "datasets" / as_of.isoformat()
    if dataset_dir.exists() or dataset_dir.is_symlink():
        return run_daily_freeze(
            as_of=as_of,
            root=root,
            open_dates=open_dates,
            bars_by_code={},
            macro={},
            window_start=window_start,
            calendar_start=calendar_start,
            targets=targets,
            code_version=code_version,
        )
    bars_by_code = fetch_daily_bars(
        [target.code for target in targets],
        calendar_start,
        as_of,
        fetch_fn=fetch_fn,
    )
    macro = fetch_macro_series(fetch_fn=fetch_fn)
    return run_daily_freeze(
        as_of=as_of,
        root=root,
        open_dates=open_dates,
        bars_by_code=bars_by_code,
        macro=macro,
        window_start=window_start,
        calendar_start=calendar_start,
        targets=targets,
        code_version=code_version,
    )
