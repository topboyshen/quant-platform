"""Rule-shadow settlement uses one coherent quote series per instrument and sample."""

import datetime as dt
from collections import Counter
from dataclasses import replace

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from qp.market.kline import DailyBar, KlineResult
from qp.models.market import TradingDay
from qp.models.signals import RuleShadowOutcome, RuleShadowSignal
from qp.signals import rule_shadow

DAY, ENTRY, SECOND, THIRD, LATER = (dt.date(2025, 5, d) for d in range(12, 17))
CODE = "159915"
BENCH = "510300"


def series(source, *days, price=10, basis=None):
    bars = [DailyBar(day, open=price, high=price, low=price, close=price, volume=1000) for day in days]
    return KlineResult(bars=bars, source=source, price_basis=basis)


class Quotes:
    def __init__(self):
        self.calls = Counter()
        self.results = {code: [series("full", DAY, ENTRY, SECOND, THIRD, LATER)] for code in (CODE, BENCH)}

    def iter_series(self, code):
        self.calls[code] += 1
        yield from self.results[code]


@pytest.fixture
def db(engine):
    with Session(engine) as session:
        session.execute(delete(RuleShadowSignal))
        for day in (DAY, ENTRY, SECOND, THIRD, LATER):
            session.merge(TradingDay(origin="qp", date=day, is_open=True, source="test"))
        yield session


def sample(db, code=CODE, day=DAY, **detail):
    row = RuleShadowSignal(
        rule_version=rule_shadow.V2_RULE,
        signal_type=rule_shadow.V2_SIGNAL_TYPE,
        code=code,
        decision_date=day,
        reference_close=10,
        detail=detail,
    )
    db.add(row)
    db.flush()
    return row.id


def outcomes(db):
    return list(db.scalars(select(RuleShadowOutcome).order_by(RuleShadowOutcome.id)))


def test_fallback_covers_benchmark_and_target_without_splicing_or_duplicates(db):
    sample(db)
    sample(db, day=SECOND)
    quotes = Quotes()
    for code in (CODE, BENCH):
        quotes.results[code].insert(0, series("stale", DAY, ENTRY))
    result = rule_shadow.collect(db, as_of=THIRD, fetcher=quotes)
    assert result["ok"] and result["benchmark_source"] == "full"
    assert result["due"] == result["inserted"] == 3
    assert quotes.calls == {CODE: 1, BENCH: 1}
    assert all(row.details["return_role"] == "counterfactual_ungated" for row in outcomes(db))
    replay = rule_shadow.collect(db, as_of=THIRD, fetcher=quotes)
    assert replay["ok"] and replay["inserted"] == replay["remaining"] == 0
    assert quotes.calls == {CODE: 1, BENCH: 1}


@pytest.mark.parametrize("code", [CODE, BENCH])
def test_maturity_gap_keeps_only_missing_horizon_pending_even_with_future_quotes(db, code):
    sample(db)
    quotes = Quotes()
    quotes.results[code] = [series("lag", DAY, ENTRY, SECOND, LATER)]
    result = rule_shadow.collect(db, as_of=THIRD, fetcher=quotes)
    assert not result["ok"] and result["benchmark_ok"]
    assert result["remaining"] == result["waiting_data"] == result["data_gap_count"] == 1
    gap = result["data_gaps"][0]
    assert gap["horizon"] == 3 and gap["date"] == THIRD.isoformat()
    assert gap["reason"] == ("benchmark_bar_missing" if code == BENCH else "target_publication_lag")
    (first,) = outcomes(db)
    assert first.horizon_sessions == 1 and first.fill_status == "filled"
    retry = rule_shadow.collect(db, as_of=THIRD, fetcher=Quotes())
    assert retry["ok"] and retry["inserted"] == 1
    assert outcomes(db)[0].id == first.id
    assert [row.horizon_sessions for row in outcomes(db)] == [1, 3]


def test_previously_settled_entry_is_binding_for_a_retry(db):
    sample(db)
    assert rule_shadow.collect(db, as_of=ENTRY, fetcher=Quotes())["ok"]
    quotes = Quotes()
    quotes.results[CODE] = [series("incompatible", DAY, ENTRY, SECOND, THIRD, price=11)]
    blocked = rule_shadow.collect(db, as_of=THIRD, fetcher=quotes)
    assert blocked["data_gaps"][0]["reason"] == "target_entry_conflict"
    assert not blocked["ok"] and blocked["inserted"] == 0
    quotes.results[CODE].append(series("consistent", DAY, ENTRY, SECOND, THIRD))
    assert rule_shadow.collect(db, as_of=THIRD, fetcher=quotes)["ok"]
    assert [row.entry_price for row in outcomes(db)] == [10, 10]


@pytest.mark.parametrize("source", ["primary", "backup", "neither"])
def test_limit_down_exit_needs_the_previous_session_from_the_same_source(db, source):
    sample(db)
    quotes = Quotes()
    full = series("full", DAY, ENTRY, SECOND, THIRD)
    full.bars[2] = replace(full.bars[2], open=11, high=11, low=11, close=11)
    full.bars[3] = replace(full.bars[3], open=9.9, high=9.9, low=9.9, close=9.9)
    sparse = replace(full, source="sparse", bars=[b for b in full.bars if b.date != SECOND])
    quotes.results[CODE] = {
        "primary": [full, sparse],
        "backup": [sparse, full],
        "neither": [sparse, replace(sparse, source="other")],
    }[source]

    result = rule_shadow.collect(db, as_of=THIRD, fetcher=quotes)
    if source == "neither":
        assert not result["ok"]
        assert result["remaining"] == result["waiting_data"] == result["data_gap_count"] == 1
        gap = result["data_gaps"][0]
        assert (gap["horizon"], gap["date"], gap["sides"]) == (3, SECOND.isoformat(), ["previous_close"])
        (first,) = outcomes(db)
        assert first.horizon_sessions == 1 and first.fill_status == "filled"
        quotes.results[CODE] = [sparse, full]
        result = rule_shadow.collect(db, as_of=THIRD, fetcher=quotes)
        assert result["inserted"] == 1 and outcomes(db)[0].id == first.id
    assert result["ok"] and result["remaining"] == 0
    _, third = outcomes(db)
    assert third.horizon_sessions == 3 and third.fill_status == "unfilled"
    assert third.fill_reason == "limit_down_no_executable_liquidity" and third.net_return is None


def test_one_session_exit_requires_a_valid_decision_day_quote(db):
    sample(db)
    quotes = Quotes()
    earlier = DAY - dt.timedelta(days=3)
    quotes.results[CODE] = [series(source, earlier, ENTRY) for source in ("first", "second")]
    result = rule_shadow.collect(db, as_of=ENTRY, fetcher=quotes)
    assert not result["ok"] and result["waiting_data"] == 1 and not outcomes(db)
    (gap,) = result["data_gaps"]
    assert (gap["horizon"], gap["date"], gap["sides"]) == (1, DAY.isoformat(), ["previous_close"])


def test_prior_close_from_another_entry_cannot_complete_a_sparse_trade(db):
    sample(db)
    quotes = Quotes()
    quotes.results[CODE] = [
        series("sparse", DAY, ENTRY, THIRD),
        series("other-entry", DAY, ENTRY, SECOND, THIRD, price=11),
    ]
    result = rule_shadow.collect(db, as_of=THIRD, fetcher=quotes)
    assert not result["ok"] and result["waiting_data"] == result["remaining"] == 1
    (first,) = outcomes(db)
    assert first.horizon_sessions == 1 and first.entry_price == 10


def test_explicit_price_basis_conflict_uses_the_signal_and_retains_uncertainty(db):
    sample(db, price_basis="raw")
    quotes = Quotes()
    quotes.results[CODE] = [series("adjusted", DAY, ENTRY, basis="qfq")]
    result = rule_shadow.collect(db, as_of=ENTRY, fetcher=quotes)
    assert result["ok"] and result["uncertain"] == 1
    (row,) = outcomes(db)
    assert row.fill_status == "uncertain" and row.fill_reason == "price_basis_conflict"
    assert row.net_return is None and row.details["executable"] is False


def test_no_mature_horizon_needs_no_quotes(db):
    sample(db, day=THIRD)
    sample(db, day=LATER)
    quotes = Quotes()
    result = rule_shadow.collect(db, as_of=THIRD, fetcher=quotes)
    assert result["ok"] and result["due"] == result["remaining"] == 0
    assert not quotes.calls


def test_empty_target_does_not_manufacture_an_unfilled_trade_or_hide_behind_benchmark(db):
    sample(db)
    quotes = Quotes()
    quotes.results[CODE] = [series("empty")]
    result = rule_shadow.collect(db, as_of=ENTRY, fetcher=quotes)
    assert result["benchmark_ok"] and not result["ok"] and result["failed"] == result["remaining"] == 1
    assert result["failures"][0]["error"] == "no_target_bars"
    assert result["failures"][0]["code"] == CODE
    assert outcomes(db) == []


def test_unattempted_mature_samples_remain_visible_under_limit(db):
    sample(db)
    sample(db, code=BENCH)
    result = rule_shadow.collect(db, as_of=ENTRY, fetcher=Quotes(), limit=1)
    assert not result["ok"] and result["due"] == 2 and result["remaining"] == result["inserted"] == 1
    quotes = Quotes()
    assert rule_shadow.collect(db, as_of=ENTRY, fetcher=quotes, limit=1)["ok"]
    assert quotes.calls == {BENCH: 1}


@pytest.mark.parametrize("code", [CODE, BENCH])
def test_disjoint_sources_cannot_be_combined_to_close_a_window(db, code):
    sample(db)
    quotes = Quotes()
    quotes.results[code] = [series("early", DAY, ENTRY, SECOND), series("late", THIRD)]
    result = rule_shadow.collect(db, as_of=THIRD, fetcher=quotes)
    assert not result["ok"] and result["remaining"] == result["data_gap_count"] == 1
    assert result["data_gaps"][0]["horizon"] == 3
    assert [row.horizon_sessions for row in outcomes(db)] == [1]


def test_persist_failure_rolls_back_only_the_affected_sample(db, monkeypatch):
    sid = sample(db)
    other = sample(db, code=BENCH)
    persist = rule_shadow._persist

    def fail_after_insert(session, rows):
        inserted = persist(session, rows)
        if rows[0]["decision_id"] == sid:
            raise ValueError("failed to persist")
        return inserted

    monkeypatch.setattr(rule_shadow, "_persist", fail_after_insert)
    result = rule_shadow.collect(db, as_of=THIRD, fetcher=Quotes())
    assert not result["ok"] and result["failed"] == 1
    assert result["failures"] == [{"signal_id": sid, "code": CODE, "stage": "persist", "error": "ValueError"}]
    assert result["remaining"] == result["inserted"] == 2
    assert [row.signal_id for row in outcomes(db)] == [other, other]


def test_unfilled_entry_cannot_turn_into_a_purchase_after_republication(db):
    sample(db)
    quotes = Quotes()
    bars = quotes.results[CODE][0].bars
    bars[1] = replace(bars[1], open=11, high=11, low=11, close=11)
    assert rule_shadow.collect(db, as_of=ENTRY, fetcher=quotes)["ok"]
    (first,) = outcomes(db)
    assert first.fill_reason == "limit_up_no_executable_liquidity" and first.entry_price is None

    retry = rule_shadow.collect(db, as_of=THIRD, fetcher=Quotes())
    assert not retry["ok"] and retry["remaining"] == retry["waiting_data"] == 1
    assert retry["data_gaps"][0]["reason"] == "target_entry_conflict"
    assert outcomes(db) == [first]

    assert rule_shadow.collect(db, as_of=THIRD, fetcher=quotes)["ok"]
    assert [r.fill_reason for r in outcomes(db)] == ["limit_up_no_executable_liquidity"] * 2
    assert all(r.net_return is None for r in outcomes(db))


def test_revised_same_open_cannot_reverse_a_confirmed_entry(db):
    sample(db)
    quotes = Quotes()
    bars = quotes.results[CODE][0].bars
    bars[1] = replace(bars[1], open=11, high=11, low=10, close=10)
    assert rule_shadow.collect(db, as_of=ENTRY, fetcher=quotes)["ok"]
    assert outcomes(db)[0].fill_status == "filled"
    bars[1] = replace(bars[1], low=11, close=11)
    retry = rule_shadow.collect(db, as_of=THIRD, fetcher=quotes)
    assert not retry["ok"] and retry["data_gaps"][0]["reason"] == "target_entry_conflict"
    assert len(outcomes(db)) == 1
