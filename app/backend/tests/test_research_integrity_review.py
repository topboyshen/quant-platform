"""Independent execution and valuation checks using synthetic, offline markets."""

import datetime as dt
import json
import math
import sqlite3
from contextlib import closing

import pytest
from test_research_protocol_p1 import research as research

pytestmark = pytest.mark.assets


def _sessions(start, count):
    days = (start + dt.timedelta(days=i) for i in range(2 * count + 5))
    return [day for day in days if day.weekday() < 5][:count]


def _event(qa, code, day):
    return qa.Event(code, code, code, day, day, (day,), "critical", False)


def test_c3_unfilled_exit_does_not_free_capital_across_years(research):
    weekly = research("net_income_compare")
    qa = weekly.qa
    days = [day for day in _sessions(dt.date(2024, 12, 3), 46) if day != dt.date(2025, 1, 1)]
    events = [_event(qa, "A", days[0]), _event(qa, "B", days[20])]
    bars = {
        code: {day: qa.Bar(day, 1, 1.2, 1, 1.2, 0 if code == "A" and i >= 20 else 1000) for i, day in enumerate(days)}
        for code in ("A", "B", qa.BENCHMARK_CODE)
    }
    rows = weekly.compute_horizon(events, days, bars, qa.PRIMARY_COST)
    assert rows[0].status == "unfillable" and rows[0].exit_date == dt.date(2024, 12, 31)
    assert rows[1].status == "matured" and rows[1].entry_date == dt.date(2025, 1, 2)
    assert [row.event.code for row in weekly.capacity_slots(rows)] == ["A"]
    for compare in (weekly, research("run_phase4_comparison")):
        result = compare.capacity_compounding(rows)
        assert result["n_selected"] == 1
        assert result["years"]["2025"]["n_trades"] == 0
        assert result["years"]["2025"]["profit_300k"] is None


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


def test_c3_infinite_close_does_not_erase_a_drawdown(research):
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
        db.execute("UPDATE bar SET close=? WHERE code=? AND date=?", (math.inf, code, days[10].isoformat()))
        broken = compare.summarize("C3", [event], days, compare.weekly.load_bars(db))
    assert broken["auxiliary"]["mdd_mean"] is None
    assert broken["auxiliary"]["mdd_median"] is None


def test_c13_unfilled_benchmark_is_not_a_zero_return_in_analysis(research, tmp_path, monkeypatch):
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
        db.executemany(
            "INSERT INTO bar VALUES (?,?,?,?,?,?)",
            (
                (target.code, day.isoformat(), price, price, volume, 6_000_000)
                for target in rotation.qa.TARGETS
                for i, day in enumerate(days)
                for price in [1 if i < 252 else 2]
                for volume in [0 if i == 251 and target.code == rotation.BENCHMARK else 5000]
            ),
        )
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
    result = json.loads(output.read_text())
    benchmark = result["benchmark_510300"]
    assert benchmark["max_positions"] == 0
    assert benchmark["missing_events"] == [{"execute": days[251].isoformat(), "missing": [rotation.BENCHMARK]}]
    assert benchmark["metrics"]["total_return"] is None
    assert all(value is None for value in benchmark["metrics"].values())
    assert benchmark["yearly"] and all(value is None for value in benchmark["yearly"].values())
    assert result["c13"]["metrics"]["total_return"] > 0
