"""One cash balance across the ETF budget change, including the original 100k receipts."""

import datetime as dt
from decimal import Decimal as D

import pytest
from fastapi.encoders import jsonable_encoder
from test_account_ledger import book, reminder, settled
from test_stock_account import leader, sold

from qp.signals.chain_base import CST
from qp.signals.valuation import value_account

SWITCH = dt.date(2026, 12, 31)
PREVIOUS = dt.date(2026, 12, 30)
OPEN = dt.date(2027, 1, 4)
DUE = dt.date(2027, 1, 29)
NEXT = dt.date(2027, 2, 1)
MID = dt.date(2027, 1, 6)
OLD_DUE = dt.date(2027, 1, 28)
OLD_ETF = D("99079.21485")  # 9,900 at 10, including slippage and commission
ETF = D("69055.21035")  # 6,900 at the same price
STOCK = D("29037.99")  # 2,900 at 10 including costs
OLD_PROFIT = D("9733.681485")
PROFIT = D("6784.081035")


def due(entry):
    # Synthetic weekday calendar, closed for New Year on January 1.
    if entry == SWITCH:
        return OLD_DUE
    return entry + dt.timedelta(days=25 if entry.weekday() == 0 else 27)


def etf(n, day=SWITCH, entry=OPEN, **changes):
    return reminder(n, trade_date=day, source=day, entry_date=entry, expected_exit=due(entry), **changes)


def stock(n, day=SWITCH, entry=OPEN, **changes):
    return leader(n, trade_date=day, entry_date=entry, expected_exit=due(entry), **changes)


def receipt(n=1, **changes):
    return settled(n, trade_date=SWITCH, source=SWITCH, entry_date=OPEN, expected_exit=DUE, exit_date=DUE, **changes)


def projection(day, *orders, hour=18):
    now = dt.datetime.combine(day, dt.time(hour), tzinfo=CST)
    result = book(*orders, now=now, first_day=PREVIOUS)
    a = result["account"]
    # Independently recompute outstanding costs from funded legs and holds.
    etfs = stocks = D(0)
    slots = 0
    for row in result["rows"]:
        due = row["reserved"]
        if row["buy"] and not row["sell"]:
            due += row["buy"]["amount"] + row["buy"]["fee"]
        if row.get("asset") == "stock":
            stocks += due
        else:
            etfs += due
            slots += int(due > 0)
    cash = D(300000) + a["net"] - etfs - stocks
    assert cash == a["cash"] >= 0
    assert etfs == a["etf_used"] and stocks == a["stock_used"] <= 90000
    assert a["etf_slots_used"] == slots
    assert a["etf_available"] == (0 if slots >= 3 else max(0, min(210000 - etfs, cash - (90000 - stocks))))
    assert a["stock_available"] == min(90000 - stocks, cash)
    assert a["etf_available"] + a["stock_available"] <= cash
    return result


def test_cutover_uses_signal_day_and_never_liquidates_existing_positions():
    old = [etf(n, PREVIOUS, SWITCH) for n in (1, 2, 3)]
    before = projection(SWITCH, *old, hour=9)
    assert [r["planned"] for r in before["rows"]] == [100000] * 3
    initial = projection(SWITCH, *old)
    assert initial["counts"]["holding"] == 3
    assert initial["account"]["etf_used"] == 3 * OLD_ETF > 210000
    assert initial["account"]["etf_available"] == 0
    assert initial["account"]["stock_available"] == 300000 - 3 * OLD_ETF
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
    assert plan["account"]["cash"] == 300000 + 3 * OLD_PROFIT
    assert plan["account"]["benchmark_net"] == 3 * D("-159.20")
    assert plan["account"]["etf_available"] == 210000 and plan["account"]["stock_available"] == 90000
    assert [r["planned"] for r in plan["rows"][:6]] == [70000, 70000, 70000, 30000, 30000, 30000]
    after = projection(DUE, *history, *orders)
    assert after["counts"]["settled"] == 3 and after["counts"]["holding"] == 6
    assert after["account"]["etf_used"] == 3 * ETF and after["account"]["stock_used"] == 3 * STOCK


def test_same_batch_preview_open_and_close_use_one_cash_queue():
    orders = [etf(3), stock(4), stock(2), etf(1), stock(3), etf(2), stock(1), etf(4)]
    plan = projection(SWITCH, *orders)
    rules = jsonable_encoder(plan["rules"])
    assert rules["reserve_from"] == "2026-12-31" and rules["etf_limit"] == 210000
    assert rules["notional"] == 70000 and rules["etf_max_positions"] == 3
    assert [r["planned"] for r in plan["rows"]] == [70000, 70000, 70000, 0, 30000, 30000, 30000, 0]
    assert plan["account"]["cash"] == 300000 and plan["account"]["reserved"] == 0
    opened = projection(OPEN, *orders)
    assert opened == projection(OPEN, *reversed(orders))
    assert opened["rows"][3]["state"] == "unfilled" and opened["rows"][3]["cash_before"] > ETF
    assert opened["rows"][4]["cash_before"] == 300000 - 3 * ETF
    assert opened["account"]["cash"] == 300000 - 3 * ETF - 3 * STOCK
    exits = [receipt(n) for n in (1, 2, 3, 4)]
    exits.extend(
        sold(n, trade_date=SWITCH, source=SWITCH, entry_date=OPEN, exit_date=DUE, expected_exit=DUE)
        for n in (1, 2, 3, 4)
    )
    closed = projection(DUE, *exits)
    assert closed["counts"]["settled"] == 6 and closed["counts"]["unfilled"] == 2
    assert closed["account"]["cash"] == 300000 + 3 * PROFIT + 3 * D("2804.27")
    assert closed["account"]["etf_used"] == closed["account"]["stock_used"] == 0


def test_etf_sell_at_close_does_not_free_capacity_at_that_open():
    sale = receipt()
    others = [etf(n, MID - dt.timedelta(days=1), MID) for n in (2, 3)]
    same = etf(4, OLD_DUE, DUE)
    later = etf(5, DUE, NEXT)
    data = projection(NEXT, later, same, *others, sale)
    future, rejected = data["rows"][:2]
    assert rejected["cash_before"] > ETF and rejected["state"] == "unfilled"
    assert future["cash_before"] == 300000 + PROFIT - 2 * ETF and future["state"] == "holding"
    assert data["account"]["etf_used"] == 3 * ETF
    # A failed sale reconciliation must not free even the following day's cash.
    failed = projection(NEXT, later, same, *others, dict(sale, net_return=0.0))
    assert failed["rows"][0]["state"] == "unfilled"
    assert failed["account"]["etf_used"] == 3 * ETF and not failed["account"]["complete"]


@pytest.mark.parametrize(
    ("close", "net_return", "loss", "state"),
    [(9.70, -0.03126024, D("2178.7443105"), "holding"), (9.60, -0.04115233, D("2868.192414"), "unfilled")],
)
def test_loss_reduces_etf_headroom_even_when_one_stock_is_already_funded(close, net_return, loss, state):
    sale = receipt(exit_close=close, net_return=net_return)
    later = etf(4, DUE, NEXT)
    signal = MID - dt.timedelta(days=1)
    orders = (sale, etf(2, signal, MID), etf(3, signal, MID), stock(1, signal, MID), later)
    plan = projection(DUE, *orders)
    room = 210000 - loss - 2 * ETF
    assert plan["account"]["net"] == -loss
    assert plan["account"]["etf_available"] == room < 70000
    assert plan["account"]["stock_available"] == 90000 - STOCK
    assert plan["rows"][0]["planned"] == 0
    actual = projection(NEXT, *orders)
    row = actual["rows"][0]
    assert row["state"] == state
    assert (row["buy"]["shares"] if row["buy"] else 0) == (6900 if room >= ETF else 0)
    assert actual["account"]["cash"] >= 90000 - STOCK
    unknown = projection(NEXT, *orders[:-1], dict(later, state="unknown", entry_open=None, reason="entry_missing"))
    assert unknown["rows"][0]["reserved"] == room
    assert unknown["account"]["cash"] == 90000 - STOCK


def test_unknown_etf_holds_only_unused_capacity_and_releases_it_when_resolved():
    unknowns = [etf(i, state="unknown", entry_open=None, reason="entry_missing") for i in (1, 2, 3, 4)]
    stocks = [stock(i, state="unknown", entry_open=None, reason="entry_missing") for i in (1, 2, 3)]
    pending = projection(OPEN, *stocks, *unknowns)
    assert [r["reserved"] for r in pending["rows"]] == [70000, 70000, 70000, 0, 30000, 30000, 30000]
    assert pending["rows"][3]["state"] == "unfilled"
    assert pending["account"]["cash"] == 0 and not pending["account"]["complete"]
    resolved = projection(OPEN, *stocks, etf(1), etf(2), *unknowns[2:])
    assert resolved["rows"][2]["reserved"] == 70000
    assert resolved["account"]["etf_available"] == resolved["account"]["stock_available"] == 0
    final = projection(OPEN, *stocks, etf(1), etf(2), etf(3), etf(4))
    assert final["account"]["etf_available"] == 0
    assert final["account"]["cash"] == 210000 - 3 * ETF > 0


@pytest.mark.parametrize(
    "third", [dict(entry_open=400), dict(state="unknown", reason="entry_missing", entry_open=None)]
)
def test_three_positions_block_a_fourth_even_if_the_four_orders_fit_the_cash_ceiling(third):
    # At this synthetic price a 70k order buys one lot. Four would cost
    # 160,128.024. Even two lots plus a 70k reserve still leave room for one.
    first = [etf(i, entry_open=400) for i in (1, 2)]
    orders = [*first, etf(3, **third), etf(4, entry_open=400)]
    opened = projection(OPEN, *orders)
    last = opened["rows"][-1]
    assert opened["account"]["etf_used"] + D("40032.006") < 210000
    assert opened["account"]["etf_slots_used"] == 3 and opened["account"]["etf_available"] == 0
    assert last["state"] == "unfilled" and last["source_reason"] == "etf_slots"
    later = etf(5, OPEN, OPEN + dt.timedelta(days=1))
    plan = projection(OPEN, later, *orders)
    assert plan["rows"][0]["planned"] == 0 and plan["rows"][0]["source_reason"] == "etf_slots"


def test_one_lot_must_fit_the_new_budget_with_fees_or_the_next_order_can_use_the_slot():
    # One 100-share lot at 699.50 fits the old order but exceeds 70k with costs.
    orders = [etf(1, entry_open=699.50), etf(2), etf(3), etf(4)]
    early = projection(SWITCH, *orders)
    assert [r["planned"] for r in early["rows"]] == [70000, 70000, 70000, 0]
    opened = projection(OPEN, *orders)
    first = opened["rows"][0]
    assert first["state"] == "unfilled" and first["source_reason"] == "notional_below_one_board_lot"
    assert opened["rows"][-1]["state"] == "holding" and opened["account"]["etf_slots_used"] == 3
    assert opened["account"]["cash"] == 300000 - 3 * ETF


def test_two_old_lots_leave_a_free_slot_but_only_a_partial_hold():
    legacy = [etf(n, PREVIOUS, SWITCH) for n in (1, 2)]
    skipped = projection(OPEN, *legacy, etf(3))
    assert skipped["account"]["etf_slots_used"] == 2
    assert skipped["rows"][0]["state"] == "unfilled" and skipped["rows"][0]["source_reason"] == "etf_limit"
    assert skipped["account"]["etf_available"] == 210000 - 2 * OLD_ETF
    unsure = projection(OPEN, *legacy, etf(3, state="unknown", reason="entry_missing", entry_open=None))
    assert unsure["account"]["etf_slots_used"] == 3
    assert unsure["rows"][0]["reserved"] == 210000 - 2 * OLD_ETF
    assert unsure["account"]["cash"] == 90000


def test_original_receipts_are_checked_before_repricing_both_actual_and_benchmark():
    data = projection(DUE, receipt())
    (row,) = data["rows"]
    assert row["buy"]["shares"] == row["sell"]["shares"] == 6900
    assert row["buy"]["amount"] + row["buy"]["fee"] == ETF
    assert row["sell"]["amount"] - row["sell"]["fee"] == D("75839.291385")
    assert row["gross"] == 6900 and row["fees"] == D("43.468965") and row["slippage"] == D("72.45")
    assert row["net"] == PROFIT and row["benchmark"]["net"] == D("-111.20")
    assert row["benchmark"]["buy"]["shares"] == row["benchmark"]["sell"]["shares"] == 13900
    assert row["excess"] == data["account"]["excess"] == PROFIT + D("111.20")
    # Forged 70k rates match the re-sized legs, but never the original
    # 100k source receipts. They cannot validate either leg.
    wrong = projection(DUE, receipt(net_return=0.09691544))
    assert wrong["rows"][0]["state"] == "holding" and wrong["account"]["cash"] == 300000 - ETF
    bad_control = projection(DUE, receipt(benchmark_return=-0.00158857))
    assert bad_control["account"]["cash"] == 300000 + PROFIT
    assert bad_control["account"]["excess"] is None and not bad_control["account"]["complete"]


def test_signal_day_drives_lot_size_and_marks_while_two_budgets_coexist():
    old = etf(1, PREVIOUS, SWITCH)
    # New decision may use a prior weekly bar. Its signal date still sets the budget.
    new = dict(etf(2), source=PREVIOUS)
    data = projection(OPEN, old, new)
    assert [row["buy"]["shares"] for row in data["rows"]] == [6900, 9900]
    assert data["account"]["etf_slots_used"] == 2
    assert data["account"]["etf_used"] == ETF + OLD_ETF
    days = [SWITCH] + [d for i in range(26) if (d := OPEN + dt.timedelta(days=i)).weekday() < 5]
    window = dict(
        sessions=[SWITCH, OPEN],
        latest_close=OPEN,
        previous_session=SWITCH,
        today_state="open",
        open_days=days,
        gaps=[],
        closes={
            (day, code): dict(price=D(price), basis="qfq", run_id=1, outcome_uid=None)
            for day, code, price in [(SWITCH, old["code"], 9), (OPEN, old["code"], 11), (OPEN, new["code"], 11)]
        },
    )
    marks = value_account(data, window, now=dt.datetime.combine(OPEN, dt.time(18), tzinfo=CST))
    assert marks["market_value"] == 11 * (6900 + 9900)
    assert marks["equity"] == D("316665.5748")
    assert marks["liquidation_pnl"] == PROFIT + OLD_PROFIT
    assert marks["maximum"]["trough_day"] == SWITCH and marks["maximum"]["amount"] == OLD_ETF - 89100
    assert marks["series"][-1] == dict(day=OPEN, equity=marks["equity"])
