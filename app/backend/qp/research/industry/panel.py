"""Aggregate only the industry memberships and index observations visible at each close."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from qp.research.personal.market import Date
from qp.research.personal.report import Row
from qp.research.trend.signals import digest

from . import GROUPS
from .members import Member, Stocks, effective, members


@dataclass
class Profile:
    # Amount is never interpreted as creations, redemptions or capital inflow.
    valid: list[Member] = field(default_factory=list)
    above: int = 0
    prior: int = 0
    advances: int = 0
    declines: int = 0
    total: float = 0.0
    weighted: float = 0.0
    latest: float = 0.0
    earlier: float = 0.0
    weight: float = 0.0


def profile(group: list[Member], i: int) -> Profile:
    a = Profile()
    for item in group:
        series = item.series
        if series is None or not series.valid(i):
            continue
        a.valid.append(item)
        price = series.price
        closes, amount = series.closes, series.traded
        a.above += int(price[i] * 60 > closes[i + 1] - closes[i - 59])
        a.prior += int(price[i - 20] * 60 > closes[i - 19] - closes[i - 79])
        a.advances += int(price[i] > price[i - 1])
        a.declines += int(price[i] < price[i - 1])
        change = price[i] / price[i - 20] - 1.0
        a.total += change
        a.weighted += item.weight * change
        a.weight += item.weight
        a.latest += amount[i + 1] - amount[i - 19]
        a.earlier += amount[i - 19] - amount[i - 39]
    return a


def summarize(group: str, roster: list[Member], p: Profile, now: float, prev: float, blocked: str | None) -> Row:
    n = len(p.valid)
    expected = len(roster)
    weight = math.fsum(m.weight for m in roster)
    cause = blocked
    if not cause:
        if n < 8:
            cause = "too_few"
        elif 10 * n < 7 * expected:
            cause = "low_count_coverage"
        elif p.weight <= 0 or p.weight < 0.7 * weight:
            cause = "low_weight_coverage"
        elif min(now, prev, p.latest, p.earlier) <= 0:
            cause = "no_turnover"
    good = cause is None
    ew = p.total / n if good else None
    cap = p.weighted / p.weight if good else None
    share = p.latest / now if good else None
    old = p.earlier / prev if good else None
    widening = diffusion = active = narrow = None
    if ew is not None and cap is not None and share is not None and old is not None:
        widening = p.above > p.prior
        diffusion = 2 * p.above > n and widening and ew > 0 and ew >= cap
        active = share > old
        narrow = cap > 0 and cap > ew and 2 * p.above <= n
    return dict(
        group=group,
        reason=cause,
        members=expected,
        n=n,
        expected_weight=weight,
        weight=p.weight,
        advances=p.advances,
        declines=p.declines,
        unchanged=n - p.advances - p.declines,
        above=p.above,
        above_before=p.prior,
        breadth=p.above / n if good else None,
        prior_breadth=p.prior / n if good else None,
        ew20=ew,
        weighted20=cap,
        share=share,
        prior_share=old,
        widening=widening,
        diffusion=diffusion,
        active=active,
        narrow=narrow,
        members_sha256=digest([m.code for m in p.valid]),
    )


def coverage(
    stocks: Stocks,
    i: int,
    publications: list[Date],
    observations: list[Date],
    cache: dict[tuple[Date, Date], dict[str, list[Member]]],
) -> tuple[Row, dict[str, list[Member]]]:
    if i < 79:
        raise ValueError("80 prices required")
    day = stocks.dates[i]
    pub, snap = effective(day, stocks.dates[i - 5], publications, observations)
    frame = stocks.index[snap] if snap is not None else {}
    weight = math.fsum(frame.values())
    groups: dict[str, list[Member]] = {}
    if pub is not None and snap is not None:
        pair = (pub, snap)
        if pair not in cache:
            cache[pair] = members(stocks, pub, snap)
        groups = cache[pair]
    matched = math.fsum(m.weight for g in groups.values() for m in g)
    reason = None
    if pub is None:
        reason = "no_current_classification"
    elif snap is None:
        reason = "no_current_index"
    elif len(frame) < 2500 or not 85 <= weight <= 102:
        reason = "index_coverage"
    elif matched < 0.85 * weight:
        reason = "label_coverage"
    c = dict(
        day=str(day),
        published=str(pub) if pub else None,
        snapshot=str(snap) if snap else None,
        total=len(frame),
        weight=weight,
        classified=sum(map(len, groups.values())),
        matched=matched,
        reason=reason,
    )
    return c, groups


def combined(group: str, buckets: dict[str, list[Member]]) -> list[Member]:
    return [m for major in group.split("+") for m in buckets.get(major, [])]


@dataclass
class Panel:
    coverage: list[Row] = field(default_factory=list)
    industries: list[Row] = field(default_factory=list)
    lookup: dict[Date, dict[str, Row]] = field(default_factory=dict)
    cohorts: dict[tuple[Date, str], list[Member]] = field(default_factory=dict)


def build_panel(stocks: Stocks) -> Panel:
    result = Panel()
    dates = sorted(stocks.labels)
    weights = sorted(stocks.index)
    cache: dict[tuple[Date, Date], dict[str, list[Member]]] = {}
    streaks: dict[str, int] = {}
    for i, day in enumerate(stocks.dates):
        if str(day) < "2019-12-02":
            continue
        cov, groups = coverage(stocks, i, dates, weights, cache)
        raw = {g: profile(v, i) for g, v in groups.items()}
        now = math.fsum(x.latest for x in raw.values())
        old = math.fsum(x.earlier for x in raw.values())
        cov.update(valid=sum(len(x.valid) for x in raw.values()), amount20=now, prior_amount20=old)
        result.coverage.append(cov)
        lookup = {}
        runs = {}
        for group in sorted(groups.keys() | GROUPS.keys()):
            bucket = combined(group, groups)
            p = raw[group] if group in raw else profile(bucket, i)
            summary = summarize(group, bucket, p, now, old, cov["reason"])
            runs[group] = streaks.get(group, 0) + 1 if summary["diffusion"] else 0
            row = {
                "day": cov["day"],
                "published": cov["published"],
                "snapshot": cov["snapshot"],
                **summary,
                "streak": runs[group],
            }
            lookup[group] = row
            if str(day) >= "2020-01-02":
                result.industries.append(row)
            if group in GROUPS and summary["reason"] is None:
                result.cohorts[day, group] = p.valid
        streaks = runs
        result.lookup[day] = lookup
    return result


def forward(stocks: Stocks, bucket: list[Member], start: int, stop: int) -> Row:
    """Separate descriptive, non-executable return of the exact cohort held fixed at t."""
    matched = []
    for m in bucket:
        value = m.series.return_at(start, stop) if m.series else None
        if value is not None:
            matched.append((value, m.weight))
    total = math.fsum(w for _, w in matched)
    return dict(
        stock_count=len(bucket),
        stock_matched=len(matched),
        stock_ew=math.fsum(x for x, _ in matched) / len(matched) if matched else None,
        stock_cap=math.fsum(x * w for x, w in matched) / total if total else None,
    )
