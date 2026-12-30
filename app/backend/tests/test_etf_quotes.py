"""Synthetic Tencent assignments. No price service, calendar or database calls."""

import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from http.client import IncompleteRead
from unittest.mock import Mock

import pytest

from qp.market import etf_quotes as feed
from qp.market.http import FetchError, Resp
from qp.market.sources import TENCENT_QUOTE
from qp.signals.chain_base import CST
from qp.signals.universe import TARGETS

NOW = dt.datetime(2025, 2, 10, 10, 15, tzinfo=CST)


def assignment(symbol="sh510300", *, at=NOW, changes=None):
    fields = [""] * 88
    values = {
        0: "1" if symbol.startswith("sh") else "51",
        1: "测试基金",
        2: symbol[2:],
        3: "1.042",
        4: "1.040",
        5: "1.041",
        6: "1523",
        30: at.strftime("%Y%m%d%H%M%S"),
        33: "1.050",
        34: "1.039",
        36: "1523",
        47: "1.144",
        48: "0.936",
        60: "   A",
        61: "ETF",
        82: "CNY",
    }
    for index, value in (values | (changes or {})).items():
        fields[index] = value
    return f'v_{symbol}="{"~".join(fields)}";\n'


def response(text):
    return Resp(status=200, body=text.encode("gbk"), ms=5, via_proxy=True)


@pytest.fixture
def fetch(monkeypatch):
    mock = Mock(return_value=response(assignment()))
    monkeypatch.setattr(feed, "fetch", mock)
    monkeypatch.setattr(feed, "_cache", None)
    monkeypatch.setattr(feed, "monotonic", lambda: 5)
    return mock


def test_fixed_batch_only_and_timezone_conversion(fetch):
    fetch.return_value = response(assignment() + assignment("sz159915") + assignment("sh600000"))
    result = feed.read_etf_quotes(now=NOW.astimezone(dt.UTC))
    row = {"price": Decimal("1.042"), "previous_close": Decimal("1.040"), "at": NOW}
    assert result == {"510300": row, "159915": row}
    assert result["510300"]["at"].utcoffset() == dt.timedelta(hours=8)
    codes = [("sh" if t.code.startswith("5") else "sz") + t.code for t in TARGETS]
    assert len(set(codes)) == 40
    fetch.assert_called_once_with(
        TENCENT_QUOTE + ",".join(codes), headers={"Referer": "https://gu.qq.com/"}, timeout=3, max_bytes=128_000
    )


@pytest.mark.parametrize(
    "changes",
    [
        {0: "51"},
        {1: ""},
        {1: "停牌"},
        {2: "510500"},
        {3: "0"},
        {3: "nan"},
        {3: "1.000001"},
        {3: "1.0e2"},
        {4: "-1"},
        {4: "Infinity"},
        {5: "0"},
        {6: "0", 36: "0"},
        {36: "-1"},
        {6: "12"},
        {30: "20250230000000"},
        {30: "2025021010150"},
        {30: "20250210101501"},
        {30: "20250210101259"},
        {30: "20250207101500"},
        {33: "1.041"},
        {34: "1.042"},
        {47: "1.00"},
        {48: "1.0395"},
        {60: "S"},
        {61: "LOF"},
        {82: "USD"},
    ],
)
def test_unusable_rows_are_missing_while_clean_rows_survive(fetch, changes):
    fetch.return_value = response(assignment(changes=changes) + assignment("sz159915"))
    assert set(feed.read_etf_quotes(now=NOW)) == {"159915"}


def test_duplicate_drops_symbol_even_when_one_record_is_invalid(fetch):
    fetch.return_value = response(
        assignment()
        + assignment(changes={3: "0"})
        + assignment()
        + assignment("sz159915")
        + assignment("sz159915")
        + assignment("sz510880")
        + assignment("sh510500")
        + 'v_sh512170="1~truncated";'
    )
    assert set(feed.read_etf_quotes(now=NOW)) == {"510500"}


@pytest.mark.parametrize(
    "when",
    [
        NOW.replace(hour=9, minute=29),
        NOW.replace(hour=11, minute=30),
        NOW.replace(hour=12),
        NOW.replace(hour=15),
        NOW - dt.timedelta(days=1),
    ],
)
def test_no_network_outside_continuous_sessions(fetch, when):
    assert feed.read_etf_quotes(now=when) == {}
    with pytest.raises(ValueError, match="timezone"):
        feed.read_etf_quotes(now=when.replace(tzinfo=None))
    fetch.assert_not_called()


@pytest.mark.parametrize("hour,minute", [(9, 30), (13, 0)])
def test_no_auction_or_lunch_quote_at_open(fetch, hour, minute):
    start = NOW.replace(hour=hour, minute=minute)
    fetch.return_value = response(assignment(at=start - dt.timedelta(seconds=1)) + assignment("sz159915", at=start))
    assert set(feed.read_etf_quotes(now=start)) == {"159915"}


def test_price_age_rechecked_even_during_cache_hit(fetch):
    fetch.return_value = response(assignment(at=NOW - dt.timedelta(seconds=120)))
    result = feed.read_etf_quotes(now=NOW)
    assert result["510300"]["at"] == NOW - dt.timedelta(seconds=120)
    result["510300"]["price"] = 0
    assert feed.read_etf_quotes(now=NOW)["510300"]["price"] == Decimal("1.042")
    assert not feed.read_etf_quotes(now=NOW + dt.timedelta(microseconds=1))
    assert not feed.read_etf_quotes(now=NOW - dt.timedelta(seconds=1))
    fetch.assert_called_once()


def test_concurrent_calls_share_batch_and_refresh_drops_removed_symbols(fetch, monkeypatch):
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: feed.read_etf_quotes(now=NOW), range(12)))
    assert all(set(r) == {"510300"} for r in results)
    fetch.assert_called_once()
    monkeypatch.setattr(feed, "monotonic", lambda: 20)
    fetch.return_value = response(assignment("sz159915"))
    assert set(feed.read_etf_quotes(now=NOW + dt.timedelta(seconds=15))) == {"159915"}
    assert fetch.call_count == 2


@pytest.mark.parametrize(
    "error",
    [
        FetchError("transport"),
        TimeoutError(),
        IncompleteRead(b"partial"),
        Resp(500, b"rejected", 0, True),
        Resp(200, b"\xff", 0, True),
    ],
)
def test_outage_does_not_reuse_an_old_batch_or_repeat_requests(fetch, monkeypatch, error):
    assert feed.read_etf_quotes(now=NOW)
    fetch.side_effect = [error]
    monkeypatch.setattr(feed, "monotonic", lambda: 25)
    for delay in (20, 21):
        assert not feed.read_etf_quotes(now=NOW + dt.timedelta(seconds=delay))
    assert fetch.call_count == 2
