"""Independent monetary checks on the projection of an already funded ledger."""

import datetime as dt
from copy import deepcopy
from decimal import Decimal as D

import pytest
from sqlalchemy.exc import SQLAlchemyError
from test_account_ledger import ENTRY, EXIT, START, book, reminder, settled

from qp.signals import valuation
from qp.signals.chain_base import CST
from qp.signals.valuation import phase, value_account

ONE = dt.timedelta(days=1)
MON = ENTRY + 3 * ONE
TUE = MON + ONE
WED = TUE + ONE


def _at(day, hour=18, minute=0, second=0):
    return dt.datetime.combine(day, dt.time(hour, minute, second), tzinfo=CST)


def _mark(price):
    return dict(price=D(price), basis="qfq", run_id=100, outcome_uid="oc_fine")


def _window(now, *, prices=("10", "11", "10.5"), code="510001"):
    dates = [ENTRY, MON, TUE, WED, EXIT]
    today = now.date()
    previous = max(d for d in [START, *dates] if d < today)
    closed = today in dates and now.hour >= 15
    last = today if closed else previous
    marks = {
        (d, code): _mark(price) for d, price in zip(dates, prices, strict=False) if d <= last and price is not None
    }
    return dict(
        today_state="open" if today in dates else "closed",
        open_days=dates,
        gaps=[],
        latest_close=last,
        previous_session=previous,
        next_session=next((d for d in dates if d > today), None),
        sessions=[d for d in dates if d <= last],
        closes=marks,
    )


def _quote(now, price="10.5", previous="11"):
    return {"510001": dict(price=D(price), previous_close=D(previous), at=now)}


def test_closing_equity_and_sale_estimates_are_distinct_and_non_mutating():
    now = _at(TUE)
    ledger = book(reminder(expected_exit=EXIT), now=now)
    ledger["rules"]["horizon"] = 5  # five synthetic sessions
    before = deepcopy(ledger)
    v = value_account(ledger, _window(now), now=now)
    assert before == ledger and v["mode"] == "close"
    assert [p["equity"] for p in v["series"]] == [D("299920.78515"), D("309820.78515"), D("304870.78515")]
    assert (
        v["drawdown"]
        == v["maximum"]
        == dict(
            peak=D("309820.78515"),
            peak_day=MON,
            trough=D("304870.78515"),
            trough_day=TUE,
            amount=4950,
            ratio=4950 / D("309820.78515"),
        )
    )
    assert v["market_value"] == 103950 and v["floating"] == v["pnl"] == D("4870.78515")
    assert v["liquidation_pnl"] == D("103950") * D("0.9995") * D("0.9997") - D("99079.21485")
    assert v["positions"][0]["liquidation_pnl"] == v["liquidation_pnl"]
    assert v["positions"][0]["outcome_uid"] == "oc_fine"
    assert v["positions"][0]["remaining"] == 2


def test_current_drawdown_includes_live_loss_but_not_in_daily_maximum():
    now = _at(TUE, 10)
    account = book(reminder(expected_exit=EXIT), now=now)
    source = _window(now)
    quote = _quote(now, "9")
    v = value_account(account, source, now=now, quotes=quote)
    assert v["mode"] == "live" and v["positions"][0]["source"] == "tencent"
    assert v["expires_at"] == _at(TUE, 10, 2).isoformat()
    assert v["refresh_at"] == _at(TUE, 10, 1).isoformat()
    assert v["drawdown"]["amount"] == 19800 and v["drawdown"]["trough_day"] == TUE
    assert v["maximum"]["amount"] == D("79.21485") and v["maximum"]["peak_day"] is None
    assert v["series"][-1]["day"] == MON
    higher = value_account(account, source, now=now, quotes=_quote(now, "11.5"))
    assert higher["maximum"] == v["maximum"] and higher["drawdown"]["amount"] == 0
    assert higher["drawdown"]["peak_day"] == TUE


def test_initial_read_is_offline_then_time_bounded_refresh():
    now = _at(TUE, 11, 29, 28)
    ledger = book(reminder(expected_exit=EXIT), now=now)
    source = _window(now)
    snap = value_account(ledger, source, now=now)
    assert snap["mode"] == "close" and snap["basis_day"] == MON and snap["refresh_at"] == ledger["as_of"]
    live = value_account(ledger, source, now=now, quotes=_quote(now))
    assert live["refresh_at"] == live["expires_at"] == _at(TUE, 11, 30).isoformat()
    source["today_state"] = "closed"
    assert value_account(ledger, source, now=now, quotes=_quote(now))["mode"] == "close"


@pytest.mark.parametrize(
    "hour,minute,state",
    [
        (9, 29, "preopen"),
        (9, 30, "trading"),
        (11, 30, "lunch"),
        (12, 30, "lunch"),
        (13, 0, "trading"),
        (15, 0, "closed"),
    ],
)
def test_exchange_session_edges(hour, minute, state):
    now = _at(TUE, hour, minute)
    source = _window(now)
    assert phase(source, now.astimezone(dt.UTC)) == state
    assert phase({**source, "today_state": "closed"}, now) == "closed"
    assert phase({**source, "today_state": "unknown"}, now) == "calendar_unknown"


@pytest.mark.parametrize("lag,previous", [(120, "11"), (-2, "11"), (0, "11.001"), (86400, "11")])
def test_bad_or_expired_quote_never_looks_live(lag, previous):
    now = _at(TUE, 10)
    ledger = book(reminder(expected_exit=EXIT), now=now)
    v = value_account(ledger, _window(now), now=now, quotes=_quote(now - dt.timedelta(seconds=lag), previous=previous))
    assert v["mode"] == "close" and v["issues"] and v["expires_at"] is None
    assert v["positions"][0]["price"] == 11 and v["basis_day"] == MON


def test_coarse_previous_price_requires_correct_rounding_and_partial_batch_never_mixes_dates():
    now = _at(TUE, 10)
    single = book(reminder(expected_exit=EXIT), now=now)
    source = _window(now)
    source["closes"][MON, "510001"]["outcome_uid"] = None
    assert value_account(single, source, now=now, quotes=_quote(now, previous="10.995"))["mode"] == "live"
    assert value_account(single, source, now=now, quotes=_quote(now, previous="11.005"))["mode"] == "close"
    both = book(reminder(), reminder(2), now=now)
    source["closes"].update(_window(now, code="510002")["closes"])
    v = value_account(both, source, now=now, quotes=_quote(now))
    assert v["mode"] == "close" and all(p["source"] == "eod" for p in v["positions"])


def test_gaps_do_not_forge_a_flat_path_or_a_complete_drawdown():
    now = _at(TUE)
    ledger = book(reminder(), now=now)
    for gap in ("price", "calendar", "basis"):
        source = _window(now)
        if gap == "price":
            del source["closes"][MON, "510001"]
        if gap == "calendar":
            source["gaps"] = [MON]
            source["sessions"].remove(MON)
        if gap == "basis":
            source["closes"][MON, "510001"]["basis"] = "raw"
        v = value_account(ledger, source, now=now)
        assert v["equity"] == D("304870.78515") and v["series"][1] == dict(day=MON, equity=None)
        assert v["drawdown"] is v["maximum"] is None


def test_sales_replace_open_value_and_keep_past_high_water_even_when_flat():
    now = _at(EXIT)
    ledger = book(settled(), now=now)
    source = _window(now, prices=["10", "11", "12", "10"])
    v = value_account(ledger, source, now=now)
    assert v["positions"] == [] and v["market_value"] == v["floating"] == 0
    assert v["equity"] == ledger["account"]["cash"] == D("309733.681485")
    assert v["series"][-1] == dict(day=EXIT, equity=v["equity"])
    assert v["pnl"] == v["liquidation_pnl"] == D("9733.681485")
    assert v["drawdown"]["peak_day"] == v["maximum"]["peak_day"] == TUE
    assert v["maximum"]["trough_day"] == WED


def test_no_monetary_total_on_missing_or_uncertain_positions():
    now = _at(TUE)
    for second in (reminder(2, state="unknown", reason="entry_missing"), reminder(2)):
        ledger = book(reminder(expected_exit=WED), second, now=now)
        ledger["rules"]["horizon"] = 4
        v = value_account(ledger, _window(now), now=now)
        assert v["mode"] == "unavailable" and v["issues"]
        assert all(
            v[k] is None
            for k in ("equity", "floating", "pnl", "market_value", "liquidation_pnl", "drawdown", "maximum")
        )
        assert v["positions"][0]["alert"] == "next_session" and v["positions"][0]["value"] == 103950


@pytest.mark.parametrize(
    "now,due,reason,expected",
    [
        (_at(ENTRY), TUE, "awaiting_exit", "planned"),
        (_at(ENTRY + ONE), MON, "awaiting_exit", "next_session"),
        (_at(MON, 9), MON, "awaiting_exit", "today"),
        (_at(MON, 13, 59), MON, "awaiting_exit", "today"),
        (_at(MON, 15), MON, "exit_missing", "awaiting_receipt"),
        (_at(TUE), MON, "exit_missing", "overdue"),
        (_at(TUE), MON, "limit_down_no_executable_liquidity", "blocked"),
        (_at(TUE), MON, None, "review"),
        (_at(TUE), None, "exit_missing", "unknown"),
        (_at(TUE), TUE + 3 * ONE, "awaiting_exit", "unknown"),
    ],
)
def test_exit_reminders_do_not_submit_or_duplicate_an_order(now, due, reason, expected):
    ledger = book(
        reminder(expected_exit=due, reason=reason),
        reminder(2, code="510001", trade_date=ENTRY, entry_date=MON),
        now=now,
    )
    ledger["rules"]["horizon"] = 3 if due == TUE else 2
    v = value_account(ledger, _window(now), now=now)
    assert len(v["positions"]) == 1 and v["positions"][0]["alert"] == expected
    assert ledger["counts"]["settled"] == 0 and ledger["account"]["cash"] == D("200920.78515")


def test_no_calendar_cannot_time_an_exit_or_schedule_a_live_quote():
    now = _at(TUE, 10)
    ledger = book(reminder(expected_exit=WED), now=now)
    source = dict(_window(now), today_state="unknown", latest_close=None)
    v = value_account(ledger, source, now=now, quotes=_quote(now))
    assert v["mode"] == "unavailable" and v["positions"][0]["alert"] == "unknown"
    assert v["refresh_at"] == _at(TUE, 10, 5).isoformat()


def test_refuse_mixed_cutoffs_and_keep_ledger_on_source_outage(monkeypatch):
    monkeypatch.setattr("qp.signals.stock_source.read_journal", lambda now: [])
    now = _at(TUE)
    ledger = book(reminder(), now=now)
    for other in (now + ONE, now.replace(tzinfo=None)):
        with pytest.raises(ValueError):
            value_account(ledger, _window(now), now=other)
    monkeypatch.setattr(valuation, "read_ledger_source", lambda *a, **k: dict(rows=[], coverage=ledger["coverage"]))

    def failed(*a, **k):
        raise SQLAlchemyError("price feed")

    monkeypatch.setattr(valuation, "read_valuation_source", failed)
    empty, window = valuation.account_inputs(None, now)
    assert window is None and not empty["rows"]


def test_unknown_latest_close_must_not_hide_a_gap_after_an_earlier_mark():
    now = _at(TUE)
    source = dict(_window(now), today_state="unknown", latest_close=None, gaps=[MON, TUE], sessions=[ENTRY])
    v = value_account(book(reminder(), now=now), source, now=now)
    assert v["series"][1:] == [dict(day=d, equity=None) for d in (MON, TUE)]
    assert v["maximum"] is v["drawdown"] is None


def test_calendar_change_does_not_move_frozen_exit_or_signal_an_incorrect_day():
    now = _at(TUE)
    ledger = book(reminder(expected_exit=WED), now=now)
    v = value_account(ledger, _window(now), now=now)
    assert v["positions"][0]["alert"] == "unknown"
    assert ledger["rows"][0]["expected_exit"] == WED
    assert v["refresh_at"] == _at(WED, 0).isoformat()
