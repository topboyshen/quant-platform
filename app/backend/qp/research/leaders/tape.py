"""Immutable inputs. Quotes are in mills of CNY. A stock and an ETF never share an identifier."""

from __future__ import annotations

import json
import math
import re
from array import array
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from qp.research.industry import BY_CODE
from qp.research.industry.members import Stocks, dated, read_array, records
from qp.research.industry.prepare import sha
from qp.research.personal.market import Date, Market

from . import PROTOCOL
from .prepare import FEATURES, FILES


@dataclass(frozen=True, slots=True)
class Distribution:
    cash: Decimal
    bonus: Decimal
    capital: Decimal
    known: bool
    conversion: bool = False


@dataclass(frozen=True, slots=True)
class Quote:
    opening: int
    close: int
    adjusted: float

    @property
    def adjusted_open(self) -> float:
        return self.adjusted * self.opening / self.close


def stock_price(value: float, factor: float) -> int:
    raw = value * 100 / factor
    if raw <= 0 or not math.isfinite(raw) or abs(round(raw) - raw) > 0.04 or round(raw) == 0:
        raise ValueError("unreliable raw price tick")
    return round(raw) * 10


@dataclass
class Prices:
    opening: array[float]
    close: array[float]
    factor: array[float]
    volume: array[float]

    def quote(self, i: int, adj: float) -> Quote | None:
        fields = (self.opening[i], self.close[i], self.factor[i], self.volume[i], adj)
        if any(x < 0 or math.isinf(x) for x in fields):
            raise ValueError("invalid quote")
        if not all(x > 0 for x in fields):
            return None
        return Quote(stock_price(fields[0], fields[2]), stock_price(fields[1], fields[2]), adj)


def company_names(root: Path, stocks: Stocks) -> dict[tuple[Date, str], tuple[str, bool]]:
    names = {}
    for stamp, c, title, conflict in records(root / "names.csv", ["published", "code", "name", "conflict"]):
        day = dated(stamp)
        if (
            c not in stocks.labels.get(day, {})
            or (day, c) in names
            or conflict not in ("0", "1")
            or not re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9*·().-]{1,24}", title)
            or title[0] in ".-"
        ):
            raise ValueError("invalid or repeated title")
        names[day, c] = (title, conflict == "1")
    if len(names) != sum(len(v) for v in stocks.labels.values()):
        raise ValueError("incomplete names")
    return names


def distributions(root: Path, stocks: Stocks, market: Market) -> dict[tuple[int, str], Distribution]:
    index = {d: i for i, d in enumerate(stocks.dates)}
    result = {}
    for line in records(root / "actions.csv", ["day", "code", "record", "notice", "cash", "bonus", "capital", "parts"]):
        stamp, code, record, notice, *values, parts = line
        day = dated(stamp)
        i = index[day]
        rates = [Decimal(s) for s in values]
        if (
            i < 1
            or dated(record) != stocks.dates[i - 1]
            or not code.startswith(("00", "60"))
            or code not in stocks.prices
            or (i, code) in result
            or not parts.isdigit()
            or int(parts) < 1
            or any(not v.is_finite() or v < 0 or v > 100 for v in rates)
            or not any(rates)
        ):
            raise ValueError("invalid or duplicate stock action")
        result[i, code] = Distribution(rates[0], rates[1], rates[2], dated(notice) < day)
    zero = Decimal(0)
    for day, actions in market.actions.items():
        for item in actions:
            if item.code not in BY_CODE:
                continue
            key = index[day], item.code
            if key in result or item.value <= 0 or item.kind not in ("dividend", "split_or_conversion"):
                raise ValueError("ambiguous ETF ex date")
            value = Decimal(str(item.value))
            result[key] = (
                Distribution(value, zero, zero, True)
                if item.kind == "dividend"
                else Distribution(zero, zero, value - 1, True, True)
            )
    return result


@dataclass
class Tape:
    stocks: Stocks
    market: Market
    names: dict[tuple[Date, str], tuple[str, bool]]
    prices: dict[str, Prices]
    actions: dict[tuple[int, str], Distribution]
    pin: str
    cache: dict[tuple[int, str], Quote | None] = field(default_factory=dict, repr=False)

    @classmethod
    def read(cls, root: Path, pin: str, stocks: Stocks, market: Market) -> Tape:
        m = root / "manifest.json"
        if sha(m) != pin:
            raise ValueError("unexpected execution digest")
        meta = json.loads(m.read_bytes())
        n = len(stocks.dates)
        codes = sorted(stocks.prices)
        if (
            meta["format"] != "qp.leaders.inputs.v1"
            or meta["protocol"] != PROTOCOL
            or meta["stocks"] != stocks.pin
            or meta["revision"] != stocks.manifest["revision"]
            or meta["days"] != n
            or meta["symbols"] != len(codes)
            or meta["features"] != list(FEATURES)
            or meta["files"] != {k: sha(root / k) for k in FILES}
            or (root / "market.bin").stat().st_size != n * len(codes) * 16
        ):
            raise ValueError("unverified or misaligned execution inputs")
        names = company_names(root, stocks)
        actions = distributions(root, stocks, market)
        with (root / "market.bin").open("rb") as f:
            prices = {c: Prices(read_array(f, n), read_array(f, n), read_array(f, n), read_array(f, n)) for c in codes}
        if sha(m) != pin or any(sha(root / k) != meta["files"][k] for k in FILES):
            raise ValueError("execution inputs changed")
        return cls(stocks, market, names, prices, actions, pin)

    def stamp(self, i: int) -> str:
        if i < 0 or i >= len(self.stocks.dates):
            raise ValueError("outside calendar")
        return str(self.stocks.dates[i])

    def quote(self, i: int, code: str) -> Quote | None:
        key = i, code
        if key not in self.cache:
            if i < 0 or i >= len(self.stocks.dates):
                raise ValueError("outside calendar")
            if code in BY_CODE:
                bar = self.market.bars[self.stocks.dates[i]].get(code)
                q = (
                    Quote(round(bar.opening * 1000), round(bar.close * 1000), bar.adjusted_close)
                    if bar and bar.volume > 0
                    else None
                )
            else:
                series = self.stocks.prices[code]
                q = self.prices[code].quote(i, series.price[i]) if series.gaps[i] == series.gaps[i + 1] else None
            self.cache[key] = q
        return self.cache[key]
