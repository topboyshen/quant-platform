"""Only generated quotes and anonymous data, no real account fixtures."""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import sys
from pathlib import Path

import pytest
from test_return_sources import CODES, example

from qp.research.full_cost import __main__ as cli
from qp.research.full_cost.account import DOUBLE, STANDARD, Book, Decision, History, Rates
from qp.research.full_cost.economics import amounts, paired, scenario, scenarios, screen
from qp.research.full_cost.study import PROTOCOL, TABLES, build
from qp.research.personal.ledger import INITIAL, MONTHLY, post_month
from qp.research.personal.market import Action
from qp.research.personal.receipts import FIELDS
from qp.research.return_sources.risk import Portfolio


def test_controls_reproduce_previous_books_each_day_with_new_account_start():
    m = example()
    history = History(m)
    for key in ("Mr", "Er"):
        for fee, rate in enumerate((STANDARD, DOUBLE), 1):
            old = Portfolio(m, history.plans, key, fee, track=True)
            new = Book(m, key, rate, history=history, track=True)
            for group in m.complete_months.values():
                before, after = old.run_month(group, {}), new.run_month(group, {})
                for field in ("ending", "net", "cash", "positions", "commission", "slippage", "drawdown", "available"):
                    assert before[field] == after[field]
            assert [d["nav"] for d in old.daily] == [d["nav"] for d in new.daily]


def test_interim_uses_drifted_weights_and_sells_only_then_rebuilds(monkeypatch):
    m = example()
    days = list(m.complete_months.values())
    m.signals[days[1][0]] = (days[0][-1], CODES[1:])
    history = History(m)
    b = Book(m, "L", STANDARD, history=history, track=True)
    first = b.run_month(days[0], {})
    prior = first["positions"]
    weights = {c: n * p / first["ending"] for c, (n, p) in prior.items() if c != CODES[0]}

    def risk(day, inputs):
        if day == days[1][0]:
            assert inputs == pytest.approx(weights)
            return 0.20
        return 0.04

    monkeypatch.setattr(history, "retained_vol", risk)
    second = b.run_month(days[1], {})
    trades = [e for e in second["events"] if e["kind"] != "rebalance"]
    assert all(e["kind"] == "sell" and e["qty"] % 100 == 0 for e in trades)
    assert {e["purpose"] for e in trades} == {"risk_trim", "forced_exit"}
    assert CODES[0] not in b.held
    assert b.held == {c: int(prior[c][0] / 200) * 100 for c in weights}
    cash = b.cash
    b.run_month(days[2], {})
    assert cash == b.cash
    b.run_month(days[3], {})
    assert CODES[0] in b.held
    assert [r["mode"] for r in b.checks] == ["rebuild", "reduce_only", "reduce_only", "rebuild"]


def test_untradable_exit_and_stale_marks_are_explicit_and_rechecked():
    m = example()
    ds = list(m.complete_months.values())
    # The missing quote also excludes this instrument from subsequent risk windows.
    for i in (1, 2, 3, 4):
        m.signals[ds[i][0]] = (ds[i - 1][-1], CODES[1:])
    del m.bars[ds[1][0]][CODES[0]]
    history = History(m)
    b = Book(m, "L", STANDARD, history=history)
    b.run_month(ds[0], {})
    month = b.run_month(ds[1], {})
    assert any(i.get("purpose") == "forced_exit" and i["reason"] == "missing" for i in month["issues"])
    assert any(i["kind"] == "stale_close" for i in month["issues"])
    assert CODES[0] in b.held
    b.run_month(ds[2], {})
    assert CODES[0] not in b.held


def test_retained_risk_uses_previous_day_not_today_or_future_quotes():
    m = example()
    h = History(m)
    day = m.sessions[20]
    w = {CODES[0]: 0.4, CODES[-1]: 0.2}
    vol = h.retained_vol(day, w)
    assert vol > 0
    del m.bars[day]
    assert h.retained_vol(day, w) == vol
    m.bars[m.sessions[19]].pop(CODES[0])
    with pytest.raises(ValueError, match="missing"):
        h.retained_vol(day, w)


def test_settlement_minimum_cash_and_conversion_on_check_day():
    m = example()
    days = list(m.complete_months.values())
    x = CODES[0]
    m.actions[days[1][0]] = [
        Action(x, "split_or_conversion", 1.002, "inferred"),
        Action(CODES[1], "dividend", 0.1, "old"),
    ]
    h = History(m)
    b = Book(m, "Mr", Rates(0, 5, 0, 0.001, 0.002), history=h, track=True)
    first = b.run_month(days[0], {})
    buy = first["events"][1]
    assert buy["minimum_hit"] and buy["fee"] == pytest.approx(5 + buy["extra"], abs=0.0001)
    old = b.held.copy()
    s = b.run_month(days[1], {})
    assert s["receivable"] == old[CODES[1]] / 10
    assert any(i.get("reason") == "conversion" for i in s["issues"])
    assert s["positions"][x][0] == math.floor(old[x] * 1.002)
    assert b.stats([first, s])["price_net"] == pytest.approx(b.balance - INITIAL - b.receivable)
    # Prohibit financing even one extra lot with receivables.
    b.cash = 1.0
    b.receivable = 1e6
    b._execute({CODES[-1]: 1000})
    assert b.cash == 1 and b.month.issues[-1]["kind"] == "cash_limited"
    with pytest.raises(ValueError, match="quantity"):
        b._fill(CODES[-1], 3, "rebalance")


def test_blocked_only_limits_own_increases_and_preserves_reductions():
    m = example()
    ds = list(m.complete_months.values())
    decisions = {
        d: Decision(frozenset() if i == 0 else frozenset(CODES), None, "historical_unbound")
        for i, d in enumerate(m.signals)
    }
    b = Book(m, "G", STANDARD, decisions=decisions, track=True)
    b.run_month(ds[0], {})
    held = b.held.copy()
    m.signals[ds[1][0]] = (ds[0][-1], list(reversed(CODES)))
    b.run_month(ds[1], {})
    assert set(b.held) == set(CODES[2:8])
    assert all(q <= held[c] for c, q in b.held.items())
    assert set(CODES[8:]) <= set(b.checks[-1]["restricted"])
    with pytest.raises(ValueError, match="AI"):
        Book(m, "A", STANDARD, decisions=decisions).run_month(ds[0], {})


def test_same_day_withdrawal_precedes_rebuild_never_uses_unsettled_sale():
    m = example()
    first = m.sessions[:20]
    # Create an execution on the last day with the previous session as signal.
    m.signals[first[-1]] = (first[-2], CODES)
    h = History(m)
    books = [Book(m, k, STANDARD, history=h, withdraw=True) for k in ("L", "Mr")]
    for b in books:
        b.session = 41
    rows = post_month(books, first, {}, complete=True)
    for row in rows:
        events = [e["kind"] for e in row["events"]]
        assert events[:2] == ["withdrawal", "rebalance"]
        assert row["paid"] == MONTHLY and row["cash"] >= 0
        assert row["net"] == pytest.approx(row["ending"] + MONTHLY - INITIAL)


@pytest.mark.parametrize("rate", [-0.1, math.nan, math.inf, True, 0.6])
def test_bad_charges(rate):
    with pytest.raises(ValueError):
        Rates(slip=rate)


def test_aligned_months_and_no_double_counting_upfront_or_partial_month():
    m = {
        "month": "2025-01",
        "through": "2025-01-31",
        "complete": True,
        "opening": INITIAL,
        "ending": INITIAL * 1.1,
        "net": INITIAL * 0.1,
        "dividend": 0,
        "commission": 0,
        "slippage": 0,
        "deposit": 0,
        "paid": 0,
    }
    with pytest.raises(ValueError, match="flow"):
        paired([m], [{**m, "paid": 1}])
    r = paired([m] * 4, [m] * 4)
    summary = scenarios(r, [])
    assert summary["draws"] == 10_000
    x = summary["cases"][-1]
    expected = -(600 * 1.1**4 + 100 * sum(1.1**i for i in range(4)))
    assert x["low"] == pytest.approx(expected) == x["high"]
    partial = amounts([*r, {**r[0], "complete": False}])
    assert partial["months"] == 4
    assert not scenario({**partial, "active": -30, "spread": 100}, 0, 0)["both"]
    stats = {"Mr": {"drawdown": 0.15, "unfilled": 0}, "L": {"unfilled": 0}}
    summary["cases"][0]["edge"] = 1
    assert not screen(stats, summary)["stops"]
    stats["Mr"]["drawdown"] = 0.150001
    assert screen(stats, summary)["stops"] == ["drawdown_over_15pct"]
    assert not screen(stats, summary)["promotion_allowed"]


def test_full_artifacts_unknowns_and_broker_mismatch(tmp_path, monkeypatch, capsys):
    market = example()
    receipts = tmp_path / "private.csv"
    receipts.write_text(",".join(FIELDS) + "\nnever-share,2024-01-01,buy,510300,100,2,5,205,2024-01-02\n")
    result = build(market, custom=Rates(0, 1, 0), receipt=("custom", "Mr", "2024-01", receipts))
    assert result.report["receipts"]["status"] == "mismatch"
    assert result.report["actual_net"] is None
    assert result.report["costs"]["standard"]["external"]["summary"]["economic_profit"] is None
    assert not result.report["promotion_allowed"] and not result.report["forward_trials_added"]
    assert result.report["costs"]["standard"]["stats"]["L"] == result.report["costs"]["adverse"]["stats"]["L"]
    assert result.report["costs"]["adverse"]["stats"]["Mr"] != result.report["costs"]["standard"]["stats"]["Mr"]
    assert set(result.tables) == set(TABLES)
    out = tmp_path / "out"
    file = cli.write_report(result, out)
    with pytest.raises(FileExistsError):
        cli.write_report(result, out)
    data = (out / file).read_bytes()
    assert hashlib.sha256(data).hexdigest() in file
    assert b"never-share" not in gzip.decompress(data)
    assert json.loads(gzip.decompress(data)) == result.report
    for line in (out / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split()
        assert hashlib.sha256((out / name).read_bytes()).hexdigest() == digest
    assert cli._cell("=malicious").startswith("'")
    monkeypatch.setattr(cli, "load_market", lambda *_: market)
    monkeypatch.setattr(
        sys,
        "argv",
        ["costs", "--dataset", ".", "--manifest-sha256", "a", "--fixed-name", "--out", str(tmp_path / "run")],
    )
    assert cli.main() == 0 and (tmp_path / "run" / "costs.json.gz").exists()
    assert cli.main() == 2 and "private" not in capsys.readouterr().err


@pytest.mark.assets
def test_pinned_full_cost_protocol():
    file = Path(__file__).resolve().parents[3] / "research/FULL-COST.md"
    assert hashlib.sha256(file.read_bytes()).hexdigest() == PROTOCOL
