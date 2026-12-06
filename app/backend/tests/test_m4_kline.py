"""K-line source adapters: parsing, normalisation, fallback and publication lag."""

import datetime as dt
from types import SimpleNamespace

import pytest

from qp.market.http import FetchError
from qp.market.kline import (
    DEFAULT_SOURCES,
    EASTMONEY_URL,
    SINA_URL,
    TENCENT_URL,
    DailyBar,
    KlineFetcher,
    bar_invalid_reason,
    exchange_prefixed_code,
    fetch_akshare_bars,
    fetch_sina_bars,
    fetch_tencent_bars,
    normalize_bars,
    parse_eastmoney_klines,
    parse_sina_klines,
    parse_tencent_klines,
    resolve_secid,
)

END = dt.date(2026, 11, 12)


def business_days(count: int, end: dt.date = END) -> list[dt.date]:
    days: list[dt.date] = []
    cursor = end
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor -= dt.timedelta(days=1)
    return sorted(days)


def eastmoney_rows(days: list[dt.date]) -> list[str]:
    return [f"{day.isoformat()},10.0,11.0,12.0,9.0,1000" for day in days]


def tencent_rows(days: list[dt.date]) -> list[list]:
    return [[day.isoformat(), "10.0", "11.0", "12.0", "9.0", "1000"] for day in days]


def sina_rows(days: list[dt.date]) -> list[dict]:
    return [
        {"day": day.isoformat(), "open": "10.0", "high": "12.0", "low": "9.0", "close": "11.0", "volume": "1000"}
        for day in days
    ]


def test_resolve_secid_and_prefix():
    assert resolve_secid("600000") == "1.600000"
    assert resolve_secid("510300") == "1.510300"
    assert resolve_secid("110059") == "1.110059"
    assert resolve_secid("000001") == "0.000001"
    assert resolve_secid("159915") == "0.159915"
    assert exchange_prefixed_code("600000") == "sh600000"
    assert exchange_prefixed_code("159915") == "sz159915"


def test_parse_eastmoney_orders_ohlcv():
    bars = parse_eastmoney_klines(eastmoney_rows(business_days(30)))
    assert len(bars) == 30
    assert bars[0].open == 10.0 and bars[0].close == 11.0
    assert bars[0].high == 12.0 and bars[0].low == 9.0
    assert bars[0].volume == 1000.0
    assert bars[-1].date == END


def test_parse_tencent_orders_ohlcv():
    bars = parse_tencent_klines(tencent_rows(business_days(30)))
    assert bars[-1].close == 11.0 and bars[-1].high == 12.0
    assert bars[-1].date == END


@pytest.mark.parametrize(
    ("symbol", "series_key", "basis", "captured_row"),
    [
        # Tencent's qfq request returned qfqday for 510050 and day for 399001.
        ("sh510050", "qfqday", "qfq", ["2026-12-01", "2.905", "2.913", "2.913", "2.892", "7048783.000"]),
        ("sz399001", "day", "raw", ["2026-12-04", "11090.490", "10701.060", "11147.610", "10701.060", "710847894.000"]),
    ],
)
def test_fetcher_labels_tencent_prices_from_the_response_field(monkeypatch, symbol, series_key, basis, captured_row):
    end = dt.date.fromisoformat(captured_row[0])
    rows = tencent_rows(business_days(29, end - dt.timedelta(days=1))) + [captured_row]

    def fake_fetch(url, **kwargs):
        if url == EASTMONEY_URL:
            raise FetchError("eastmoney_kline:http_502")
        assert url == f"{TENCENT_URL}?param={symbol},day,,,280,qfq"
        assert kwargs["proxy"] is False
        return SimpleNamespace(json=lambda: {"code": 0, "data": {symbol: {series_key: rows}}})

    monkeypatch.setattr("qp.market.kline.http.fetch", fake_fetch)
    result = KlineFetcher(wait_seconds=0).get(symbol[2:], required_date=end)
    assert result.source == "tencent_kline"
    assert result.price_basis == basis
    assert result.bars[-1].close == float(captured_row[2])
    assert fetch_tencent_bars(symbol[2:]) == result.bars


@pytest.mark.parametrize("tencent_error", ["date_mismatch", "FetchError"])
def test_unusable_tencent_series_does_not_label_winning_source(monkeypatch, tencent_error):
    prior = business_days(2)[0]
    adjusted = tencent_rows(business_days(30, prior)) if tencent_error == "date_mismatch" else [["malformed"]]

    def fake_fetch(url, **kwargs):
        if url == EASTMONEY_URL:
            raise FetchError("eastmoney_kline:http_502")
        if url.startswith(TENCENT_URL):
            # A malformed non-empty qfqday still fails over to the next source.
            entry = {"qfqday": adjusted, "day": tencent_rows(business_days(30))}
            return SimpleNamespace(json=lambda: {"code": 0, "data": {"sh510050": entry}})
        assert url == SINA_URL
        return SimpleNamespace(json=lambda: sina_rows(business_days(30)))

    monkeypatch.setattr("qp.market.kline.http.fetch", fake_fetch)
    result = KlineFetcher(wait_seconds=0).get("510050", required_date=END, previous_session=prior)
    assert result.source == "sina_kline"
    assert result.bars[-1].date == END
    assert result.price_basis is None
    assert result.attempts[1]["error"] == tencent_error


def test_parse_sina_orders_ohlcv_and_is_a_default_fallback():
    bars = parse_sina_klines(sina_rows(business_days(30)))
    assert bars[-1].close == 11.0 and bars[-1].high == 12.0
    assert bars[-1].date == END
    assert "sina_kline" in [name for name, _ in DEFAULT_SOURCES]


def test_sina_adapter_uses_proxy_false_and_parses(monkeypatch):
    class Response:
        def json(self):
            return sina_rows(business_days(30))

    calls = []

    def fake_fetch(url, **kwargs):
        calls.append((url, kwargs))
        return Response()

    monkeypatch.setattr("qp.market.kline.http.fetch", fake_fetch)
    bars = fetch_sina_bars("510300", 50)
    assert bars[-1].date == END
    assert calls and calls[0][1]["proxy"] is False


def test_parsers_reject_short_or_malformed_rows():
    with pytest.raises(ValueError):
        parse_eastmoney_klines(eastmoney_rows(business_days(29)))
    with pytest.raises(ValueError):
        parse_tencent_klines(tencent_rows(business_days(29)))
    with pytest.raises(ValueError):
        parse_eastmoney_klines(["2026-11-12,1,2"])
    with pytest.raises(ValueError):
        parse_tencent_klines([["2026-11-12", "1", "0", "3", "4", "5"]] * 30)  # zero close


def test_normalize_dedupes_last_and_sorts():
    days = business_days(30)
    bars = parse_tencent_klines(tencent_rows(days))
    duplicate = DailyBar(days[-1], 99.0, 99.0, 99.0, 99.0, 1)
    got = normalize_bars([bars[-1], bars[0], *bars[1:-1], duplicate])
    assert [b.date for b in got] == sorted({b.date for b in bars})
    assert got[-1].close == 99.0


def test_fetcher_falls_back_to_second_source():
    def broken(code, days):
        raise FetchError("eastmoney_kline:http_502")

    good = lambda code, days: parse_tencent_klines(tencent_rows(business_days(30)))  # noqa: E731
    fetcher = KlineFetcher(wait_seconds=0, sources=[("eastmoney", broken), ("tencent", good)])
    result = fetcher.get("510300", required_date=END, previous_session=business_days(2)[0])
    assert result.source == "tencent" and result.bars[-1].date == END
    assert result.price_basis is None
    assert [a["source"] for a in result.attempts] == ["eastmoney", "tencent"]
    assert result.publication_lag is False


def test_fetcher_sina_takes_over_when_tencent_fails():
    def broken(code, days):
        raise FetchError("tencent_kline:http_501")

    sina = lambda code, days: parse_sina_klines(sina_rows(business_days(30)))  # noqa: E731
    fetcher = KlineFetcher(wait_seconds=0, sources=[("tencent", broken), ("sina", sina)])
    result = fetcher.get("510300", required_date=END, previous_session=business_days(2)[0])
    assert result.source == "sina" and result.bars[-1].date == END
    assert [a["source"] for a in result.attempts] == ["tencent", "sina"]
    assert result.attempts[0]["error"] == "FetchError"
    assert result.attempts[1]["rows"] == 30


def test_fetcher_treats_previous_session_as_publication_lag_and_waits_once():
    previous = business_days(2)[0]
    stale = lambda code, days: parse_tencent_klines(  # noqa: E731
        tencent_rows(business_days(30, previous))
    )
    sleeps: list[float] = []
    fetcher = KlineFetcher(wait_seconds=7, sleep=sleeps.append, sources=[("tencent", stale)])
    result = fetcher.get("510300", required_date=END, previous_session=previous)
    assert result.bars == [] and result.publication_lag is True
    assert sleeps == [7]
    # One bounded wait per decision date, even for a second symbol.
    fetcher.get("159915", required_date=END, previous_session=previous)
    assert sleeps == [7]


def test_fetcher_rejects_wrong_date_without_previous_session():
    stale = lambda code, days: parse_tencent_klines(  # noqa: E731
        tencent_rows(business_days(30, business_days(2)[0]))
    )
    fetcher = KlineFetcher(wait_seconds=0, sources=[("tencent", stale)])
    result = fetcher.get("510300", required_date=END)
    assert result.bars == [] and result.publication_lag is False
    assert result.attempts[-1]["error"] == "date_mismatch"


def test_akshare_source_is_unavailable():
    fetcher = KlineFetcher(wait_seconds=0, sources=[("akshare", fetch_akshare_bars)])
    result = fetcher.get("510300", required_date=END)
    assert result.bars == []
    assert result.attempts[-1]["error"] == "FetchError"


@pytest.mark.parametrize(
    ("bar", "reason"),
    [
        (DailyBar(END, open=float("nan"), high=11, low=9, close=10, volume=1), "non_finite_price"),
        (DailyBar(END, open=0.0, high=11, low=9, close=10, volume=1), "non_positive_price"),
        (DailyBar(END, open=10, high=10, low=10, close=10, volume=1), None),
        (DailyBar(END, open=10, high=9, low=11, close=10, volume=1), "high_below_low"),
        (DailyBar(END, open=8, high=11, low=9, close=10, volume=1), "open_out_of_range"),
        (DailyBar(END, open=10, high=11, low=9, close=12, volume=1), "close_out_of_range"),
    ],
)
def test_bar_invalid_reason_requires_coherent_ohlc(bar, reason):
    assert bar_invalid_reason(bar) == reason


def test_normalize_bars_reports_dropped_rows():
    days = business_days(2)
    valid = DailyBar(days[0], open=10, high=11, low=9, close=10.5, volume=1000)
    bad = DailyBar(days[1], open=10, high=9, low=11, close=10, volume=1000)
    rejected: list[dict] = []
    assert normalize_bars([valid, bad], rejected=rejected) == [valid]
    assert rejected == [{"date": days[1].isoformat(), "reason": "high_below_low"}]


def test_fetcher_reports_dropped_rows_with_symbol_and_source():
    bars = [DailyBar(day, open=10, high=11, low=9, close=10.5, volume=1000) for day in business_days(30)]
    bad_day = END + dt.timedelta(days=1)
    bars.append(DailyBar(bad_day, open=10, high=9, low=11, close=10, volume=1000))
    fetcher = KlineFetcher(wait_seconds=0, sources=[("tencent", lambda code, days: bars)])
    result = fetcher.get("510300")
    assert result.source == "tencent"
    assert bad_day not in [item.date for item in result.bars]
    assert result.rejected == [
        {"code": "510300", "source": "tencent", "date": bad_day.isoformat(), "reason": "high_below_low"}
    ]
    assert result.attempts[0]["rejected"] == 1


def test_fetcher_marks_a_source_with_only_invalid_rows():
    bars = [DailyBar(day, open=10, high=9, low=11, close=10, volume=1000) for day in business_days(30)]
    fetcher = KlineFetcher(wait_seconds=0, sources=[("sina", lambda code, days: bars)])
    result = fetcher.get("510300")
    assert result.bars == []
    assert result.attempts[0]["error"] == "all_bars_invalid"
    assert len(result.rejected) == 30
