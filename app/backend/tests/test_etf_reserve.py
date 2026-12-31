"""A single cash balance with a prospective ETF ceiling and protected stock cash."""

import datetime as dt
from decimal import Decimal as D

import pytest
from fastapi.encoders import jsonable_encoder
from test_account_ledger import book, reminder, settled
from test_stock_account import leader, sold

from qp.signals.chain_base import CST

SWITCH = dt.date(2026, 12, 31)
PREVIOUS = dt.date(2026, 12, 30)
OPEN = dt.date(2027, 1, 4)
DUE = dt.date(2027, 1, 29)
NEXT = dt.date(2027, 2, 1)
MID = dt.date(2027, 1, 6)
OLD_DUE = dt.date(2027, 1, 28)
ETF = D("99079.21485")  # 9,900 at 10, including slippage and commission
STOCK = D("29037.99")  # 2,900 at 10 including costs
PROFIT = D("9733.681485")


def due(entry):
    # Synthetic weekday calendar, closed for New Year on January 1.
    if entry == SWITCH:
        return OLD_DUE
    return entry + dt.timedelta(days=25 if entry.weekday() == 0 else 27)


def etf(n, day=SWITCH, entry=OPEN, **changes):
    return reminder(n, trade_date=day, source=day, entry_date=entry, expected_exit=due(entry), **changes)


def stock(n, day=SWITCH, entry=OPEN, **changes):
    return leader(n, trade_date=day, entry_date=entry, expected_exit=due(entry), **changes)


def projection(day, *orders, hour=18):
    now = dt.datetime.combine(day, dt.time(hour), tzinfo=CST)
    result = book(*orders, now=now, first_day=PREVIOUS)
    a = result["account"]
    # Independently recompute outstanding costs from funded legs and holds.
    etfs = stocks = D(0)
    for row in result["rows"]:
        due = row["reserved"]
        if row["buy"] and not row["sell"]:
            due += row["buy"]["amount"] + row["buy"]["fee"]
        if row.get("asset") == "stock":
            stocks += due
        else:
            etfs += due
    cash = D(300000) + a["net"] - etfs - stocks
    assert cash == a["cash"] >= 0
    assert etfs == a["etf_used"] and stocks == a["stock_used"] <= 90000
    assert a["etf_available"] == max(0, min(210000 - etfs, cash - (90000 - stocks)))
    assert a["stock_available"] == min(90000 - stocks, cash)
    assert a["etf_available"] + a["stock_available"] <= cash
    return result


def test_cutover_uses_signal_day_and_never_liquidates_existing_positions():
    old = [etf(n, PREVIOUS, SWITCH) for n in (1, 2, 3)]
    before = projection(SWITCH, *old, hour=9)
    assert [r["planned"] for r in before["rows"]] == [100000] * 3
    initial = projection(SWITCH, *old)
    assert initial["counts"]["holding"] == 3
    assert initial["account"]["etf_used"] == 3 * ETF > 210000
    assert initial["account"]["etf_available"] == 0
    assert initial["account"]["stock_available"] == 300000 - 3 * ETF
    new = etf(4, state="unknown", entry_open=None, reason="entry_missing")
    blocked = projection(OPEN, new, stock(1), *old)
    assert blocked["rows"][2:] == initial["rows"]
    assert blocked["counts"]["unfilled"] == 2 and blocked["account"]["reserved"] == 0

    # Only evidence of a real scheduled settlement frees cash. Three old
    # exits at 11 release their costs and add profits without raising the cap.
    closed = [
        settled(n, trade_date=PREVIOUS, source=PREVIOUS, entry_date=SWITCH, exit_date=OLD_DUE, expected_exit=OLD_DUE)
        for n in (1, 2, 3)
    ]
    orders = [etf(n, OLD_DUE, DUE) for n in (5, 6, 7)] + [stock(n, OLD_DUE, DUE) for n in (1, 2, 3)]
    history = [*closed, new, stock(1)]
    plan = projection(OLD_DUE, *history, *orders)
    assert plan["account"]["cash"] == 300000 + 3 * PROFIT
    assert plan["account"]["etf_available"] == 210000 and plan["account"]["stock_available"] == 90000
    assert [r["planned"] for r in plan["rows"][:6]] == [100000, 100000, 0, 30000, 30000, 30000]
    after = projection(DUE, *history, *orders)
    assert after["counts"]["settled"] == 3 and after["counts"]["holding"] == 5
    assert after["account"]["etf_used"] == 2 * ETF and after["account"]["stock_used"] == 3 * STOCK


def test_same_batch_preview_open_and_close_use_one_cash_queue():
    orders = [etf(3), stock(4), stock(2), etf(1), stock(3), etf(2), stock(1)]
    plan = projection(SWITCH, *orders)
    rules = jsonable_encoder(plan["rules"])
    assert rules["reserve_from"] == "2026-12-31" and rules["etf_limit"] == 210000
    assert [r["planned"] for r in plan["rows"]] == [100000, 100000, 0, 30000, 30000, 30000, 0]
    assert plan["account"]["cash"] == 300000 and plan["account"]["reserved"] == 0
    opened = projection(OPEN, *orders)
    assert opened == projection(OPEN, *reversed(orders))
    assert opened["rows"][2]["state"] == "unfilled" and opened["rows"][2]["cash_before"] > ETF
    assert opened["rows"][3]["cash_before"] == 300000 - 2 * ETF
    assert opened["account"]["cash"] == 300000 - 2 * ETF - 3 * STOCK
    exits = [
        settled(n, trade_date=SWITCH, source=SWITCH, entry_date=OPEN, exit_date=DUE, expected_exit=DUE)
        for n in (1, 2, 3)
    ]
    exits.extend(
        sold(n, trade_date=SWITCH, source=SWITCH, entry_date=OPEN, exit_date=DUE, expected_exit=DUE)
        for n in (1, 2, 3, 4)
    )
    closed = projection(DUE, *exits)
    assert closed["counts"]["settled"] == 5 and closed["counts"]["unfilled"] == 2
    assert closed["account"]["cash"] == 300000 + 2 * PROFIT + 3 * D("2804.27")
    assert closed["account"]["etf_used"] == closed["account"]["stock_used"] == 0


def test_etf_sell_at_close_does_not_free_capacity_at_that_open():
    sale = settled(trade_date=SWITCH, source=SWITCH, entry_date=OPEN, expected_exit=DUE, exit_date=DUE)
    other = etf(2, MID - dt.timedelta(days=1), MID)
    same = etf(3, OLD_DUE, DUE)
    later = etf(4, DUE, NEXT)
    data = projection(NEXT, later, same, other, sale)
    future, rejected = data["rows"][:2]
    assert rejected["cash_before"] > ETF and rejected["state"] == "unfilled"
    assert future["cash_before"] == 300000 + PROFIT - ETF and future["state"] == "holding"
    assert data["account"]["etf_used"] == 2 * ETF
    # A failed sale reconciliation must not free even the following day's cash.
    failed = projection(NEXT, later, same, other, dict(sale, net_return=0.0))
    assert failed["rows"][0]["state"] == "unfilled"
    assert failed["account"]["etf_used"] == 2 * ETF and not failed["account"]["complete"]


@pytest.mark.parametrize(
    ("close", "net_return", "loss", "state"),
    [(8.86, -0.11435373, D("11435.3728929"), "holding"), (8.80, -0.12028898, D("12028.897782"), "unfilled")],
)
def test_loss_reduces_etf_headroom_even_when_one_stock_is_already_funded(close, net_return, loss, state):
    sale = settled(
        trade_date=SWITCH,
        source=SWITCH,
        entry_date=OPEN,
        expected_exit=DUE,
        exit_date=DUE,
        exit_close=close,
        net_return=net_return,
    )
    later = etf(3, DUE, NEXT)
    signal = MID - dt.timedelta(days=1)
    orders = (sale, etf(2, signal, MID), stock(1, signal, MID), later)
    plan = projection(DUE, *orders)
    room = 210000 - loss - ETF
    assert plan["account"]["net"] == -loss
    assert plan["account"]["etf_available"] == room < 100000
    assert plan["account"]["stock_available"] == 90000 - STOCK
    assert plan["rows"][0]["planned"] == 0
    actual = projection(NEXT, *orders)
    row = actual["rows"][0]
    assert row["state"] == state
    assert (row["buy"]["shares"] if row["buy"] else 0) == (9900 if room >= ETF else 0)
    assert actual["account"]["cash"] >= 90000 - STOCK
    unknown = projection(NEXT, *orders[:-1], dict(later, state="unknown", entry_open=None, reason="entry_missing"))
    assert unknown["rows"][0]["reserved"] == room
    assert unknown["account"]["cash"] == 90000 - STOCK


def test_unknown_etf_holds_only_unused_capacity_and_releases_it_when_resolved():
    unknowns = [etf(i, state="unknown", entry_open=None, reason="entry_missing") for i in (1, 2, 3, 4)]
    stocks = [stock(i, state="unknown", entry_open=None, reason="entry_missing") for i in (1, 2, 3)]
    pending = projection(OPEN, *stocks, *unknowns)
    assert [r["reserved"] for r in pending["rows"]] == [100000, 100000, 10000, 0, 30000, 30000, 30000]
    assert pending["rows"][3]["state"] == "unfilled"
    assert pending["account"]["cash"] == 0 and not pending["account"]["complete"]
    resolved = projection(OPEN, *stocks, etf(1), etf(2), *unknowns[2:])
    assert resolved["rows"][2]["reserved"] == 210000 - 2 * ETF
    assert resolved["account"]["etf_available"] == resolved["account"]["stock_available"] == 0
    final = projection(OPEN, *stocks, etf(1), etf(2), etf(3), etf(4))
    assert final["account"]["etf_available"] == final["account"]["cash"] == 210000 - 2 * ETF
