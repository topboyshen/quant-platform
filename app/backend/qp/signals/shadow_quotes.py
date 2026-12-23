"""Quote evidence for shadow settlement. Never splice prices from different sources."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from qp.market.kline import DailyBar, KlineResult
from qp.signals.outcome_core import _quantize_reference_close, normalise_bars, previous_exit_date
from qp.signals.outcome_pending import rejection_map


@dataclass
class Series:
    bars: list[DailyBar]
    opens: dict[dt.date, Decimal | None]
    rejections: dict[dt.date, str]
    price_basis: str | None
    source: str


@dataclass(frozen=True)
class SettlementWindow:
    """The exact trading sessions needed for one sample's outstanding horizons."""

    decision: dt.date
    entry: dt.date
    exits: dict[int, dt.date]
    previous: dict[int, dt.date]

    @property
    def benchmark_dates(self) -> set[dt.date]:
        return {self.entry, *self.exits.values()}

    @property
    def target_dates(self) -> set[dt.date]:
        return {self.decision, *self.benchmark_dates, *self.previous.values()}


def settlement_window(
    decision: dt.date, sessions: Sequence[dt.date], outstanding: Iterable[int]
) -> SettlementWindow | None:
    """Use open sessions after the decision, even across weekends and holidays."""
    exits = {h: sessions[h - 1] for h in outstanding if h <= len(sessions)}
    if not exits:
        return None
    previous = {h: previous_exit_date(decision, sessions, h) for h in exits}
    return SettlementWindow(decision, sessions[0], exits, previous)


def fetch_series(
    fetcher: Any,
    code: str,
    dates: set[dt.date],
    as_of: dt.date,
    invalid: list[dict[str, Any]],
    entries: dict[dt.date, Decimal | None] | None = None,
) -> tuple[list[Series], list[dict]]:
    """Read each source at most once per symbol, including when several samples share it."""
    series: list[Series] = []
    attempts: list[dict] = []
    expected = dict(entries or {})
    results = fetcher.iter_series(code) if hasattr(fetcher, "iter_series") else [fetcher.get(code)]
    for result in results:
        if not isinstance(result, KlineResult):
            raise TypeError("shadow fetcher must return KlineResult")
        attempts.extend(result.attempts)
        rejected: list[dict] = []
        bars = normalise_bars(result.bars, as_of=as_of, rejected=rejected)
        errors = result.rejected + [{"source": result.source, "code": code, **item} for item in rejected]
        invalid.extend(errors)
        if bars:
            opens = {b.date: _quantize_reference_close(b.open) for b in bars}
            series.append(Series(bars, opens, rejection_map(errors), result.price_basis, result.source))
            for day, price in expected.items():
                if price is None and day in opens:
                    expected[day] = opens[day]
            if dates.issubset(opens) and all(opens.get(day) == price for day, price in expected.items()):
                break
    return series, attempts


def select_series(
    series: list[Series],
    window: SettlementWindow,
    prior: set[tuple[dt.date, Decimal]],
    gaps: list[dict[str, Any]],
) -> Series:
    """Prefer a coherent entry/exit series. Only an interior absence can imply suspension."""
    entry, exits = window.entry, window.exits

    # Every horizon represents the same trade. Respect the stored entry first,
    # then the first observable quote when comparing partial and fallback series.
    observed = next((s.opens[entry] for s in series if entry in s.opens), None)

    def matches(item: Series) -> bool:
        if prior:
            return all(day == entry and item.opens.get(entry) == price for day, price in prior)
        return item.opens.get(entry) == observed

    def quality(item: Series) -> tuple[bool, int, int, bool, bool]:
        return (
            matches(item),
            sum(day in item.opens and window.previous[h] in item.opens for h, day in exits.items()),
            sum(day in item.opens for day in exits.values()),
            window.decision in item.opens,
            item.bars[0].date <= entry <= item.bars[-1].date,
        )

    chosen = max(series, key=quality)
    for horizon, exit_day in exits.items():
        for side, day in (("entry", entry), ("exit", exit_day), ("previous_close", window.previous[horizon])):
            if not matches(chosen):
                reason = "target_entry_conflict"
            elif day in chosen.opens:
                continue
            elif side == "previous_close":
                # Two sources omitting an interior day cannot establish its closing price.
                reason = (
                    "target_previous_close_invalid"
                    if any(day in item.rejections for item in series)
                    else "target_previous_close_missing"
                )
            elif any(day in item.rejections for item in series):
                reason = "target_bar_invalid"
            elif day < chosen.bars[0].date or day > chosen.bars[-1].date:
                reason = "target_history_short" if day < chosen.bars[0].date else "target_publication_lag"
            elif any(day in item.opens for item in series):
                # Another source has this bar, but no single consistent series covers the trade.
                reason = "target_series_incomplete"
            elif len({s.source for s in series if s.bars[0].date < day < s.bars[-1].date}) < 2:
                reason = "target_absence_unconfirmed"
            else:
                continue
            gaps.append({"horizon": horizon, "date": day.isoformat(), "sides": [side], "reason": reason})
            break
    return chosen
