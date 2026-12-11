"""Offline research invariants. The release tree need not contain research scripts."""

import csv
import datetime as dt
import importlib
import json
import sqlite3
from pathlib import Path

import pytest

pytestmark = pytest.mark.assets


def _cash_net(qa, entry, exit_price):
    """Independent lot-by-lot ledger for the phase-four primary-cost fixtures."""
    cost = qa.PRIMARY_COST
    buy = entry * (1 + cost.slippage)
    quantity = int(qa.NOTIONAL / buy / qa.LOT) * qa.LOT
    while quantity:
        paid = buy * quantity
        cash = qa.NOTIONAL - paid - max(cost.min_commission, paid * cost.commission_rate)
        if cash >= 0:
            proceeds = exit_price * (1 - cost.slippage) * quantity
            return (cash + proceeds - max(cost.min_commission, proceeds * cost.commission_rate)) / qa.NOTIONAL - 1
        quantity -= qa.LOT
    raise AssertionError("fixture must admit at least one lot")


@pytest.fixture
def research(monkeypatch):
    root = Path(__file__).resolve().parents[3] / "research"
    for folder in (
        "phase2-longhistory-20261209",
        "phase3-quality-20261210",
        "phase4-profit-candidates-20261210",
        "phase5-rotation-20261210",
    ):
        monkeypatch.syspath_prepend(str(root / folder))
    return importlib.import_module


@pytest.fixture
def blocked_signal():
    return {
        "code": "TEST",
        "name": "synthetic",
        "sector": "test",
        "data_date": "2021-05-21",
        "decision_date": "2021-05-21",
        "risk_level": "critical",
        "gate": "blocked",
        "oil_ambiguous": False,
        "dif": 1,
        "dea": 1,
        "weekly_close": 1,
    }


@pytest.mark.parametrize("script", ["net_income_compare", "run_phase4_comparison"])
def test_c3_first_blocked_decision_survives_future_permission(research, script, blocked_signal):
    aggregate = research("replay").aggregate_events
    compare = research(script)
    first = blocked_signal
    later = dict(first, decision_date="2021-05-27", risk_level="ok", gate="allowed")

    def build(days):
        rows = aggregate(days)
        if script == "run_phase4_comparison":
            return compare.build_candidates(rows, [])
        return compare.build_candidates(rows)

    before = build([first])
    after = build([first, later])
    assert before["C1"] == []
    assert after["C1"] == after["C2"]
    assert [event.first_allowed_date for event in after["C1"]] == [dt.date(2021, 5, 27)]
    assert [event.first_allowed_date for event in before["C3"]] == [dt.date(2021, 5, 21)]
    assert after["C3"] == before["C3"]
    assert build([later])["C3"] == []


def test_c3_preserves_every_prefix_and_separates_retrospective_count(research, blocked_signal):
    weekly = research("net_income_compare")
    aggregate = research("replay").aggregate_events
    first = dict(blocked_signal, code="A", decision_date="2021-05-24")
    history = [
        first,
        dict(first, code="B", decision_date="2021-05-25"),
        dict(first, decision_date="2021-05-26", gate="allowed", risk_level="ok"),
        dict(first, decision_date="2021-05-27", gate="allowed", risk_level="ok"),
    ]
    full_rows = aggregate(history)
    full = weekly.build_candidates(full_rows)
    for end, day in enumerate(history, start=1):
        prefix = weekly.build_candidates(aggregate(history[:end]))
        cutoff = dt.date.fromisoformat(day["decision_date"])
        for name, events in full.items():
            assert prefix[name] == [event for event in events if event.first_allowed_date <= cutoff]

    assert {e.code for e in full["C3"]} == {"A", "B"}
    assert weekly.weekly_protocol(full_rows)["historical_C3"]["n_events"] == 1
    calendar = [dt.date(2021, 5, day) for day in (21, 24, 25, 26, 27)]
    trade = weekly.qa.horizon_result(full["C3"][0], 1, calendar, {}, {}, weekly.qa.PRIMARY_COST)
    assert trade.entry_date == dt.date(2021, 5, 25)


@pytest.mark.parametrize("flag", ["", None, "unknown", "True"])
def test_c3_rejects_missing_or_inconsistent_first_gate(research, flag):
    weekly = research("net_income_compare")
    row = {
        "code": "TEST",
        "data_date": "2021-05-21",
        "first_decision_date": "2021-05-24",
        "allowed_first": flag,
        "allowed_any": "True",
        "allowed_dates": "2021-05-27",
    }
    with pytest.raises(ValueError, match="allowed_first"):
        weekly.build_candidates([row])
    assert len(weekly.build_candidates([dict(row, allowed_first="False")])["C3"]) == 1


@pytest.mark.parametrize("script", ["net_income_compare", "run_phase4_comparison"])
def test_c3_analysis_refuses_to_replace_existing_evidence(research, script, tmp_path):
    old = tmp_path / "previous.json"
    old.write_text("archive")
    command = [] if script == "run_phase4_comparison" else ["analyze"]
    with pytest.raises(SystemExit, match="output already exists"):
        research(script).main([*command, "--confirm-analysis", "--out", str(old)])
    assert old.read_text() == "archive"


def test_c13_equal_weight_uses_all_and_only_momentum_eligible_codes(research):
    rotation = research("c13_evaluation")
    start = dt.date(2024, 1, 1)
    days = [start + dt.timedelta(days=i) for i in range(365)]
    sessions = [day for day in days if day.weekday() < 5][:251]
    series = [{"date": day, "amount": 6_000_000, "close": 1.0} for day in sessions]
    mature = {f"old{i}": series for i in range(9)}
    bars = {
        **mature,
        "recent": series[-20:],
        "one_short": series[-250:],
        "illiquid": [dict(row, amount=1) for row in series],
        "no_signal_bar": series[:-1],
    }
    indices = rotation.index_bars(bars)
    selected, eligible = rotation.selection(bars, indices, sessions[-1])
    assert len(selected) == 8
    assert eligible == len(mature)
    equal = rotation.ew_weights(bars, indices, sessions[-1])
    assert equal == {code: 1 / len(mature) for code in mature}
    broad = rotation.ew_weights(bars, indices, sessions[-1], broad=True)
    assert set(broad) == {*mature, "one_short", "recent"}
    assert rotation.ew_weights(bars, indices, sessions[-2]) == {}


@pytest.mark.parametrize("benchmark_gap,missing_close", [(False, False), (True, False), (False, True)])
def test_c13_analysis_shares_each_signal_pool_and_retains_broad_control(
    research, tmp_path, monkeypatch, benchmark_gap, missing_close
):
    rotation = research("c13_evaluation")
    snapshot = tmp_path / "synthetic.sqlite"
    output = tmp_path / "comparison.json"
    start = dt.date(2023, 1, 2)
    days = [start + dt.timedelta(days=i) for i in range(400)]
    sessions = [day.isoformat() for day in days if day.weekday() < 5][:272]
    codes = [target.code for target in rotation.qa.TARGETS]
    recent = codes[-1]
    connection = sqlite3.connect(snapshot)
    try:
        connection.executescript("""
            CREATE TABLE calendar (date TEXT, is_open INTEGER);
            CREATE TABLE bar (code TEXT, date TEXT, open REAL, close REAL, volume REAL, amount REAL);
            CREATE TABLE adjust_factor (code TEXT, date TEXT, adj_open REAL, adj_close REAL);
        """)
        connection.executemany("INSERT INTO calendar VALUES (?, 1)", [(day,) for day in sessions])

        # 231 observations on the first signal, exactly 251 on the second.
        def rows():
            for code in codes:
                for i, day in enumerate(sessions):
                    if (code == recent and i < 20) or (benchmark_gap and code == rotation.BENCHMARK and i == 250):
                        continue
                    price = 2.0 if code == recent and i >= 252 else 1.0
                    yield code, day, price, price, rotation.MIN_AMOUNT

        connection.executemany("INSERT INTO bar VALUES (?, ?, ?, ?, 1000, ?)", rows())
        if missing_close:
            connection.execute("UPDATE bar SET close=NULL WHERE code=? AND date=?", (recent, sessions[-1]))
        connection.commit()
    finally:
        connection.close()
    monkeypatch.setattr(rotation, "EXPECTED_SNAPSHOT_SHA256", rotation.sha256_file(snapshot))
    args = [
        "analyze",
        "--snapshot",
        str(snapshot),
        "--start",
        sessions[251],
        "--end",
        sessions[-1],
        "--out",
        str(output),
        "--confirm-analysis",
    ]
    if missing_close:
        with pytest.raises(ValueError, match=rf"{recent}.*{sessions[-1]}.*close"):
            rotation.main(args)
        assert not output.exists()
        return
    assert rotation.main(args) == 0
    result = json.loads(output.read_text())
    assert result["meta"]["comparison_version"] == "phase5.same-pool.v2"
    top = result["c13"]["rebalances"]
    same = result["ew_same_pool_20d"]["rebalances"]
    broad = result["ew_broad_20d"]["rebalances"]
    assert [row["signal"] for row in top] == [sessions[250], sessions[270]]
    assert [row["execute"] for row in top] == [sessions[251], sessions[271]]
    assert [row["n_eligible"] for row in top] == ([38, 39] if benchmark_gap else [39, 40])
    for selected, control, wide in zip(top, same, broad, strict=True):
        assert selected["eligible"] == control["target"] == control["eligible"]
        assert set(selected["target"]) <= set(control["target"])
        expected_broad = set(codes)
        if benchmark_gap and selected["signal"] == sessions[250]:
            expected_broad.remove(rotation.BENCHMARK)
        assert wide["target"] == sorted(expected_broad)
        assert selected["signal"] == control["signal"] == wide["signal"]
        assert selected["execute"] == control["execute"] == wide["execute"]
    assert recent not in top[0]["eligible"]
    assert recent in top[1]["target"]
    spreads = result["return_spreads"]
    assert spreads["cagr"] is None
    total = spreads["total_return"]
    assert total["same_pool_minus_broad"] < 0
    assert total["top_minus_same_pool"] + total["same_pool_minus_broad"] == pytest.approx(total["top_minus_broad"])
    with pytest.raises(SystemExit, match="output already exists"):
        rotation.main(args)
    assert json.loads(output.read_text()) == result


@pytest.fixture
def rotation_market(research):
    rotation = research("c13_evaluation")
    start = dt.date(2023, 1, 2)
    days = [start + dt.timedelta(days=i) for i in range(400)]
    sessions = [day for day in days if day.weekday() < 5][:273]
    series = [
        {"date": day, "open": 1.0, "close": 1.0, "amount": rotation.MIN_AMOUNT, "volume": 1000} for day in sessions
    ]
    bars = {code: list(series) for code in (rotation.BENCHMARK, *(f"etf{i}" for i in range(8)))}
    return rotation, bars, sessions


def test_c13_lookback_cannot_stretch_across_a_missing_session(rotation_market):
    rotation, bars, days = rotation_market
    del bars["etf0"][125]
    bars["etf0"][250] = dict(bars["etf0"][250], close=2.0)
    indices = rotation.index_bars(bars)
    selected, size = rotation.selection(bars, indices, days[251])
    assert size == 8
    assert "etf0" not in {item["code"] for item in selected}
    assert "etf0" not in rotation.ew_weights(bars, indices, days[251])
    assert "etf0" in rotation.ew_weights(bars, indices, days[251], broad=True)


def test_c13_duplicate_quotes_cannot_supply_an_extra_session(rotation_market):
    rotation, bars, _ = rotation_market
    bars["etf0"].insert(50, bars["etf0"][50])
    with pytest.raises(ValueError, match="etf0"):
        rotation.index_bars(bars)


@pytest.mark.parametrize("signal_index", [251, 271])
def test_c13_cannot_compare_partial_top_eight_to_full_equal_weights(rotation_market, signal_index):
    rotation, bars, days = rotation_market
    for code in ("etf0", "etf1"):
        bars[code][signal_index] = dict(bars[code][signal_index], amount=0)
    with pytest.raises(ValueError, match=f"{days[signal_index]}.*7"):
        rotation.rebalance_plan(bars, rotation.index_bars(bars), days[252:])


def test_c13_suspended_symbols_cannot_be_bought_or_sold(rotation_market):
    rotation, bars, days = rotation_market
    for code in ("etf0", "etf1"):
        bars[code][-1] = dict(bars[code][-1], volume=0)
    shares = {"etf0": 100}
    cash, fills, traded, missing = rotation.trade(1000, shares, {"etf1": 1}, bars, rotation.index_bars(bars), days[-1])
    assert shares == {"etf0": 100}
    assert (cash, fills, traded, sorted(missing)) == (1000, [], 0, ["etf0", "etf1"])


def test_c13_frozen_position_stays_in_open_value_for_turnover(rotation_market):
    rotation, bars, days = rotation_market
    bars["etf7"].pop()
    portfolio = rotation.run_portfolio(bars, rotation.index_bars(bars), days[252:])
    assert portfolio["missing_events"] == [{"execute": days[-1].isoformat(), "missing": ["etf7"]}]
    assert portfolio["turnover"][1]["value_open"] == pytest.approx(portfolio["navs"][-2])


def test_c13_return_uses_actual_opening_cash(rotation_market):
    rotation, bars, days = rotation_market
    portfolio = rotation.run_portfolio(bars, rotation.index_bars(bars), days[252:], cash=300_000)
    assert portfolio["navs"][0] == 300_000
    assert portfolio["metrics"]["total_return"] == pytest.approx(portfolio["navs"][-1] / 300_000 - 1)


@pytest.mark.parametrize("script", ["net_income_compare", "run_phase4_comparison"])
@pytest.mark.parametrize("missing", ["exit", "benchmark", "entry"])
def test_c3_capacity_does_not_replace_a_trade_using_future_data(research, blocked_signal, script, missing):
    weekly = research("net_income_compare")
    compare = research(script)
    qa = weekly.qa
    days = [dt.date(2021, 5, 24) + dt.timedelta(days=i) for i in range(35)]
    calendar = [day for day in days if day.weekday() < 5]
    rows = research("replay").aggregate_events(
        [dict(blocked_signal, code=code, decision_date=calendar[i].isoformat()) for i, code in enumerate(("A", "B"))]
    )
    events = weekly.build_candidates(rows)["C3"]
    bars = {
        code: {day: qa.Bar(day, 1.0, close, 1.0, close, 1000) for day in calendar}
        for code, close in (("A", 1.1), ("B", 1.9), (qa.BENCHMARK_CODE, 1.0))
    }
    complete = weekly.compute_horizon(events, calendar, bars, qa.PRIMARY_COST)
    if missing == "benchmark":
        del bars[qa.BENCHMARK_CODE][calendar[20]]
    else:
        del bars["A"][calendar[1 if missing == "entry" else 20]]
    results = weekly.compute_horizon(events, calendar, bars, qa.PRIMARY_COST)
    compounding = compare.capacity_compounding(results)
    year = compounding["years"]["2021"]
    if missing == "exit":
        assert year["compounded_return"] is None
        assert year["profit_300k"] is None
        assert compounding["compound_2020_2025"] is None
        assert compounding["annualized_2020_2025"] is None
    else:
        expected = complete[1 if missing == "entry" else 0].net
        assert year["compounded_return"] == pytest.approx(expected)
    count = compare.capacity_count if script == "net_income_compare" else compare.capacity_counts
    assert count(results)["n_selected"] == compounding["n_selected"] == 1


@pytest.fixture(params=["net_income_compare", "run_phase4_comparison"])
def capacity_market(research, request):
    weekly = research("net_income_compare")
    compare = research(request.param)
    qa = weekly.qa
    start = dt.date(2023, 1, 2)
    days = [start + dt.timedelta(days=i) for i in range(35)]
    sessions = [day for day in days if day.weekday() < 5]
    events = [
        qa.Event(code, code, code, day, day, (day,), "critical", False)
        for code, day in zip(("A", "B"), sessions[:2], strict=True)
    ]
    bars = {
        code: {day: qa.Bar(day, 1, 1.1, 1, 1.1, 1000) for day in sessions} for code in ("A", "B", qa.BENCHMARK_CODE)
    }
    count = compare.capacity_count if compare is weekly else compare.capacity_counts
    return weekly, sessions, events, bars, count, compare.capacity_compounding


@pytest.mark.parametrize("missing_exit", [True, False])
@pytest.mark.parametrize("open_price,volume", [(1, 0), (1, -1), (1, float("inf")), (float("nan"), 1000), (1e6, 1000)])
def test_c3_unfillable_entry_does_not_take_capacity(capacity_market, missing_exit, open_price, volume):
    weekly, days, events, bars, count, compound = capacity_market
    qa = weekly.qa
    bars["A"][days[1]] = qa.Bar(days[1], open_price, 1.1, 1, 1.1, volume)
    if missing_exit:
        del bars["A"][days[20]]
    rows = weekly.compute_horizon(events, days, bars, qa.PRIMARY_COST)
    assert [item.event.code for item in weekly.capacity_slots(rows)] == ["B"]
    assert rows[0].net is None
    assert count(rows)["n_matured_events"] == 1
    assert compound(rows)["years"]["2023"]["compounded_return"] == pytest.approx(rows[1].net)


def test_c3_invalid_open_does_not_displace_a_pending_trade(capacity_market):
    weekly, days, events, bars, count, compound = capacity_market
    qa = weekly.qa
    bars["A"][days[1]] = qa.Bar(days[1], 1, 1.1, 1, 1.1, 0)
    rows = weekly.compute_horizon(events, days[:3], bars, qa.DOUBLE_COST)
    assert [item.event.code for item in weekly.capacity_slots(rows)] == ["B"]
    assert count(rows)["n_pending_selected"] == 1
    assert compound(rows)["years"]["2023"]["compounded_return"] is None


@pytest.mark.parametrize("index", [1, 20])
def test_c3_untradeable_benchmark_only_invalidates_excess(capacity_market, index):
    weekly, days, events, bars, count, compound = capacity_market
    qa = weekly.qa
    bars[qa.BENCHMARK_CODE][days[index]] = qa.Bar(days[index], 1, 1.1, 1, 1.1, 0)
    rows = weekly.compute_horizon(events, days, bars, qa.PRIMARY_COST)
    assert rows[0].status == "matured"
    assert rows[0].benchmark_net is None and rows[0].excess is None
    assert count(rows)["n_unpriced_selected"] == 0
    assert compound(rows)["years"]["2023"]["compounded_return"] == pytest.approx(_cash_net(qa, 1, 1.1))


@pytest.mark.parametrize("close,volume", [(1, 0), (float("inf"), 1000), (float("nan"), 1000)])
def test_c3_unfillable_exit_keeps_entry_without_fabricating_returns(capacity_market, close, volume):
    weekly, days, events, bars, count, compound = capacity_market
    qa = weekly.qa
    bars["A"][days[20]] = qa.Bar(days[20], 1, 1.1, 1, close, volume)
    rows = weekly.compute_horizon(events, days, bars, qa.PRIMARY_COST)
    assert [item.event.code for item in weekly.capacity_slots(rows)] == ["A"]
    assert rows[0].net is None
    assert count(rows)["n_unpriced_selected"] == 1
    assert compound(rows)["years"]["2023"]["compounded_return"] is None


def test_c3_already_entered_position_stays_in_capacity_at_sample_end(capacity_market):
    weekly, days, events, bars, count, compound = capacity_market
    for length in (20, 21, 2, 1):
        rows = weekly.compute_horizon(events, days[:length], bars, weekly.qa.PRIMARY_COST)
        selected = weekly.capacity_slots(rows)
        assert [item.event.code for item in selected] == (["A"] if length > 1 else [])
        capacity = count(rows)
        assert capacity["n_selected"] == compound(rows)["n_selected"] == int(length > 1)
        assert capacity["n_unpriced_selected"] == int(1 < length < 21)
        assert capacity["n_pending_selected"] == int(1 < length < 21)
        year = compound(rows)["years"]["2023"]
        if 1 < length < 21:
            assert selected[0].entry_date == days[1]
            assert selected[0].exit_date is None
            assert year == {"n_trades": 1, "compounded_return": None, "profit_300k": None}
            assert compound(rows)["compound_2020_2025"] is None
        elif length == 21:
            assert year["compounded_return"] == pytest.approx(rows[0].net)


def test_c3_nonoverlap_opportunities_require_a_fillable_entry(research):
    compare = research("run_phase4_comparison")
    qa = compare.qa
    start = dt.date(2023, 1, 2)
    days = [start + dt.timedelta(days=i) for i in range(5)]
    events = [qa.Event("A", "A", "A", day, day, (day,), "critical", False) for day in days]
    bars = {"A": {day: qa.Bar(day, 1, 1, 1, 1, 1000 if i == 2 else 0) for i, day in enumerate(days)}}
    rows = compare.weekly.compute_horizon(events, days, bars, qa.PRIMARY_COST)
    assert compare.nonoverlap_counts(rows[:1], days)["n_selected"] == 0
    assert compare.nonoverlap_counts(rows[-1:], days)["n_selected"] == 0
    assert compare.nonoverlap_counts(rows, days)["per_year"]["2023"] == 1


@pytest.mark.parametrize("script", ["net_income_compare", "run_phase4_comparison"])
@pytest.mark.parametrize(
    "missing",
    [
        "none",
        "benchmark",
        "exit",
        "null_open",
        "null_close",
        "null_volume",
        "null_benchmark",
        "unused_nulls",
        "adjusted",
        "null_adj_open",
        "null_adj_close",
    ],
)
def test_c3_sparse_analysis_preserves_net_returns_and_full_holm_family(
    research, script, blocked_signal, tmp_path, monkeypatch, missing
):
    compare = research(script)
    qa = compare.qa
    code = next(target.code for target in qa.TARGETS if target.code != qa.BENCHMARK_CODE)
    dates = [dt.date(2021, 5, 24) + dt.timedelta(days=i) for i in range(35)]
    days = [day.isoformat() for day in dates if day.weekday() < 5]
    event = dict(blocked_signal, code=code, decision_date=days[0])
    later = dict(event, decision_date=days[1], risk_level="ok", gate="allowed")
    events = tmp_path / "events.csv"
    row = research("replay").aggregate_events([event, later])[0]
    with events.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=row)
        writer.writeheader()
        writer.writerow(row)
    snapshot = tmp_path / "sparse.sqlite"
    connection = sqlite3.connect(snapshot)
    try:
        connection.executescript("""
            CREATE TABLE calendar (date TEXT, is_open INTEGER);
            CREATE TABLE bar (code TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL);
            CREATE TABLE adjust_factor (code TEXT, date TEXT, adj_open REAL, adj_high REAL, adj_low REAL, adj_close REAL);
        """)
        connection.executemany("INSERT INTO calendar VALUES (?, 1)", [(day,) for day in days])
        omit = {"exit": code, "benchmark": qa.BENCHMARK_CODE}.get(missing)
        connection.executemany(
            "INSERT INTO bar VALUES (?, ?, 1, 2, 1, 2, 1000)",
            [(c, day) for c in (code, qa.BENCHMARK_CODE) for day in days if (c, day) != (omit, days[20])],
        )
        if missing == "null_open":
            connection.execute("UPDATE bar SET open=NULL WHERE code=? AND date=?", (code, days[1]))
        elif missing == "null_close":
            connection.execute("UPDATE bar SET close=NULL WHERE code=? AND date=?", (code, days[20]))
        elif missing == "null_volume":
            connection.execute("UPDATE bar SET volume=NULL WHERE code=? AND date=?", (code, days[1]))
        elif missing == "null_benchmark":
            connection.execute("UPDATE bar SET volume=NULL WHERE code=? AND date=?", (qa.BENCHMARK_CODE, days[20]))
        elif missing == "unused_nulls":
            # A missing high, low or close on the entry day cannot cancel an opening fill.
            connection.execute(
                "UPDATE bar SET high=NULL, low=NULL, close=NULL WHERE code=? AND date=?", (code, days[1])
            )
        elif missing in {"adjusted", "null_adj_open", "null_adj_close"}:
            connection.executemany(
                "INSERT INTO adjust_factor VALUES (?, ?, ?, 4, 1, ?)",
                [
                    (code, days[1], None if missing == "null_adj_open" else 2, 3),
                    (code, days[20], 2, None if missing == "null_adj_close" else 3),
                ],
            )
        connection.commit()
    finally:
        connection.close()
    output = tmp_path / "results.json"
    monkeypatch.setattr(compare, "EXPECTED_EVENTS_SHA256", compare.sha256_file(events))
    args = ["--snapshot", str(snapshot), "--events", str(events), "--out", str(output), "--confirm-analysis"]
    if script == "net_income_compare":
        monkeypatch.setattr(compare, "EXPECTED_SNAPSHOT_SHA256", compare.sha256_file(snapshot))
        for field in ("EXPECTED_ALLOWED", "EXPECTED_CRITICAL_ALLOWED", "EXPECTED_FIRST_BLOCKED"):
            monkeypatch.setattr(compare, field, 1)
        args.insert(0, "analyze")
        family = {"C1", "C2", "C3"}
    else:
        family = {"C1", "C2", "C3", "C4"}
        monkeypatch.setattr(qa, "EXPECTED_SNAPSHOT_SHA256", compare.sha256_file(snapshot))
        monkeypatch.setattr(compare, "EXPECTED_C4_SHA256", compare.sha256_file(events))
        monkeypatch.setattr(compare, "EXPECTED_COUNTS", dict.fromkeys(family, 1))
        args.extend(["--c4", str(events)])
    assert compare.main(args) == 0
    result = json.loads(output.read_text())
    assert set(result["candidates"]) == family
    for row in result["candidates"].values():
        assert row["holm"]["reject"] is False
        assert row["worth_v2_hypothesis"] is False
    candidate = result["candidates"]["C3"]
    no_entry = missing in {"null_open", "null_volume", "null_adj_open"}
    no_exit = missing in {"exit", "null_close", "null_adj_close"}
    assert candidate["capacity"]["n_selected"] == int(not no_entry)
    assert candidate["capacity"]["n_unpriced_selected"] == int(no_exit)
    if no_entry or no_exit:
        assert candidate["primary"]["mean_net"] is None
        assert candidate["money"]["single_amount_from_median"] is None
    else:
        prices = (2, 3) if missing == "adjusted" else (1, 2)
        assert candidate["primary"]["mean_net"] == pytest.approx(_cash_net(qa, *prices))
    assert candidate["n_missing_benchmark"] == int(missing in {"benchmark", "null_benchmark"})


def test_c3_missing_pvalue_does_not_reduce_holm_family_size(research):
    adjusted = research("net_income_compare").holm({"C1": 0.02, "C2": 0.03, "C3": None})
    assert adjusted["C1"]["holm_threshold"] == pytest.approx(0.05 / 3)
    assert adjusted["C1"]["holm_adjusted_p"] == pytest.approx(0.06)
    assert adjusted["C3"]["holm_adjusted_p"] is None
    assert not any(row["reject"] for row in adjusted.values())


def test_c13_historical_calendar_switches_at_2020_without_borrowing_newer_quotes(research):
    rotation = research("c13_evaluation")
    db = sqlite3.connect(":memory:")
    try:
        db.executescript("""
            CREATE TABLE calendar (date TEXT, is_open INTEGER);
            CREATE TABLE bar (code TEXT, date TEXT, volume REAL);
            INSERT INTO bar VALUES ('510300', '2019-12-30', 0), ('510300', '2019-12-31', 100),
                                   ('510300', '2020-01-02', 100);
        """)
        before = dt.date(2019, 12, 31)
        after = dt.date(2020, 1, 2)
        assert rotation.build_calendar(db, before - dt.timedelta(days=1), before)[0] == [before]
        assert rotation.build_calendar(db, after, after)[0] == []
        db.execute("INSERT INTO calendar VALUES ('2020-01-03', 1)")
        assert rotation.build_calendar(db, before, dt.date(2020, 1, 3))[0] == [before, dt.date(2020, 1, 3)]
    finally:
        db.close()


@pytest.mark.parametrize("open_price", [float("inf"), 0, -1])
def test_c13_unusable_open_cannot_enter_momentum_or_portfolio(research, open_price):
    rotation = research("c13_evaluation")
    db = sqlite3.connect(":memory:")
    try:
        db.executescript("""
            CREATE TABLE bar (code TEXT, date TEXT, open REAL, close REAL, volume REAL, amount REAL);
            CREATE TABLE adjust_factor (code TEXT, date TEXT, adj_open REAL, adj_close REAL);
            INSERT INTO bar VALUES ('510300', '2024-01-02', 1, 1, 100, 10000000);
        """)
        db.execute("INSERT INTO adjust_factor VALUES ('510300', '2024-01-02', ?, 1)", (open_price,))
        assert rotation.load_bars(db) == {}
    finally:
        db.close()


@pytest.mark.parametrize("close", [None, float("inf"), 0, -1])
def test_c13_invalid_close_preserves_opening_fills_and_stops_valuation(rotation_market, close):
    rotation, _, days = rotation_market
    codes = [target.code for target in rotation.qa.TARGETS[:8]]
    day = days[251]
    code = codes[-1]
    db = sqlite3.connect(":memory:")
    try:
        db.executescript("""
            CREATE TABLE bar (code TEXT, date TEXT, open REAL, close REAL, volume REAL, amount REAL);
            CREATE TABLE adjust_factor (code TEXT, date TEXT, adj_open REAL, adj_close REAL);
        """)
        db.executemany(
            "INSERT INTO bar VALUES (?, ?, 1, 1, 1000, ?)",
            [(ticker, d.isoformat(), rotation.MIN_AMOUNT) for ticker in codes for d in days],
        )
        clean = rotation.load_bars(db)
        if close is None:
            db.execute("UPDATE bar SET close=NULL WHERE code=? AND date=?", (code, day.isoformat()))
        else:
            db.execute("INSERT INTO adjust_factor VALUES (?, ?, 1, ?)", (code, day.isoformat(), close))
        bars = rotation.load_bars(db)
    finally:
        db.close()
    indices = rotation.index_bars(bars)
    target = rotation.ew_weights(bars, indices, days[250])
    assert set(target) == set(codes)
    expected = rotation.trade(rotation.INITIAL, {}, target, clean, rotation.index_bars(clean), day)
    actual = rotation.trade(rotation.INITIAL, {}, target, bars, indices, day)
    assert len(expected[1]) == 8
    assert actual == expected
    with pytest.raises(ValueError, match=rf"{code}.*{day}.*close"):
        rotation.run_portfolio(bars, indices, [day])
    # Selling the position at the open eliminates the need to mark it at the close.
    shares = {code: 100}
    cash, fills, _, missing = rotation.trade(0, shares, {}, bars, indices, day)
    assert shares == {} and not missing and fills[0]["side"] == "sell"
    assert rotation.mark(cash, shares, bars, indices, day) == cash
    for signal in (day, days[270]):
        assert code not in rotation.ew_weights(bars, indices, signal)


@pytest.mark.parametrize("opening,closing", [(20, None), (20, 20), (None, 20), (None, None)])
def test_c13_partial_adjustment_does_not_mix_price_bases(research, opening, closing):
    rotation = research("c13_evaluation")
    day = dt.date(2024, 1, 2)
    code = "510300"
    db = sqlite3.connect(":memory:")
    try:
        db.executescript("""
            CREATE TABLE bar (code TEXT, date TEXT, open REAL, close REAL, volume REAL, amount REAL);
            CREATE TABLE adjust_factor (code TEXT, date TEXT, adj_open REAL, adj_close REAL);
            INSERT INTO bar VALUES ('510300', '2024-01-02', 10, 10, 100, 10000000);
        """)
        # With no adjustment row the complete raw quote remains usable.
        assert rotation.load_bars(db)[code][0]["open"] == 10
        db.execute("INSERT INTO adjust_factor VALUES (?, ?, ?, ?)", (code, day.isoformat(), opening, closing))
        bars = rotation.load_bars(db)
    finally:
        db.close()
    if opening is None:
        assert not bars
        return
    held = {}
    indices = rotation.index_bars(bars)
    cash, fills, _, missing = rotation.trade(rotation.INITIAL, held, {code: 1.0}, bars, indices, day)
    assert not missing and fills[0]["price"] == pytest.approx(20 * (1 + rotation.SLIPPAGE))
    if closing is None:
        with pytest.raises(ValueError, match=rf"{code}.*{day}.*close"):
            rotation.mark(cash, held, bars, indices, day)
    else:
        assert rotation.mark(cash, held, bars, indices, day) == cash + held[code] * closing
