"""Independent execution and valuation checks using synthetic, offline markets."""

import datetime as dt
import json
import math
import sqlite3
from contextlib import closing

import pytest
from test_research_protocol_p1 import research as research
from test_research_protocol_p1 import rotation_market as rotation_market

pytestmark = pytest.mark.assets


def _sessions(start, count):
    days = (start + dt.timedelta(days=i) for i in range(2 * count + 5))
    return [day for day in days if day.weekday() < 5][:count]


def _event(qa, code, day):
    return qa.Event(code, code, code, day, day, (day,), "critical", False)


def _cross_year_trades(research, exit_volume):
    weekly = research("net_income_compare")
    qa = weekly.qa
    days = [day for day in _sessions(dt.date(2024, 12, 3), 46) if day != dt.date(2025, 1, 1)]
    events = [_event(qa, "A", days[0]), _event(qa, "B", days[20])]
    bars = {
        code: {
            day: qa.Bar(day, 1, 1.2, 1, 1.2, exit_volume if code == "A" and i >= 20 else 1000)
            for i, day in enumerate(days)
        }
        for code in ("A", "B", qa.BENCHMARK_CODE)
    }
    return weekly, weekly.compute_horizon(events, days, bars, qa.PRIMARY_COST)


def test_c3_unfilled_exit_does_not_free_capital_across_years(research):
    weekly, rows = _cross_year_trades(research, 0)
    assert rows[0].status == "unfillable" and rows[0].exit_date == dt.date(2024, 12, 31)
    assert rows[1].status == "matured" and rows[1].entry_date == dt.date(2025, 1, 2)
    assert [row.event.code for row in weekly.capacity_slots(rows)] == ["A"]
    for compare in (weekly, research("run_phase4_comparison")):
        result = compare.capacity_compounding(rows)
        assert result["n_selected"] == 1
        assert result["years"]["2025"]["n_trades"] == 0
        assert result["years"]["2025"]["profit_300k"] is None


def test_c3_confirmed_exit_releases_capital_for_next_session(research):
    weekly, rows = _cross_year_trades(research, 1000)
    assert weekly.capacity_slots(rows) == rows
    for compare in (weekly, research("run_phase4_comparison")):
        result = compare.capacity_compounding(rows)
        for year, row in zip(("2024", "2025"), rows, strict=True):
            assert result["years"][year]["compounded_return"] == pytest.approx(row.net)
            assert result["years"][year]["n_trades"] == 1


def test_c3_cannot_buy_a_lot_if_commission_exceeds_cash(research):
    weekly = research("net_income_compare")
    qa = weekly.qa
    days = _sessions(dt.date(2024, 1, 2), 23)
    price = 9994
    cost = qa.PRIMARY_COST
    lot_amount = price * (1 + cost.slippage) * qa.LOT
    assert lot_amount <= qa.NOTIONAL < lot_amount * (1 + cost.commission_rate)
    bars = {"A": {day: qa.Bar(day, price, price, price, price, 1000) for day in days}}
    rows = weekly.compute_horizon([_event(qa, "A", days[0])], days, bars, cost)
    assert rows[0].status == "unfillable"
    assert rows[0].entry_price is None and rows[0].net is None
    assert weekly.capacity_count(rows)["n_selected"] == 0


@pytest.mark.parametrize("cost_name", ["PRIMARY_COST", "DOUBLE_COST"])
def test_c3_cash_funded_round_trip_preserves_affordable_fills(research, cost_name):
    weekly = research("net_income_compare")
    qa = weekly.qa
    cost = getattr(qa, cost_name)
    days = _sessions(dt.date(2024, 1, 2), 23)
    bars = {code: {day: qa.Bar(day, 51, 55, 50, 55, 1000) for day in days} for code in ("A", qa.BENCHMARK_CODE)}
    row = weekly.horizon_result(_event(qa, "A", days[0]), days, bars, cost)
    original = qa.simulate(51, 55, cost)
    assert original["buy_amount"] + original["buy_fee"] <= qa.NOTIONAL
    assert row.net == row.benchmark_net == original["net"]
    assert row.excess == 0


def test_c3_unaffordable_benchmark_does_not_cancel_a_valid_fill(research):
    weekly = research("net_income_compare")
    qa = weekly.qa
    days = _sessions(dt.date(2024, 1, 2), 23)
    bars = {
        code: {day: qa.Bar(day, price, price, price, price, 1000) for day in days}
        for code, price in (("A", 51), (qa.BENCHMARK_CODE, 9994))
    }
    row = weekly.horizon_result(_event(qa, "A", days[0]), days, bars, qa.PRIMARY_COST)
    assert row.status == "matured" and row.net is not None
    assert row.benchmark_net is None and row.excess is None


def test_c3_minimum_fee_and_extreme_budgets(research):
    weekly = research("net_income_compare")
    qa = weekly.qa
    cost = qa.CostModel("minimum", 0, 5, 0)
    assert weekly._buy((qa.NOTIONAL - 5) / qa.LOT, cost) == (qa.LOT, 0)
    assert weekly._buy((qa.NOTIONAL - 4) / qa.LOT, cost) is None
    assert weekly._buy(1e-320, cost) is None
    with pytest.raises(ValueError, match="non-finite sale"):
        weekly._net_return((qa.LOT, 0), 1e308, cost)


@pytest.mark.parametrize("invalid", [math.inf, -math.inf, 0, None])
def test_c3_infinite_close_does_not_erase_a_drawdown(research, invalid):
    compare = research("run_phase4_comparison")
    qa = compare.qa
    days = _sessions(dt.date(2024, 2, 1), 22)
    code = next(target.code for target in qa.TARGETS if target.code != qa.BENCHMARK_CODE)
    event = _event(qa, code, days[0])
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE bar(code TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL);
            CREATE TABLE adjust_factor(code TEXT, date TEXT, adj_open REAL, adj_high REAL, adj_low REAL, adj_close REAL);
        """)
        db.executemany(
            "INSERT INTO bar VALUES (?,?,1,1,0.5,?,10000)",
            [(code, day.isoformat(), 0.5 if i == 11 else 1) for i, day in enumerate(days)],
        )
        clean = compare.summarize("C3", [event], days, compare.weekly.load_bars(db))
        assert clean["auxiliary"]["mdd_mean"] == 0.5
        db.execute("UPDATE bar SET close=? WHERE code=? AND date=?", (invalid, code, days[10].isoformat()))
        broken = compare.summarize("C3", [event], days, compare.weekly.load_bars(db))
    assert clean["primary"] == broken["primary"]
    assert clean["auxiliary"]["n_mdd"] == broken["auxiliary"]["n_mdd_unavailable"] == 1
    assert broken["auxiliary"]["mdd_mean"] is None
    assert broken["auxiliary"]["mdd_median"] is None


def test_c13_unfilled_benchmark_is_not_a_zero_return_in_analysis(research, tmp_path, monkeypatch, capsys):
    rotation = research("c13_evaluation")
    snapshot = tmp_path / "bars.sqlite"
    output = tmp_path / "comparison.json"
    days = _sessions(dt.date(2023, 1, 3), 273)
    with closing(sqlite3.connect(snapshot)) as db:
        db.executescript("""
            CREATE TABLE calendar(date TEXT, is_open INTEGER);
            CREATE TABLE bar(code TEXT, date TEXT, open REAL, close REAL, volume REAL, amount REAL);
            CREATE TABLE adjust_factor(code TEXT, date TEXT, adj_open REAL, adj_close REAL);
        """)
        db.executemany("INSERT INTO calendar VALUES (?,1)", [(day.isoformat(),) for day in days])

        def rows():
            for target in rotation.qa.TARGETS:
                for i, day in enumerate(days):
                    price = 1 if i < 252 else 2
                    volume = 0 if i == 251 and target.code == rotation.BENCHMARK else 5000
                    yield target.code, day.isoformat(), price, price, volume, 6_000_000

        db.executemany("INSERT INTO bar VALUES (?,?,?,?,?,?)", rows())
        db.commit()
    monkeypatch.setattr(rotation, "EXPECTED_SNAPSHOT_SHA256", rotation.sha256_file(snapshot))
    args = [
        "analyze",
        "--snapshot",
        str(snapshot),
        "--start",
        days[251].isoformat(),
        "--end",
        days[-1].isoformat(),
        "--out",
        str(output),
        "--confirm-analysis",
    ]
    assert rotation.main(args) == 0
    assert "510300 buy-and-hold unavailable" in capsys.readouterr().out
    result = json.loads(output.read_text())
    benchmark = result["benchmark_510300"]
    assert benchmark["return_status"] == "benchmark_entry_unfilled"
    assert benchmark["max_positions"] == 0
    assert benchmark["missing_events"] == [{"execute": days[251].isoformat(), "missing": [rotation.BENCHMARK]}]
    assert benchmark["metrics"]["total_return"] is None
    assert all(value is None for value in benchmark["metrics"].values())
    assert benchmark["yearly"] and all(value is None for value in benchmark["yearly"].values())
    assert result["c13"]["metrics"]["total_return"] > 0


def test_c13_benchmark_requires_at_least_one_lot_even_with_a_valid_quote(rotation_market):
    rotation, bars, days = rotation_market
    indices = rotation.index_bars(bars)
    benchmark = rotation.run_portfolio(bars, indices, days[252:], rebalance_mode="benchmark", cash=50)
    assert benchmark["missing_events"] == []
    assert benchmark["return_status"] == "benchmark_entry_unfilled"
    assert benchmark["metrics"]["total_return"] is None
    assert benchmark["rolling_3y"] == {"n": 0, "min": None, "median": None, "max": None}
    funded = rotation.run_portfolio(bars, indices, days[252:], rebalance_mode="benchmark", cash=1000)
    assert funded["max_positions"] == 1 and funded["return_status"] == "available"
    assert funded["metrics"]["total_return"] == pytest.approx(funded["navs"][-1] / 1000 - 1)
