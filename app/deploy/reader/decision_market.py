"""Read-only market context for an already verified scheduled closing brief."""

from __future__ import annotations

import datetime as dt
import itertools
import json
import math
import re
from pathlib import Path
from typing import Any

from qp.market import trading_calendar as calendar
from qp.models.market import MarketSummary
from qp.models.signals import RotationShadowBar as Bar
from qp.research.industry import GROUPS
from qp.research.industry.members import effective
from qp.research.leaders import MIN_MEMBERS, SEATS
from qp.research.trend.signals import BENCH
from sqlalchemy import select
from sqlalchemy.orm import Session

STOCKS = Path("/var/lib/qp-decision/published/stocks.json")
NAMES = dict(GROUPS.values())
Row = dict[str, Any]


def indicators(prices: list[float]) -> tuple[float, float]:
    return prices[-1] / prices[-61] - 1, prices[-1] / (math.fsum(prices[-60:]) / 60) - 1


def compare(prices: dict[str, list[float]]) -> Row | None:
    """Five trailing 60-session comparisons. Never rank a partial panel."""
    if prices.keys() != {BENCH, *NAMES}:
        return None
    for values in prices.values():
        if len(values) != 65 or not all(math.isfinite(x) and x > 0 for x in values):
            return None
        # A raw ETF split must not become an apparent leader or a market crash.
        if any(not 0.75 <= b / a <= 1.40 for a, b in itertools.pairwise(values)):
            return None
    bench = [indicators(prices[BENCH][:end]) for end in range(61, 66)]
    sectors = []
    for code, name in NAMES.items():
        series = [indicators(prices[code][:end]) for end in range(61, 66)]
        leads = [
            gap > 0 and ret > base[0]
            for (ret, gap), base in zip(series, bench, strict=True)
        ]
        ret, gap = series[-1]
        sectors.append(
            {
                "code": code,
                "name": name,
                "ret": ret,
                "gap": gap,
                "days": sum(leads),
                "strong": leads[-1] and sum(leads) >= 3,
            }
        )
    sectors.sort(key=lambda r: (-r["ret"], r["code"]))
    return {"ret": bench[-1][0], "gap": bench[-1][1], "sectors": sectors}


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
        if (
            type(value["version"]) is not int
            or value["version"] != 1
            or value["day"] != str(days[-1])
            or not re.fullmatch("[a-z0-9]{32}", value["revision"])
        ):
            return None
        pub, stamp = (
            dt.date.fromisoformat(value[k]) for k in ("published", "snapshot")
        )
        if str(pub) != value["published"] or str(stamp) != value["snapshot"]:
            return None
        if effective(days[-1], days[-6], [pub], [stamp]) != (pub, stamp):
            return None
        groups: dict[str, Row] = {}
        codes: set[str] = set()
        for row in value["groups"]:
            code = row["code"]
            if code not in NAMES or code in groups:
                return None
            counts = {k: row[k] for k in ("above", "n", "members", "eligible")}
            if (
                not all(type(v) is int for v in counts.values())
                or not 0 <= row["above"] <= row["n"] <= row["members"]
                or not 0 <= row["eligible"] <= row["n"]
            ):
                return None
            share = row["breadth"]
            if share is not None and (
                type(share) not in (int, float)
                or row["n"] < 8
                or 10 * row["n"] < 7 * row["members"]
                or not math.isclose(share, row["above"] / row["n"])
            ):
                return None
            if not isinstance(row["picks"], list):
                return None
            picks = []
            for pick in row["picks"]:
                symbol = pick["code"]
                if (
                    not re.fullmatch(r"(00|60)[0-9]{4}", symbol)
                    or symbol in codes
                    or not isinstance(pick["name"], str)
                    or not pick["name"].isprintable()
                    or not pick["name"].strip()
                    or len(pick["name"]) > 24
                    or not all(
                        type(pick[k]) in (int, float)
                        and math.isfinite(pick[k])
                        and pick[k] > -1
                        for k in ("early", "late")
                    )
                ):
                    return None
                codes.add(symbol)
                picks.append({k: pick[k] for k in ("name", "code", "early", "late")})
            if picks and (
                share is None
                or len(picks) != SEATS
                or row["eligible"] < MIN_MEMBERS
                or sorted(picks, key=lambda p: (-p["early"], p["code"])) != picks
            ):
                return None
            groups[code] = dict(**counts, breadth=share, picks=picks)
        if groups.keys() != NAMES.keys():
            return None
        return {"published": str(pub), "snapshot": str(stamp), "groups": groups}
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
