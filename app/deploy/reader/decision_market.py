"""Read-only market context for an already verified scheduled closing brief."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from qp.market import trading_calendar as calendar
from qp.models.market import MarketSummary
from qp.models.signals import RotationShadowBar as Bar
from qp.research.trend.signals import BENCH
from qp.signals.sector_strength import NAMES, compare
from qp.signals.stock_journal import checked_panel

STOCKS = Path("/var/lib/qp-decision/published/stocks.json")
Row = dict[str, Any]


def breadth(data: Row | None, day: dt.date) -> Row | None:
    if (
        not isinstance(data, dict)
        or data.get("ok") is not True
        or data.get("date") != str(day)
    ):
        return None
    b, c = data.get("breadth") or {}, data.get("coverage") or {}
    if not isinstance(b, dict) or not isinstance(c, dict):
        return None
    parts = {key: b.get(key) for key in ("up", "down", "flat")}
    numbers = [
        *parts.values(),
        b.get("total"),
        c.get("valid"),
        c.get("eligible"),
        c.get("invalid"),
    ]
    if not all(type(i) is int and i >= 0 for i in numbers):
        return None
    if (
        not 0 < sum(parts.values()) == b["total"] == c["valid"]
        or c["valid"] + c["invalid"] != c["eligible"]
    ):
        return None
    return dict(**parts, valid=c["valid"], eligible=c["eligible"])


def stock_panel(
    path: Path,
    days: list[dt.date],
    window: tuple[dt.datetime, dt.datetime] | None = None,
) -> Row | None:
    """Only expose bounded, same-day, in-scope data, never a raw inbox file."""
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 32_768:
            return None
        info = path.stat()
        if (
            window
            and not window[0].timestamp() <= info.st_mtime <= window[1].timestamp()
        ):
            return None
        value = json.loads(path.read_bytes())
        latest = path.stat()
        if (info.st_ino, info.st_mtime_ns) != (latest.st_ino, latest.st_mtime_ns):
            return None

        return checked_panel(value, days[-1], days[-6])
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return None


def market(db: Session, now: dt.datetime, day: dt.date) -> Row:
    result: Row = {"day": str(day), "breadth": None, "prices": None, "stocks": None}
    summary = db.execute(
        select(MarketSummary.data, MarketSummary.generated_at).where(
            MarketSummary.origin == "qp",
            MarketSummary.trade_date == day,
            MarketSummary.updated_at <= now,
        )
    ).one_or_none()
    result["breadth"] = breadth(summary[0] if summary else None, day)
    days = calendar.list_open_days(db, end=day, limit=65, descending=True)[::-1]
    if (
        len(days) != 65
        or days[-1] != day
        or calendar.weekday_gaps(db, start=days[0], as_of=day)
    ):
        return result
    bars = db.execute(
        select(Bar.code, Bar.close)
        .where(
            Bar.code.in_([BENCH, *NAMES]),
            Bar.trade_date.in_(days),
            Bar.volume > 0,
            Bar.updated_at <= now,
        )
        .order_by(Bar.trade_date)
    )
    panel: dict[str, list[float]] = {code: [] for code in (BENCH, *NAMES)}
    for code, price in bars:
        panel[code].append(float(price))
    result["prices"] = compare(panel)
    if (
        result["prices"]
        and result["breadth"]
        and summary
        and summary[1]
        and summary[1].tzinfo
    ):
        result["stocks"] = stock_panel(STOCKS, days, (summary[1], now))
    return result
