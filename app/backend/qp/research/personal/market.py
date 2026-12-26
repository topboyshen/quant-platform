"""Separate selection (adjusted closes) from execution (unadjusted daily bars)."""

from __future__ import annotations

import calendar
import datetime as dt
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from qp.research.freeze import open_frozen_dataset
from qp.research.freeze.schema import date_visible_at

CST = ZoneInfo("Asia/Shanghai")
Date = dt.date


@dataclass(frozen=True, slots=True)
class Bar:
    opening: float
    close: float
    adjusted_open: float
    adjusted_close: float
    volume: float
    amount: float
    locked: bool = False


@dataclass(frozen=True, slots=True)
class Action:
    code: str
    kind: str
    value: float
    confidence: str


@dataclass
class Market:
    manifest: str
    names: dict[str, str]
    sessions: list[Date]
    bars: dict[Date, dict[str, Bar]]
    actions: dict[Date, list[Action]]
    signals: dict[Date, tuple[Date, list[str]]]
    complete_months: dict[str, list[Date]]


def rank(days: list[Date], bars: dict[Date, dict[str, Bar]], index: int) -> tuple[Date, list[str]]:
    """250 sessions ending at the previous close. Never interpolate a missing price."""
    if not 251 <= index < len(days) or any(
        a >= b for a, b in zip(days[index - 251 : index], days[index - 250 : index + 1], strict=True)
    ):
        raise ValueError("insufficient history before execution")
    history = days[index - 251 : index]
    scores = []
    for code, bar in bars[history[-1]].items():
        if any(code not in bars[d] for d in history):
            continue
        if math.fsum(bars[d][code].amount for d in history[-20:]) / 20 < 5_000_000:
            continue
        scores.append((bar.adjusted_close / bars[history[0]][code].adjusted_close - 1, code))
    if len(scores) < 8:
        raise ValueError(f"fewer than eight eligible ETFs on {history[-1]}")
    return history[-1], [c for _, c in sorted(scores, reverse=True)]


def _check_day(day: Date, visible: dt.datetime) -> None:
    if (
        not isinstance(visible, dt.datetime)
        or visible.tzinfo is None
        or visible.astimezone(CST).date() != day
        or visible > date_visible_at(day)
    ):
        raise ValueError(f"unverified observation date {day}")


def load_market(root: Path, expected_digest: str, *, history_sessions: int = 251, rank_signals: bool = True) -> Market:
    """Load checked bars. Daily studies may supply their own eligibility clock."""
    if history_sessions < 251:
        raise ValueError("insufficient warm-up")
    frozen = open_frozen_dataset(root, verify=True)
    if frozen.manifest_sha256 != expected_digest:
        raise ValueError("unexpected frozen manifest")
    instruments = frozen.read_table("instruments").to_pylist()
    names = {x["code"]: x["name"] or x["code"] for x in instruments}
    if len(names) != len(instruments) or any(not re.fullmatch(r"[0-9]{6}", c) for c in names):
        raise ValueError("invalid instrument code")
    scope = frozen.manifest["parameters"]["research_window"]
    begin, end = Date.fromisoformat(scope["start"]), Date.fromisoformat(scope["end"])
    cal = sorted(
        (r for r in frozen.read_table("calendar").to_pylist() if begin.replace(day=1) <= r["date"] <= end),
        key=lambda r: r["date"],
    )
    if (
        not cal
        or cal[0]["date"] > begin
        or cal[-1]["date"] != end
        or any(x["date"] != cal[0]["date"] + dt.timedelta(days=i) for i, x in enumerate(cal))
    ):
        raise ValueError("calendar is empty or not continuous")
    for row in cal:
        _check_day(row["date"], row["visible_at"])
    sessions = [row["date"] for row in cal if row["is_open"] and row["date"] >= begin]
    partial_start = any(row["date"] < begin and row["is_open"] for row in cal)
    if not sessions:
        raise ValueError("no open sessions")
    months: dict[str, list[Date]] = defaultdict(list)
    for day in sessions:
        last = calendar.monthrange(day.year, day.month)[1]
        if (
            cal[0]["date"] <= day.replace(day=1)
            and day.replace(day=last) <= end
            and not (partial_start and day.replace(day=1) == begin.replace(day=1))
        ):
            months[str(day)[:7]].append(day)
    if len(months) < 12 or any(
        a.year * 12 + a.month + 1 != b.year * 12 + b.month
        for a, b in zip([ds[0] for ds in months.values()], [ds[0] for ds in months.values()][1:], strict=False)
    ):
        raise ValueError("need twelve consecutive complete months")
    bars: dict[Date, dict[str, Bar]] = defaultdict(dict)
    cols = [
        "code",
        "date",
        "raw_open",
        "raw_high",
        "raw_low",
        "raw_close",
        "raw_volume",
        "raw_amount",
        "adj_open",
        "adj_close",
        "has_adjust_record",
        "visible_at",
    ]
    quotes = frozen.read_table("bars_adjusted").select(cols).to_pylist()
    # The original signal uses 251 closes. Two-day confirmation needs one more.
    history = sorted(
        row["date"]
        for row in quotes
        if row["code"] == "510300" and row["date"] < sessions[0] and (row["raw_volume"] or 0) > 0
    )[-history_sessions:]
    relevant = set(history + sessions)
    for row in quotes:
        if row["date"] not in relevant:
            continue
        d, c = row["date"], row["code"]
        if c not in names or c in bars[d]:
            raise ValueError("unexpected or repeated quote")
        _check_day(d, row["visible_at"])
        if row["has_adjust_record"] is not True:
            raise ValueError(f"raw fallback cannot substitute for a signal price {d} {c}")
        op, hi, lo, close, vol, amount, adj, mark = (row[k] for k in cols[2:-2])
        if not all(x is not None and math.isfinite(x) and x > 0 for x in [op, hi, lo, close, adj, mark]):
            raise ValueError(f"invalid price {d} {c}")
        if not lo <= min(op, close) <= max(op, close) <= hi or not all(
            math.isfinite(x) and x >= 0 for x in (vol or 0, amount or 0)
        ):
            raise ValueError(f"invalid OHLCV {d} {c}")
        bars[d][c] = Bar(op, close, adj, mark, vol or 0, amount or 0, hi == lo)
    # The historical package uses the benchmark calendar before the archived exchange calendar begins.
    days = history + sessions
    if any(not bars[d] for d in sessions):
        raise ValueError("open day with no prices")
    indices = {day: i for i, day in enumerate(sessions)}
    groups = list(months.values())
    needed = set(range(0, len(sessions), 20))
    for i in range(len(groups) - 11):
        needed.update(range(indices[groups[i][0]], indices[groups[i + 11][-1]] + 1, 20))
    signals = {sessions[i]: rank(days, bars, len(history) + i) for i in sorted(needed)} if rank_signals else {}
    actions: dict[Date, list[Action]] = defaultdict(list)
    seen = set()
    for row in frozen.read_table("corporate_actions").to_pylist():
        day, code, kind = row["ex_date"], row["code"], row["type"]
        if day < sessions[0] or day > sessions[-1]:
            continue
        _check_day(day, row["visible_at"])
        if (day, code, kind) in seen or day not in indices or code not in names:
            raise ValueError("duplicate or off-calendar corporate action")
        seen.add((day, code, kind))
        if kind not in {"dividend", "split_or_conversion"}:
            raise ValueError(f"unresolved corporate action on {day}")
        value = row["dividend" if kind == "dividend" else "price_ratio"]
        if value is None or not math.isfinite(value) or value <= 0:
            raise ValueError("invalid action terms")
        actions[day].append(Action(code, kind, value, row["confidence"] or "unknown"))
    return Market(expected_digest, names, sessions, dict(bars), dict(actions), signals, dict(months))
