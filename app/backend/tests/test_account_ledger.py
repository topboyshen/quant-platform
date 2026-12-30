"""Independent cash examples, including repeated and competing ETF alerts."""

import datetime as dt
from decimal import Decimal as D

import pytest
from fastapi.encoders import jsonable_encoder

from qp.signals.account_ledger import build_ledger
from qp.signals.chain_base import CST
from qp.signals.return_convention import compute_ledger

START = dt.date(2025, 2, 6)
ENTRY = dt.date(2025, 2, 7)
EXIT = dt.date(2025, 3, 6)
NOW = dt.datetime(2025, 3, 12, 16, tzinfo=CST)


def reminder(n=1, **changes):
    data = dict(
        code=f"51000{n}",
        name=f"ETF{n}",
        kind="weekly",
        source=START,
        reference_basis="qfq",
        trade_date=START,
        decision_id=n,
        decision_uid=f"d{n}",
        attempt_id=f"a{n}",
        run_id=(changes.get("trade_date", START) - START).days + 1,
        outcome_uid=f"o{n}",
        revision=2,
        horizon=1,
        entry_date=ENTRY,
        entry_open=10,
        expected_exit=dt.date(2025, 3, 28),
        exit_date=None,
        exit_close=None,
        state="holding",
        reason="awaiting_exit",
        net_return=None,
        benchmark_code=None,
        benchmark_return=None,
        benchmark_entry_open=None,
        benchmark_exit_close=None,
    )
    data.update(changes)
    return data


def settled(n=1, **changes):
    # 9,900 shares at 10.005 with 29.71485 commission, sold for 10.9945 less 32.653665.
    # 510300 flat at 5 has 19,900 shares and costs both ways.
    data = reminder(
        n,
        state="settled",
        reason=None,
        horizon=20,
        expected_exit=EXIT,
        exit_date=EXIT,
        exit_close=11,
        net_return=0.09733681,
        benchmark_code="510300",
        benchmark_entry_open=5,
        benchmark_exit_close=5,
        benchmark_return=-0.001592,
    )
    data.update(changes)
    data["run_id"] = (data["trade_date"] - START).days + 1
    return data


def book(*rows, now=NOW, **changes):
    coverage = dict(first_day=START, last_day=now.date(), runs=24, incomplete_runs=0, invalid_sources=0)
    coverage.update(changes)
    return build_ledger({"rows": list(rows), "coverage": coverage}, now=now)


def test_empty_is_not_zero_profit_evidence_and_cutoff_requires_timezone():
    result = book(runs=0)
    assert result["account"]["cash"] == 300000 and not result["account"]["complete"]
    assert result["account"]["benchmark_net"] is result["account"]["excess"] is None
    assert not any(result["counts"].values())
    with pytest.raises(ValueError, match="time zone"):
        book(now=NOW.replace(tzinfo=None))


def test_settlement_balances_and_same_cost_control():
    result = book(settled())
    r = result["rows"][0]
    assert r["event_id"] == "510001:weekly:2025-02-06"
    assert r["state"] == "settled"
    assert r["buy"]["shares"] == r["sell"]["shares"] == 9900
    assert r["cash_before"] == 300000
    assert r["cash_after_buy"] == D("200920.78515")
    assert r["gross"] == 9900 and r["fees"] == D("62.368515") and r["slippage"] == D("103.95")
    assert r["net"] == D("9733.681485")
    assert r["benchmark"]["net"] == D("-159.2") and r["benchmark"]["buy"]["shares"] == 19900
    assert r["excess"] == D("9892.881485")
    a = result["account"]
    assert a["matched"] == 1 and a["complete"] and a["open_cost"] == 0
    assert r["cash_after_exit"] == a["cash"] == D("309733.681485")
    assert r["excess"] == a["excess"] and a["net"] == r["net"]
    assert jsonable_encoder(result)["rows"][0]["exit_date"] == str(EXIT)


def test_repeated_success_cannot_replace_initial_unfilled_or_move_entry():
    first = reminder(state="unfilled", reason="limit_up_no_executable_liquidity", entry_open=None)
    later = settled(2, code=first["code"], trade_date=ENTRY, entry_date=dt.date(2025, 2, 10))
    result = book(later, first)
    assert result == book(first, later)
    repeat, initial = result["rows"]
    assert repeat["state"] == "repeat" and repeat["first"] == START and repeat["run_id"] == later["run_id"]
    assert initial["event_id"] == repeat["event_id"] and initial["state"] == "unfilled"
    assert initial["cash_before"] == 300000 and repeat["cash_before"] is None
    assert result["counts"]["new"] == 1 and result["account"]["cash"] == 300000
    assert all(r["net"] is r["buy"] is r["sell"] is None for r in result["rows"])


def test_two_triggers_share_one_order_and_new_source_is_a_distinct_event():
    result = book(
        reminder(kind="weekly:cross"),
        reminder(kind="daily"),
        reminder(2, code="510001", source=ENTRY, trade_date=ENTRY, entry_date=dt.date(2025, 2, 10)),
    )
    assert result["counts"]["new"] == 3
    assert result["counts"]["holding"] == 2 and result["counts"]["unfilled"] == 1
    assert result["rows"][-1]["event_id"] == "510001:weekly%3Across:2025-02-06"
    assert result["rows"][-1]["cash_before"] is None
    assert result["account"]["open_cost"] == 2 * D("99079.21485")


def test_sale_at_close_cannot_fund_open_and_an_unfunded_order_cannot_later_sell():
    fourth = settled(
        4, trade_date=EXIT - dt.timedelta(days=1), entry_date=EXIT, exit_date=NOW.date(), expected_exit=NOW.date()
    )
    fifth = reminder(5, trade_date=EXIT, entry_date=EXIT + dt.timedelta(days=1))
    result = book(fifth, reminder(3), fourth, reminder(2), settled())
    rows = {r["decision_id"]: r for r in result["rows"]}
    assert rows[4]["state"] == "unfilled" and rows[4]["cash_before"] == 300000 - 3 * D("99079.21485")
    assert rows[4]["sell"] is None
    assert rows[5]["state"] == "holding" and rows[5]["cash_before"] == rows[1]["cash_after_exit"]
    assert result["counts"]["settled"] == 1 and result["account"]["net"] == rows[1]["net"]


def test_no_lookahead_and_no_cash_reuse_while_unknown():
    early = book(reminder(), now=dt.datetime.combine(ENTRY, dt.time(9, 29), tzinfo=CST))
    assert early["counts"]["pending"] == 1 and early["account"]["cash"] == 300000
    data = book(reminder(state="unknown", reason="entry_conflict"), reminder(2), reminder(3), reminder(4))
    assert data["counts"]["holding"] == 2 and data["counts"]["unfilled"] == 1
    assert data["account"]["reserved"] == 100000 and not data["account"]["complete"]
    assert data["account"]["cash"] + data["account"]["open_cost"] == 200000
    unknown = book(reminder(entry_date=None))
    assert unknown["counts"]["unknown"] == 1 and unknown["account"]["reserved"] == 100000


@pytest.mark.parametrize(
    "changes",
    [
        {"net_return": 0.09733682},
        {"exit_close": None},
        {"horizon": 5},
        {"exit_date": EXIT - dt.timedelta(days=1)},
        {"expected_exit": None},
        {"exit_close": float("nan")},
    ],
)
def test_invalid_sale_does_not_free_cash(changes):
    result = book(settled(**changes))
    row = result["rows"][0]
    assert row["state"] == "holding" and row["sell"] is None and row["net"] is None
    assert result["account"]["cash"] == row["cash_after_buy"] and not result["account"]["complete"]


@pytest.mark.parametrize(
    "changes",
    [
        {"benchmark_entry_open": 1e-100},
        {"benchmark_exit_close": 1e305},
        {"benchmark_code": "other"},
        {"benchmark_entry_open": None},
        {"benchmark_return": -0.001},
        {"benchmark_exit_close": float("inf")},
    ],
)
def test_missing_or_unreconciled_comparison_never_becomes_zero(changes):
    result = book(settled(), settled(2, **changes))
    a = result["account"]
    assert result["counts"]["settled"] == 2 and a["matched"] == 1 and not a["complete"]
    assert a["excess"] is a["benchmark_net"] is None
    assert a["net"] == D("19467.362970")


@pytest.mark.parametrize("reason", ["suspended_or_no_next_session_bar", "entry_bar_invalid", "late_reminder"])
def test_data_gaps_are_disclosed(reason):
    result = book(reminder(state="unfilled", reason=reason))
    assert result["counts"]["unfilled"] == 1 and not result["account"]["complete"]


def test_lot_boundary_and_minimum_sale_commission():
    assert book(reminder(entry_open=1000))["counts"]["unfilled"] == 1
    for price in [0.0021, 0.0999, 1.1234, 5.99, 100, 998, 999.2, 999.3]:
        reference = compute_ledger(price, 0.0001, notional=100000)
        r = book(
            settled(
                entry_open=price, exit_close=0.0001, net_return=round(reference.net_return, 8) if reference else None
            )
        )["rows"][0]
        if reference:
            assert r["buy"]["shares"] == reference.shares and r["sell"]["fee"] == 5
            assert float(r["net"]) == pytest.approx(100000 * reference.net_return)
        else:
            assert r["state"] == "unfilled"
