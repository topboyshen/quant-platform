"""Prespecified return comparisons on invented bars. No broker, runtime or wall clock."""

from __future__ import annotations

import csv
import datetime as dt
import gzip
import hashlib
import json
import math
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from qp.research.personal.ledger import INITIAL, Account, Scenario
from qp.research.personal.market import Action, Bar, Date, Market
from qp.research.return_sources.__main__ import TABLES, main, write_report
from qp.research.return_sources.diagnostics import bridge, overhead, paired_interval, screen, windows_summary
from qp.research.return_sources.risk import BOOKS, Estimate, Portfolio, annual_volatility, estimate, schedule, size
from qp.research.return_sources.study import PROTOCOL, build

CODES = [str(510300 + n) for n in range(10)]


def example() -> Market:
    months = {f"2024-{m:02d}": [Date(2024, m, i) for i in range(1, 21)] for m in range(1, 13)}
    sessions = [d for block in months.values() for d in block] + [Date(2025, 1, 2)]
    past = [sessions[0] - dt.timedelta(days=i) for i in range(61, 0, -1)]
    days = past + sessions
    bars = {}
    for i, day in enumerate(days):
        p = 4 + (i % 2) * 0.08 + i * 0.003
        bars[day] = {c: Bar(p, p, p, p, 1e7, 1e7) for c in CODES[:8]}
        bars[day].update({c: Bar(1, 1, 1, 1, 1e7, 1e7) for c in CODES[8:]})
    signals = {d: (days[60 + i], CODES.copy()) for i, d in enumerate(sessions) if i % 20 == 0}
    return Market("f" * 64, dict(zip(CODES, CODES, strict=True)), sessions, bars, {}, signals, months)


def test_risk_uses_signal_close_but_no_execution_bar():
    market = example()
    day = market.sessions[0]
    plan = schedule(market)[day]
    days = sorted(market.bars)
    prices = [market.bars[d][CODES[0]].adjusted_close for d in days[:61]]
    returns = [(b / a - 1) for a, b in zip(prices, prices[1:], strict=False)]
    mean = sum(returns) / 60
    expected = math.sqrt(252 * sum((r - mean) ** 2 for r in returns) / 59)
    assert plan.momentum == pytest.approx(expected)
    assert plan.equal == pytest.approx(0.8 * expected)
    assert plan.scale("Mr") == pytest.approx(0.10 / expected)
    assert plan.scale("Er") > plan.scale("Mc") == plan.scale("Ec") == plan.scale("Mr")
    assert plan.scale("M") == plan.scale("E") == size(0.0) == size(0.1) == 1
    market.bars[day] = {}
    assert estimate(market, days[:61], day) == plan
    for bad in (days[:60], days[1:62], [days[0], *days[:60]]):
        with pytest.raises(ValueError):
            estimate(market, bad, day)
    del market.bars[days[0]][CODES[-1]]
    with pytest.raises(ValueError, match="missing"):
        estimate(market, days[:61], day)
    for bad_value in (-0.1, math.inf, math.nan):
        with pytest.raises(ValueError):
            size(bad_value)
    with pytest.raises(ValueError):
        annual_volatility([0.1])


def test_legacy_books_match_the_first_phase_and_bad_weights_are_rejected(monkeypatch):
    market = example()
    plans = schedule(market)
    for k, old in (("M", "c13"), ("E", "ew20")):
        book = Portfolio(market, plans, k, 2, track=True)
        prior = Account(market, Scenario(old, 2, False))
        for days in market.complete_months.values():
            assert book.run_month(days, {}) == prior.run_month(days, {})
        assert sum(d["pnl"] for d in book.daily) == pytest.approx(book.balance - INITIAL, abs=0.001)
    days = market.sessions[:20]
    with pytest.raises(ValueError, match="date mismatch"):
        Portfolio(market, {days[0]: Estimate(days[0], 0, 0)}, "Mr", 1).run_month(days, {})
    for bad in (-0.01, 1.1, math.nan):
        monkeypatch.setattr(Account, "_target_fraction", lambda self, fraction=bad: fraction)
        with pytest.raises(ValueError, match="target"):
            Account(market, Scenario("c13", 1, False)).run_month(days, {})


def test_attribution_and_externally_funded_costs():
    assert bridge(dict(zip(BOOKS, [10, 12, 7, 4, 6, 2], strict=True))) == {
        "uncapped": -2,
        "spread": 3,
        "selection": 4,
        "sizing": -1,
        "m_resize": 1,
        "e_resize": 2,
    }
    books = {"Mr": {"end": 312000, "cagr": 0.12}, "Er": {"end": 300000, "cagr": 0.08}}
    rows = [
        {"complete": True, "e_end": 200000},
        {"complete": True, "e_end": 150000},
        {"complete": False, "e_end": 300000},
    ]
    expenses = overhead(books, rows)
    assert expenses["actual_net"] is None
    assert expenses["factor"] == 3.5 and expenses["months"] == 2
    assert expenses["annualized_equivalent"] == pytest.approx(1000)
    assert expenses["cases"][1] == {"cash": 250, "time": 250, "nominal_net": 11000, "opportunity_net": 10250}
    assert books["Mr"]["end"] == 312000
    pairs = [{"m_factor": f, "e_factor": f, "complete": True} for f in [0.9, 1.2, 1.1, 1.0, 0.7, 1.3]]
    result = paired_interval([*pairs, {"m_factor": 9, "e_factor": 1, "complete": False}])
    assert result["low"] == result["high"] == 0
    assert result["months"] == 6 and result["block"] == 4 and result["draws"] == 10000
    assert result == paired_interval(pairs)
    with pytest.raises(ValueError):
        paired_interval(pairs[:3])


def test_independent_year_selection_and_stopping_rules():
    common = {"m_gap": 0, "e_gap": 1, "draw_spread": 5, "m_end_draw": INITIAL, "e_end_draw": INITIAL}
    rows = [
        {"start": d, "spread": v, "blocked": v < 0, **common}
        for d, v in (("2020-01", 10), ("2020-02", 200), ("2021-01", -5), ("2022-01", 8), ("2023-01", 2))
    ]
    w = windows_summary(rows)
    assert w["removed"] == ["2020", "2022"] and w["remaining"] == -3
    assert w["clean_median"] == 9 and w["clean_count"] == 4
    assert w["m_paid"] == w["m_kept"] == 5 and w["e_paid"] == w["e_kept"] == 0
    accounts = {
        "Mr": {"drawdown": 0.16, "vol": 0.12, "net": 1},
        "Er": {"drawdown": 0.1, "vol": 0.08, "net": 1},
        "M": {"drawdown": 0.25},
    }
    result = screen(accounts, w, {"low": 0})
    assert result["stop"] == ["nonpositive_spread", "concentrated_years", "drawdown_stress"]
    assert result["larger_drawdown"] and result["interval_not_positive"]
    accounts["Mr"].update(net=2, drawdown=0.15)
    assert not screen(accounts, {**w, "remaining": 1}, {"low": 0.01})["stop"]
    assert screen(accounts, windows_summary(rows[:2]), {"low": 0.01})["too_few_years"]


def test_end_to_end_conversion_blocked_quotes_tail_draws_and_determinism(tmp_path):
    market = example()
    d = market.sessions[20]
    market.actions[d] = [
        Action(CODES[0], "split_or_conversion", 1.001, "medium"),
        Action(CODES[0], "dividend", 0.02, "=unsafe"),
    ]
    market.bars[d][CODES[1]] = replace(market.bars[d][CODES[1]], locked=True)
    study = build(market)
    data = study.report
    assert data["status"] in {"insufficient", "pause_candidate"}
    assert data["simulation_only"] and data["history_only"] and not data["promotion_allowed"]
    assert data["personal_loss_limit"] is None and data["forward_trials_added"] == 0
    assert len(study.tables["monthly"]) == (12 * 10 + 13 * 6) * 2
    assert len(study.tables["daily"]) == 241 * 12
    for case in data["costs"].values():
        assert case["interval"]["months"] == case["expenses"]["months"] == 12
        assert not case["months"][-1]["complete"] and case["windows"]["clean_count"] == 0
        assert case["windows"]["clean_median"] is None
        assert case["screen"]["too_few_years"] and case["windows"]["remaining"] is None
        assert case["continuous"]["Mr"]["blocked"] == 2
        assert case["continuous"]["Mr"]["receivable"] > 0
        assert case["continuous"]["Mr"]["max_planned_vol"] <= 0.1 + 1e-12
        assert case["continuous"]["Er"]["scaled"] == 13
        r = case["rolling"][0]
        assert r["m_gap"] > 0 and r["e_gap"] > 0
        assert r["draw_spread"] == pytest.approx(r["m_end_matched"] - r["e_end_matched"], abs=0.001)
        total = case["total"]
        assert total["gross"] == pytest.approx(sum(x["spread"] for x in total["securities"]), abs=0.0001)
        assert total["selection"] + total["sizing"] == pytest.approx(total["spread"], abs=0.0001)
        for key, loss in case["drawdowns"].items():
            assert -loss["books"][key]["net"] == pytest.approx(case["continuous"][key]["drop"], abs=0.001)
    outputs = tmp_path / "output"
    filename = write_report(study, outputs)
    assert write_report(build(market), tmp_path / "repeat") == filename
    assert (outputs / "SHA256SUMS").read_bytes() == (tmp_path / "repeat" / "SHA256SUMS").read_bytes()
    assert filename == f"sources-{hashlib.sha256((outputs / filename).read_bytes()).hexdigest()}.json.gz"
    assert json.loads(gzip.decompress((outputs / filename).read_bytes())) == data
    with pytest.raises(FileExistsError):
        write_report(study, outputs)
    assert all((outputs / f"{table}.csv").is_file() for table in TABLES)
    with (outputs / "fills.csv").open(encoding="utf-8-sig") as file:
        assert any(r["confidence"] == "'=unsafe" for r in csv.DictReader(file))


def test_fail_without_frozen_input_or_partial_history(tmp_path, monkeypatch):
    market = example()
    market.complete_months.popitem()
    with pytest.raises(ValueError):
        build(market)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "report",
            "--dataset",
            str(tmp_path / "missing"),
            "--manifest-sha256",
            "a" * 64,
            "--out",
            str(tmp_path / "unused"),
        ],
    )
    assert main() == 2 and not (tmp_path / "unused").exists()


@pytest.mark.assets
def test_preregistered_protocol_has_not_changed():
    path = Path(__file__).resolve().parents[3] / "research" / "RETURN-SOURCES.md"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == PROTOCOL
