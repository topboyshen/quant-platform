"""A2 regression tests: Tencent qfq pagination must keep one price basis.

Reproduces the 2026-12-22 review findings:
- a 651-row history whose older page only had unadjusted ``day`` rows merged
  raw 100 into an adjusted series of 90 (a fake 10% drop) and passed;
- an older page returning a duplicate date beyond its cursor overwrote the
  newer adjusted close (90 -> 110) and passed.
"""

from __future__ import annotations

import datetime as dt

import pytest

from qp.research.natural import NaturalBuildError, NaturalSourceError
from qp.research.natural import builder as b
from qp.research.natural.service import build_daily_natural_dataset
from qp.signals.universe import Target

CODE = "510300"
SYMBOL = "sh510300"


def _weekdays(start: dt.date, end: dt.date) -> list[dt.date]:
    days: list[dt.date] = []
    day = start
    while day <= end:
        if day.weekday() < 5:
            days.append(day)
        day += dt.timedelta(days=1)
    return days


def _make_days(count: int) -> list[dt.date]:
    return _weekdays(dt.date(2020, 1, 2), dt.date(2040, 12, 31))[:count]


def _row(day: dt.date, price: float) -> list[str]:
    return [day.isoformat(), *([str(price)] * 4), "1000"]


class _FakeResp:
    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


def _param_parts(params: dict[str, str]) -> tuple[str, str, str, str, str, str]:
    parts = params["param"].split(",")
    symbol, period, start_text, end_text, count_text, *rest = parts
    return symbol, period, start_text, end_text, count_text, rest[0] if rest else ""


def _raw_page(symbol: str, days: list[dt.date], price: float = 100.0) -> _FakeResp:
    return _FakeResp({"data": {symbol: {"day": [_row(day, price) for day in days]}}})


@pytest.mark.parametrize("count", [649, 650, 651, 1301])
def test_qfq_pagination_row_counts_keep_boundaries_and_prices(count):
    days = _make_days(count)
    start, end = days[0], days[-1]

    def fake(url, *, params=None, **kwargs):
        symbol, _period, _start, end_text, count_text, _suffix = _param_parts(params)
        if url == b.TENCENT_RAW_URL:
            return _raw_page(symbol, days)
        eligible = [day for day in days if day <= dt.date.fromisoformat(end_text)]
        page = eligible[-min(int(count_text), len(eligible)) :]
        return _FakeResp({"data": {symbol: {"qfqday": [_row(day, 90.0) for day in page]}}})

    raw, qfq = b.fetch_tencent_bars(CODE, start, end, fetch_fn=fake)
    assert set(raw) == set(qfq) == set(days)
    assert len(raw) == count and len(qfq) == count
    assert raw[days[0]].close == 100.0 and raw[days[-1]].close == 100.0
    assert qfq[days[0]].close == 90.0 and qfq[days[-1]].close == 90.0
    bars = b.effective_bars(raw, qfq)
    assert len(bars) == count
    assert bars[days[0]].close == 90.0 and bars[days[-1]].close == 90.0


def test_qfq_pagination_accepts_different_adjustment_levels_across_pages():
    days = _make_days(1301)
    start, end = days[0], days[-1]
    newer = set(days[651:])

    def fake(url, *, params=None, **kwargs):
        symbol, _period, _start, end_text, count_text, _suffix = _param_parts(params)
        if url == b.TENCENT_RAW_URL:
            return _raw_page(symbol, days)
        eligible = [day for day in days if day <= dt.date.fromisoformat(end_text)]
        page = eligible[-min(int(count_text), len(eligible)) :]
        rows = [_row(day, 90.0 if day in newer else 80.0) for day in page]
        return _FakeResp({"data": {symbol: {"qfqday": rows}}})

    raw, qfq = b.fetch_tencent_bars(CODE, start, end, fetch_fn=fake)
    assert set(raw) == set(qfq) == set(days)
    assert qfq[days[0]].close == 80.0
    assert qfq[days[650]].close == 80.0
    assert qfq[days[651]].close == 90.0
    assert qfq[days[-1]].close == 90.0


def test_qfq_pagination_accepts_all_day_when_equivalent_to_raw():
    days = _make_days(651)
    start, end = days[0], days[-1]

    def fake(url, *, params=None, **kwargs):
        symbol, _period, _start, end_text, count_text, _suffix = _param_parts(params)
        if url == b.TENCENT_RAW_URL:
            return _raw_page(symbol, days)
        eligible = [day for day in days if day <= dt.date.fromisoformat(end_text)]
        page = eligible[-min(int(count_text), len(eligible)) :]
        return _FakeResp({"data": {symbol: {"day": [_row(day, 100.0) for day in page]}}})

    raw, qfq = b.fetch_tencent_bars(CODE, start, end, fetch_fn=fake)
    assert set(raw) == set(qfq) == set(days)
    assert qfq[days[0]].close == 100.0 and qfq[days[-1]].close == 100.0


def test_qfq_pagination_rejects_all_day_when_not_equivalent_to_raw():
    days = _make_days(651)
    start, end = days[0], days[-1]

    def fake(url, *, params=None, **kwargs):
        symbol, _period, _start, end_text, count_text, _suffix = _param_parts(params)
        if url == b.TENCENT_RAW_URL:
            return _raw_page(symbol, days)
        eligible = [day for day in days if day <= dt.date.fromisoformat(end_text)]
        page = eligible[-min(int(count_text), len(eligible)) :]
        return _FakeResp({"data": {symbol: {"day": [_row(day, 90.0) for day in page]}}})

    with pytest.raises(NaturalSourceError) as excinfo:
        b.fetch_tencent_bars(CODE, start, end, fetch_fn=fake)
    message = str(excinfo.value)
    assert CODE in message and "day" in message
    assert days[0].isoformat() in message or days[-1].isoformat() in message


def test_qfq_pagination_rejects_mixed_day_page_after_qfq_pages():
    days = _make_days(651)
    start, end = days[0], days[-1]

    def fake(url, *, params=None, **kwargs):
        symbol, _period, _start, end_text, count_text, _suffix = _param_parts(params)
        if url == b.TENCENT_RAW_URL:
            return _raw_page(symbol, days)
        if end_text == end.isoformat():
            return _FakeResp({"data": {symbol: {"qfqday": [_row(day, 90.0) for day in days[1:]]}}})
        return _FakeResp({"data": {symbol: {"day": [_row(days[0], 100.0)]}}})

    with pytest.raises(NaturalSourceError) as excinfo:
        b.fetch_tencent_bars(CODE, start, end, fetch_fn=fake)
    message = str(excinfo.value)
    assert CODE in message and "basis" in message
    assert days[0].isoformat() in message


def test_qfq_pagination_rejects_row_beyond_page_cursor():
    days = _make_days(651)
    start, end = days[0], days[-1]

    def fake(url, *, params=None, **kwargs):
        symbol, _period, _start, end_text, count_text, _suffix = _param_parts(params)
        if url == b.TENCENT_RAW_URL:
            return _raw_page(symbol, days)
        if end_text == end.isoformat():
            return _FakeResp({"data": {symbol: {"qfqday": [_row(day, 90.0) for day in days[1:]]}}})
        rows = [_row(days[0], 90.0), _row(days[1], 110.0)]
        return _FakeResp({"data": {symbol: {"qfqday": rows}}})

    with pytest.raises(NaturalSourceError) as excinfo:
        b.fetch_tencent_bars(CODE, start, end, fetch_fn=fake)
    message = str(excinfo.value)
    assert CODE in message and "cursor" in message
    assert days[1].isoformat() in message


def test_qfq_pagination_rejects_conflicting_duplicate_in_page():
    days = _make_days(651)
    start, end = days[0], days[-1]
    duplicate_day = days[200]

    def fake(url, *, params=None, **kwargs):
        symbol, _period, _start, end_text, count_text, _suffix = _param_parts(params)
        if url == b.TENCENT_RAW_URL:
            return _raw_page(symbol, days)
        if end_text == end.isoformat():
            rows = [_row(day, 90.0) for day in days[1:]]
            rows.append(_row(duplicate_day, 110.0))
            return _FakeResp({"data": {symbol: {"qfqday": rows}}})
        return _FakeResp({"data": {symbol: {"qfqday": [_row(days[0], 90.0)]}}})

    with pytest.raises(NaturalSourceError) as excinfo:
        b.fetch_tencent_bars(CODE, start, end, fetch_fn=fake)
    message = str(excinfo.value)
    assert CODE in message and "duplicate" in message
    assert duplicate_day.isoformat() in message


def test_qfq_pagination_rejects_non_advancing_cursor_at_default_page_size():
    days = _make_days(651)
    start, end = days[0], days[-1]
    newest = [_row(day, 90.0) for day in days[1:]]

    def fake(url, *, params=None, **kwargs):
        symbol, _period, _start, end_text, count_text, _suffix = _param_parts(params)
        if url == b.TENCENT_RAW_URL:
            return _raw_page(symbol, days)
        return _FakeResp({"data": {symbol: {"qfqday": newest}}})

    with pytest.raises(NaturalSourceError, match="did not advance"):
        b.fetch_tencent_bars(CODE, start, end, fetch_fn=fake)


def test_qfq_pagination_rejects_history_gap_after_paging():
    days = _make_days(1301)
    start, end = days[0], days[-1]

    def fake(url, *, params=None, **kwargs):
        symbol, _period, _start, end_text, count_text, _suffix = _param_parts(params)
        if url == b.TENCENT_RAW_URL:
            return _raw_page(symbol, days)
        if end_text == end.isoformat():
            page = days[651:]
        else:
            page = days[2:651]
        return _FakeResp({"data": {symbol: {"qfqday": [_row(day, 90.0) for day in page]}}})

    with pytest.raises(NaturalSourceError, match="date mismatch"):
        b.fetch_tencent_bars(CODE, start, end, fetch_fn=fake)


def test_pagination_anomaly_leaves_no_reusable_partial_freeze(tmp_path):
    days = _make_days(651)
    start, end = days[0], days[-1]

    def fake(url, *, params=None, **kwargs):
        symbol, _period, _start, end_text, count_text, _suffix = _param_parts(params)
        if url == b.TENCENT_RAW_URL:
            return _raw_page(symbol, days)
        if end_text == end.isoformat():
            return _FakeResp({"data": {symbol: {"qfqday": [_row(day, 90.0) for day in days[1:]]}}})
        return _FakeResp({"data": {symbol: {"day": [_row(days[0], 100.0)]}}})

    class _CalendarSession:
        def scalars(self, statement):
            return list(days)

    root = tmp_path / "natural-partial"
    with pytest.raises(NaturalSourceError):
        build_daily_natural_dataset(
            session=_CalendarSession(),
            as_of=end,
            root=root,
            window_start=start,
            calendar_start=start,
            targets=(Target(CODE, "沪深300ETF", "宽基"),),
            fetch_fn=fake,
        )
    assert not root.exists()

    # A half-written source bundle must also be cleaned up by the builder.
    raw = {day: b.BarValues(1.0, 1.0, 1.0, 1.0, 1000.0) for day in days}
    qfq = {day: raw[day] for day in days[:-1]}
    macro = {
        "vix": b.MacroSeries(days, [None] * len(days), [15.0] * len(days)),
        "us_10y": b.MacroSeries(days, [None] * len(days), [2.0] * len(days)),
        "crude_oil": b.MacroSeries(days, [None] * len(days), [50.0] * len(days)),
    }
    with pytest.raises(NaturalBuildError):
        b.run_daily_freeze(
            as_of=end,
            root=root,
            open_dates=days,
            bars_by_code={CODE: (raw, qfq)},
            macro=macro,
            window_start=start,
            calendar_start=start,
            targets=(Target(CODE, "沪深300ETF", "宽基"),),
        )
    assert not (root / "sources" / end.isoformat()).exists()
    assert not (root / "datasets" / end.isoformat()).exists()
