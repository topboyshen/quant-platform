"""Strictly dated membership, quote windows and matched-stock feature summaries."""

from __future__ import annotations

import csv
import json
import math
import re
import sys
from array import array
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import accumulate
from pathlib import Path

from qp.research.personal.market import Date
from qp.research.personal.report import Row

from . import PROTOCOL
from .prepare import FILES, START, STOCK, STOP, sha


def dated(s: str) -> Date:
    day = Date.fromisoformat(s)
    if str(day) != s:
        raise ValueError("noncanonical date")
    return day


def records(file: Path, fields: list[str]) -> Iterator[list[str]]:
    with file.open(encoding="utf-8-sig", newline="") as f:
        rows = csv.reader(f, strict=True)
        if next(rows, None) != fields:
            raise ValueError("wrong fields")
        for row in rows:
            if len(row) != len(fields) or any(not x or x != x.strip() for x in row):
                raise ValueError("malformed record")
            yield row


def classes(file: Path, through: Date) -> dict[Date, dict[str, str]]:
    labels: dict[Date, dict[str, str]] = defaultdict(dict)
    for published, c, group in records(file, ["published", "code", "industry"]):
        d = dated(published)
        if (
            d > through
            or not STOCK.fullmatch(c)
            or not re.fullmatch(r"[0-9]{2}", group)
            or group == "00"
            or c in labels[d]
        ):
            raise ValueError("late, invalid or duplicate classification")
        labels[d][c] = group
    if not labels:
        raise ValueError("empty classification")
    return dict(labels)


def weights(file: Path, calendar: set[Date]) -> dict[Date, dict[str, float]]:
    snapshots: dict[Date, dict[str, float]] = defaultdict(dict)
    for stamp, symbol, value in records(file, ["date", "symbol", "weight"]):
        day = dated(stamp)
        code = symbol[:6]
        weight = float(value)
        if (
            not re.fullmatch(r"(?:(?:60|68)[0-9]{4}\.SH|(?:00|30)[0-9]{4}\.SZ)", symbol)
            or day not in calendar
            or code in snapshots[day]
            or not 0 <= weight <= 100
        ):
            raise ValueError("misdated, invalid or duplicate weight")
        snapshots[day][code] = weight
    if not snapshots:
        raise ValueError("empty index history")
    return dict(snapshots)


def recent(dates: Sequence[Date], latest: Date, today: Date, age: int) -> Date | None:
    index = bisect_right(dates, latest) - 1
    if index < 0 or (today - dates[index]).days > age:
        return None
    return dates[index]


@dataclass(frozen=True)
class Member:
    code: str
    weight: float
    series: Series | None


class Series:
    """No future observation enters either prefix. Missing quotes invalidate the full 80-day window."""

    def __init__(self, price: array[float], amount: array[float]):
        if len(price) != len(amount) or not price:
            raise ValueError("invalid series")
        self.price = price
        self.gaps = array("I", [0])
        for a, b in zip(price, amount, strict=True):
            if math.isinf(a) or math.isinf(b) or a < 0 or b < 0:
                raise ValueError("invalid price or amount")
            self.gaps.append(self.gaps[-1] + int(not (a > 0 and b > 0)))
        self.closes = array("d", accumulate((x if x > 0 else 0.0 for x in price), initial=0.0))
        self.traded = array("d", accumulate((x if x > 0 else 0.0 for x in amount), initial=0.0))

    def valid(self, i: int) -> bool:
        return 79 <= i < len(self.price) and self.gaps[i + 1] == self.gaps[i - 79]

    def return_at(self, start: int, stop: int) -> float | None:
        if (
            start < 0
            or stop >= len(self.price)
            or not start < stop
            or any(self.gaps[j + 1] != self.gaps[j] for j in (start, stop))
        ):
            return None
        return self.price[stop] / self.price[start] - 1


def read_array(f: object, count: int) -> array[float]:
    block = array("f")
    block.fromfile(f, count)  # type: ignore[arg-type]
    if sys.byteorder != "little":
        block.byteswap()
    return block


@dataclass
class Stocks:
    dates: list[Date]
    prices: dict[str, Series]
    labels: dict[Date, dict[str, str]]
    index: dict[Date, dict[str, float]]
    manifest: Row
    pin: str

    @classmethod
    def read(cls, root: Path, pin: str) -> Stocks:
        m = root / "manifest.json"
        if sha(m) != pin:
            raise ValueError("unexpected stock input digest")
        meta = json.loads(m.read_bytes())
        if (
            meta["format"] != "qp.industry.inputs.v1"
            or meta["protocol"] != PROTOCOL
            or not re.fullmatch("[a-z0-9]{32}", meta["revision"])
            or meta["files"] != {name: sha(root / name) for name in FILES}
        ):
            raise ValueError("unverified stock tape")
        dates = [dated(s) for s in (root / "calendar.txt").read_text(encoding="ascii").splitlines()]
        codes = (root / "symbols.txt").read_text(encoding="ascii").splitlines()
        if (
            not dates
            or not codes
            or dates != sorted(set(dates))
            or codes != sorted(set(codes))
            or len(codes) != meta["symbols"]
            or len(dates) != meta["days"]
            or any(not STOCK.fullmatch(s) for s in codes)
            or str(dates[0]) != START
            or str(dates[-1]) != STOP
            or (root / "quotes.bin").stat().st_size != len(dates) * len(codes) * 8
        ):
            raise ValueError("misaligned stock panel")
        labels = classes(root / "classifications.csv", dates[-1])
        index = weights(root / "weights.csv", set(dates))
        with (root / "quotes.bin").open("rb") as f:
            prices = {c: Series(read_array(f, len(dates)), read_array(f, len(dates))) for c in codes}
        if sha(m) != pin or any(sha(root / name) != meta["files"][name] for name in FILES):
            raise ValueError("stock tape changed during load")
        return cls(dates, prices, labels, index, meta, pin)


def members(stocks: Stocks, published: Date, snapshot: Date) -> dict[str, list[Member]]:
    labels = stocks.labels[published]
    result: dict[str, list[Member]] = defaultdict(list)
    for code, weight in sorted(stocks.index[snapshot].items()):
        if code in labels:
            result[labels[code]].append(Member(code, weight, stocks.prices.get(code)))
    return dict(result)


def effective(
    day: Date, weight_ceiling: Date, label_dates: Sequence[Date], weight_dates: Sequence[Date]
) -> tuple[Date | None, Date | None]:
    return (
        recent(label_dates, Date.fromordinal(day.toordinal() - 1), day, 366),
        recent(weight_dates, weight_ceiling, day, 75),
    )
