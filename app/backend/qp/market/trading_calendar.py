"""Unified trading-calendar day status and query helpers.

Every calendar consumer uses the same tri-state contract:

* ``open`` — an explicit ``market.trading_day`` row with ``is_open=True``.
* ``closed`` — an explicit ``is_open=False`` row, or a weekend when the
  calendar has at least one stored row (A-share exchanges never trade on
  Saturday/Sunday).
* ``unknown`` — a missing calendar row on a weekday: no calendar rows at all
  (``calendar_missing``), a gap inside the stored range (``calendar_gap``), or
  a weekday beyond the stored range (``calendar_not_covered``).

No caller invents an open weekday when the calendar is stale or incomplete.
Explicit calendar rows are the only proof of an open session; an absent
weekday row is never silently interpreted as a holiday.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from qp.models.market import TradingDay

CalendarState = Literal["open", "closed", "unknown"]


@dataclass(frozen=True)
class CalendarDayStatus:
    day: dt.date
    state: CalendarState
    source: str
    origin: str = "qp"
    reason: str | None = None

    @property
    def is_open(self) -> bool | None:
        if self.state == "open":
            return True
        if self.state == "closed":
            return False
        return None

    @property
    def is_known(self) -> bool:
        return self.state != "unknown"


def calendar_bounds(session: Session, *, origin: str = "qp") -> tuple[dt.date | None, dt.date | None]:
    first, last = session.execute(
        select(func.min(TradingDay.date), func.max(TradingDay.date)).where(TradingDay.origin == origin)
    ).one()
    return first, last


def day_status(session: Session, day: dt.date, *, origin: str = "qp") -> CalendarDayStatus:
    row = session.execute(select(TradingDay.is_open).where(TradingDay.origin == origin, TradingDay.date == day)).first()
    if row is not None:
        state: CalendarState = "open" if bool(row[0]) else "closed"
        return CalendarDayStatus(day=day, state=state, source=f"{origin}_calendar", origin=origin)
    first, last = calendar_bounds(session, origin=origin)
    if first is None or last is None:
        return CalendarDayStatus(
            day=day,
            state="unknown",
            source="calendar_unknown",
            origin=origin,
            reason="calendar_missing",
        )
    if day.weekday() >= 5:
        return CalendarDayStatus(
            day=day,
            state="closed",
            source="calendar_weekend",
            origin=origin,
            reason="weekend",
        )
    reason = "calendar_not_covered" if day < first or day > last else "calendar_gap"
    return CalendarDayStatus(
        day=day,
        state="unknown",
        source="calendar_unknown",
        origin=origin,
        reason=reason,
    )


def list_open_days(
    session: Session,
    *,
    origin: str = "qp",
    start: dt.date | None = None,
    end: dt.date | None = None,
    limit: int | None = None,
    descending: bool = False,
) -> list[dt.date]:
    stmt = select(TradingDay.date).where(TradingDay.origin == origin, TradingDay.is_open.is_(True))
    if start is not None:
        stmt = stmt.where(TradingDay.date >= start)
    if end is not None:
        stmt = stmt.where(TradingDay.date <= end)
    stmt = stmt.order_by(TradingDay.date.desc() if descending else TradingDay.date)
    if limit is not None:
        stmt = stmt.limit(int(limit))
    return list(session.scalars(stmt))


def calendar_span(session: Session, *, origin: str = "qp") -> tuple[list[dt.date], dt.date | None]:
    rows = session.execute(select(TradingDay.date, TradingDay.is_open).where(TradingDay.origin == origin)).all()
    if not rows:
        return [], None
    opens = sorted(day for day, is_open in rows if is_open)
    return opens, max(day for day, _ in rows)


def previous_open_day(session: Session, day: dt.date, *, origin: str = "qp") -> dt.date | None:
    return session.scalar(
        select(func.max(TradingDay.date)).where(
            TradingDay.origin == origin,
            TradingDay.is_open.is_(True),
            TradingDay.date < day,
        )
    )


def next_open_days(
    session: Session,
    after: dt.date,
    count: int = 20,
    *,
    origin: str = "qp",
) -> list[dt.date]:
    return list(
        session.scalars(
            select(TradingDay.date)
            .where(
                TradingDay.origin == origin,
                TradingDay.is_open.is_(True),
                TradingDay.date > after,
            )
            .order_by(TradingDay.date)
            .limit(int(count))
        )
    )


def weekday_gaps(
    session: Session,
    *,
    start: dt.date,
    as_of: dt.date,
    origin: str = "qp",
) -> list[dt.date]:
    known = set(
        session.scalars(
            select(TradingDay.date).where(
                TradingDay.origin == origin,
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


def calendar_status_dict(status: CalendarDayStatus) -> dict[str, Any]:
    """Machine-readable status fields shared by callers that expose calendar_source."""

    return {
        "state": status.state,
        "source": status.source,
        "origin": status.origin,
        "reason": status.reason,
        "day": status.day.isoformat(),
    }
