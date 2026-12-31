"""Independent cash, fee and valuation examples for the single mixed account."""

from decimal import Decimal as D

import pytest
from fastapi.encoders import jsonable_encoder
from test_account_ledger import ENTRY, EXIT, START, book, reminder, settled
from test_valuation import MON, ONE, TUE, _at, _quote, _window

from qp.signals.valuation import value_account

BUY_COST = D("29037.99")
ETF_COST = D("99079.21485")


def leader(n=1, **changes):
    day = changes.get("trade_date", START)
    row = reminder(
        asset="stock",
        code=f"60000{n}",
        sector=f"51200{n}",
        rank=n,
        kind="leader",
        source=day,
        trade_date=day,
        reference_basis="stock_raw",
        decision_id=-(1000 * (day - START).days + n),
        horizon=20,
        entry_open=D(10),
    )
    row.update(changes)
    return row


def sold(n=1, **changes):
    return dict(
        leader(n, state="settled", reason=None, expected_exit=EXIT, exit_date=EXIT, exit_close=D(11)), **changes
    )


def test_realized_fen_costs_reconcile_without_an_imputed_benchmark():
    data = book(sold(), settled())
    etf, stock = data["rows"]
    # ETF exits first at the close, while the stock purchase still occupies cash.
    standalone = book(settled())["rows"][0]
    assert etf == dict(standalone, cash_after_exit=standalone["cash_after_exit"] - BUY_COST)
    assert stock["event_id"] == "600001:leader:2025-02-06"
    assert stock["cash_before"] == 300000 - ETF_COST
    assert stock["cash_after_buy"] == 300000 - ETF_COST - BUY_COST
    assert stock["buy"] == dict(
        shares=2900,
        price=10,
        fill=D("10.01"),
        amount=29029,
        slippage=29,
        commission=D("8.70"),
        transfer=D("0.29"),
        stamp=0,
        fee=D("8.99"),
    )
    assert stock["sell"] == dict(
        shares=2900,
        price=11,
        fill=D("10.989"),
        amount=D("31868.10"),
        slippage=D("31.90"),
        commission=D("9.57"),
        transfer=D("0.32"),
        stamp=D("15.95"),
        fee=D("25.84"),
    )
    assert stock["gross"] == 2900 and stock["slippage"] == D("60.90")
    assert stock["fees"] == D("34.83") and stock["net"] == D("2804.27")
    account = data["account"]
    assert account["stock_used"] == account["open_cost"] == account["reserved"] == 0
    assert account["complete"] and account["matched"] == 1
    assert account["net"] == D("12537.951485")
    assert account["cash"] == stock["cash_after_exit"] == D("312537.951485")
    assert account["excess"] is account["benchmark_net"] is stock["benchmark"] is None
    assert jsonable_encoder(data)["rules"]["stock"] == {
        "notional": 30000,
        "limit": 90000,
        "slippage_rate": 0.001,
        "stamp_duty_rate": 0.0005,
        "transfer_rate": 0.00001,
    }


def test_minimum_fee_tick_and_lot_boundary():
    row = book(sold(entry_open=D("150.00"), exit_close=D("99.99")))["rows"][0]
    assert row["buy"]["shares"] == 100 and row["buy"]["fee"] == D("5.15")
    assert row["sell"]["commission"] == row["sell"]["stamp"] == 5
    assert row["sell"]["transfer"] == D("0.10") and row["sell"]["slippage"] == 10
    assert row["net"] == D("-5041.25")
    too_dear = book(sold(entry_open=D("300")))
    assert too_dear["counts"]["unfilled"] == 1 and too_dear["account"]["cash"] == 300000


def test_queue_matches_rank_instead_of_code_or_favorable_result():
    stocks = [leader(1, rank=4), leader(4, rank=1), leader(2), sold(3)]
    inputs = [*stocks, reminder(2), reminder()]
    early = book(*inputs, now=_at(ENTRY, 9, 29))
    assert early == book(*reversed(inputs), now=_at(ENTRY, 9, 29))
    assert early["account"]["cash"] == 300000 and early["account"]["stock_used"] == 0
    assert [r["planned"] for r in early["rows"]] == [100000, 100000, 30000, 30000, 30000, 0]
    now = _at(ENTRY, 16)
    actual = book(*inputs, now=now)
    assert [r["code"] for r in actual["rows"]] == ["510001", "510002", "600004", "600002", "600003", "600001"]
    assert actual["rows"][-1]["source_reason"] == "stock_limit"
    assert actual["rows"][-1]["state"] == "unfilled"
    assert actual["account"]["stock_used"] == BUY_COST * 3
    assert actual["account"]["cash"] == 300000 - ETF_COST * 2 - BUY_COST * 3
    third = reminder(3)
    short = book(*inputs, third, now=now)
    assert short["counts"]["holding"] == 3 and short["counts"]["unfilled"] == 4
    assert short["account"]["stock_used"] == 0 and short["rows"][-1]["source_reason"] == "stock_cash"
    assert book(*inputs, third)["account"]["net"] == 0


def test_unknown_entry_is_funded_once_and_blocks_repeated_leader():
    first = leader(state="unknown", entry_open=None, reason="entry_missing")
    more = leader(trade_date=ENTRY, entry_date=MON)
    batch = [leader(n, trade_date=ENTRY, entry_date=MON) for n in (2, 3, 4)]
    before = book(first, more, *batch, now=_at(MON, 9))
    assert [r["planned"] for r in before["rows"][:4]] == [0, 30000, 30000, 0]
    assert before["rows"][0]["source_reason"] == "stock_duplicate"
    after = book(first, more, *batch, now=_at(MON, 10))
    assert after["counts"]["unknown"] == 1 and after["counts"]["unfilled"] == 2
    assert after["account"]["reserved"] == 30000
    assert after["account"]["stock_used"] == 30000 + BUY_COST * 2
    assert not after["account"]["complete"]
    assert after["rows"][0]["state"] == "unfilled" and after["rows"][0]["source_reason"] == "stock_duplicate"
    missing = book(reminder(), reminder(2), reminder(3), first)
    assert missing["account"]["reserved"] == 0 and missing["counts"]["unknown"] == 0


def test_no_same_day_reuse_of_sector_limit_or_duplicate_after_earlier_sale():
    same_day = leader(trade_date=EXIT - ONE, entry_date=EXIT)
    different = leader(4, trade_date=EXIT - ONE, entry_date=EXIT)
    next_day = leader(trade_date=EXIT, entry_date=EXIT + ONE)
    data = book(next_day, different, leader(3), same_day, sold(), leader(2))
    fresh, same, fourth = data["rows"][:3]
    assert fresh["state"] == "holding" and same["source_reason"] == "stock_duplicate"
    assert fourth["source_reason"] == "stock_limit"
    assert data["account"]["cash"] == 300000 + D("2804.27") - 3 * BUY_COST
    assert data["account"]["stock_used"] == 3 * BUY_COST


@pytest.mark.parametrize("invalid", [None, D("0"), D("10.001"), D("NaN"), D("Infinity")])
def test_invalid_tick_cannot_fund_or_settle_a_trade(invalid):
    entry = book(sold(entry_open=invalid))
    assert entry["counts"]["unknown"] == 1 and entry["account"]["reserved"] == 30000
    sale = book(sold(exit_close=invalid))
    assert sale["counts"]["holding"] == 1 and sale["account"]["cash"] == 300000 - BUY_COST
    assert sale["account"]["stock_used"] == BUY_COST and not sale["account"]["complete"]


def test_unfilled_missing_or_blocked_stock_never_manufactures_a_sale():
    refused = leader(reason_text="停牌，未买入", reason="stock_suspended", state="unfilled")
    assert book(refused)["rows"][0]["reason"] == "停牌，未买入"
    for row in (
        sold(exit_date=EXIT - ONE),
        sold(horizon=19),
        leader(reason="limit_down_no_executable_liquidity"),
    ):
        account = book(row)
        assert account["rows"][0]["state"] == "holding"
        assert account["account"]["cash"] == 300000 - BUY_COST
        assert account["account"]["stock_used"] == BUY_COST and not account["account"]["complete"]


def test_stock_marks_and_estimated_sale_use_same_day_and_cost_basis():
    now = _at(TUE, 10)
    data = book(reminder(), leader(), now=now)
    window = _window(now)
    for day, price in [(ENTRY, 10), (MON, 11)]:
        window["closes"][day, "600001"] = dict(price=D(price), basis="stock_raw", run_id=None, outcome_uid=None)
    live = _quote(now, price="10")
    live["600001"] = live["510001"]
    v = value_account(data, window, now=now, quotes=live)
    assert v["mode"] == "close" and v["basis_day"] == MON and v["issues"]
    assert v["series"][0]["equity"] == 300000 - ETF_COST - BUY_COST + 128000
    assert v["equity"] == 300000 - ETF_COST - BUY_COST + 140800
    assert v["maximum"]["amount"] == ETF_COST + BUY_COST - 128000
    assert v["positions"][1]["floating"] == D("2862.01")
    assert v["positions"][1]["liquidation_pnl"] == D("2804.27")
    window["closes"][MON, "600001"]["price"] = D("11.001")
    gap = value_account(data, window, now=now, quotes=live)
    assert gap["equity"] is gap["maximum"] is gap["drawdown"] is None
    assert gap["positions"][0]["price"] == 11 and gap["positions"][1]["price"] is None


def test_stock_settlement_replaces_its_mark_in_closing_equity():
    now = _at(EXIT)
    data = book(sold(), now=now)
    window = _window(now)
    for day in window["sessions"][:-1]:
        window["closes"][day, "600001"] = dict(price=D(10), basis="stock_raw", run_id=None, outcome_uid=None)
    v = value_account(data, window, now=now)
    assert v["series"][-1]["equity"] == v["equity"] == D("302804.27")
    assert v["pnl"] == v["liquidation_pnl"] == D("2804.27")
    assert v["maximum"]["amount"] == D("37.99") and v["drawdown"]["amount"] == 0
