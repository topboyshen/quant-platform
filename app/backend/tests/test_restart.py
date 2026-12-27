"""Synthetic openings and ledgers only."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_leaders import CODES, tape_fixture
from test_rotation import episode

from qp.research.industry import BANDS
from qp.research.industry.panel import build_panel
from qp.research.industry.prepare import sha
from qp.research.industry.signals import observe
from qp.research.leaders import inference
from qp.research.leaders.__main__ import write_report as write_leaders
from qp.research.leaders.study import build as leaders
from qp.research.persistence import diagnostics as prior_diagnostics
from qp.research.persistence import portfolio as prior_portfolio
from qp.research.persistence.__main__ import write_report as write_parent
from qp.research.persistence.study import build as persistence
from qp.research.restart import PROTOCOL
from qp.research.restart import portfolio as restart
from qp.research.restart.__main__ import main, write_report
from qp.research.restart.outcomes import compare, score
from qp.research.restart.portfolio import run as play
from qp.research.restart.signals import freeze, orders
from qp.research.restart.study import TABLES, build
from qp.research.restart.validation import verify
from qp.research.rotation import diagnostics, portfolio
from qp.research.rotation.__main__ import write_report as write_rotation
from qp.research.rotation.study import build as rotation


@pytest.mark.assets
def test_pinned_protocol():
    assert sha(Path(__file__).resolve().parents[3] / "research" / "RESTART.md") == PROTOCOL
    assert restart.RANDOM_PATHS == 999


def test_unknown_and_ties():
    assert orders("unknown", True, True, True, 0.1, 2) == ["A"]
    assert orders("split", True, None, True, 0.1, 2) == ["W", "I", "A"]
    assert orders("fade", True, True, True, 0, 1) == ["S", "W", "I", "A"]
    assert orders("split", True, True, True, 0.1, 1.01) == list("SWIAHV")
    assert orders("continue", True, True, True, 0.1, 1.01) == ["A"]
    assert orders("fade", None, True, True, 0.1, 1.01) == ["A"]


def example(last=280):
    t, e, band, _, (_, _, tickets) = episode(last)
    old = tickets[e.key]
    row, peers = freeze(t, e, old, band.end, "admitted")
    assert {x["code"] for x in peers} == set(CODES[3:])
    return t, e, old, row


def test_decision_stops_at_tenth_close_and_missing_outcomes_are_not_flat():
    t, e, old, x = example()
    assert x["regime"] == "fade" and x["confirmed"] and x["up"] == 5 and x["valid"] == 9
    assert x["seats"][0]["orders"] == list("SWIAH")
    assert x["seats"][1]["orders"] == ["A"]
    y, _ = score(t, e, 280, x)
    assert y["relative"] == 0
    t.cache[e.t + 11, CODES[0]] = None
    t.market.bars[t.stocks.dates[e.t + 11]] = {}
    assert freeze(t, e, old, 280, "admitted")[0] == x
    assert score(t, e, 280, x)[0]["relative"] is None
    t.market.bars[t.stocks.dates[e.t + 10]] = {}
    z = freeze(t, e, old, 280, "admitted")[0]
    assert z["confirmed"] is None and z["volume_ratio"] is None and z["seats"][0]["orders"] == list("WIA")


@pytest.mark.parametrize(
    ("book", "case", "at"),
    [
        ("S", "standard", 11),
        ("W", "delay", 11),
        ("I", "standard", 6),
        ("A", "lag_all", 2),
        ("S", "delay", 12),
        ("I", "lag_all", 7),
    ],
)
def test_fixed_expiry_and_no_reuse(book, case, at):
    t, e, _, x = example()
    stats, j = play(t, e.t + 1, 280, [e], set(), {e.key: x}, book, case, trace=True)
    assert stats["buys"] == (3 if book == "A" else 1)
    assert j.holdings[0]["entry"] == t.stamp(e.t + at)
    assert j.holdings[0]["days"] == 21 - at
    assert j.holdings[0]["through"] == t.stamp(e.t + 21)
    assert j.holdings[0]["cost"] <= 300000 / 18


def test_failed_auction_does_not_chase_and_sales_retry():
    t, e, _, x = example()

    def run(**kwargs):
        return play(t, e.t + 1, 280, [e], set(), {e.key: x}, "S", "standard", trace=True, **kwargs)[1]

    t.cache[e.t + 21, CODES[0]] = None
    # The next auction also lacks the prior close needed to set a limit.
    assert run().holdings[0]["days"] == 12
    t.cache[e.t + 11, CODES[0]] = None
    assert not run().trades
    for mask in (set(), {(e.key, CODES[1])}):
        with pytest.raises(ValueError, match="random"):
            run(null=mask)


def test_censor_at_fifth_and_tenth_close():
    assert example(260)[-1]["seats"][0]["orders"] == ["A"]
    t, e, _, x = example(265)
    assert x["check"] is None and x["start"] is None and x["seats"][0]["orders"] == list("WIA")
    assert play(t, e.t + 1, 265, [e], set(), {e.key: x}, "I", "standard")[0]["buys"] == 1


def test_unknown_is_not_a_control():
    a = dict(entry="2020-01-01", candidate=True, confirmed=True, relative=0.03)
    b = dict(a, confirmed=False, relative=0.01)
    c = dict(a, confirmed=None, relative=100)
    r = compare([a, b, c, dict(c, candidate=False)])
    assert r["gap"] == pytest.approx(0.02) and r["sparse"] and r["unknown"] == 1 and r["paired_days"] == [a["entry"]]
    assert compare([a, c])["gap"] is None


def test_four_generations_of_cash_and_rejected_corruption(tmp_path, monkeypatch):
    for module, key, n in (
        (inference, "RANDOM_BOOKS", 7),
        (inference, "DRAWS", 110),
        (prior_portfolio, "RANDOM_PATHS", 7),
        (prior_diagnostics, "DRAWS", 110),
        (portfolio, "RANDOM_PATHS", 7),
        (restart, "RANDOM_PATHS", 7),
        (diagnostics, "DRAWS", 110),
    ):
        monkeypatch.setattr(module, key, n)
    tape = tape_fixture(True)
    sessions = tape.market.sessions
    for name in BANDS:
        monkeypatch.setitem(BANDS, name, (str(sessions[0]), str(sessions[-1])))
    root = observe(tape.market, build_panel(tape.stocks))[-1].record["seal"]
    ldir, pdir = tmp_path / "l", tmp_path / "p"
    prior = ldir / write_leaders(leaders(tape, {}, root), ldir, True)
    f = pdir / write_parent(persistence(tape, {}, root, prior, sha(prior)), pdir, True)
    pin = sha(pdir / "trades.csv")
    rdir = tmp_path / "r"
    parent = rdir / write_rotation(rotation(tape, {}, root, f, sha(f), sha(prior), pin), rdir, True)
    with pytest.raises(ValueError, match="trade archive"):
        build(tape, {}, root, parent, sha(parent), pin)
    s = build(tape, {}, root, parent, sha(parent), sha(rdir / "trades.csv"))
    out = tmp_path / "out"
    filename = write_report(s, out)
    assert sha(out / filename) in filename
    assert len(s.tables["random"]) == 14 and len(s.tables["windows"]) == 10
    assert len(list(out.iterdir())) == len(TABLES) + 2
    b = s.report["bands"]["recent"]
    assert not b["verdict"]["promotion_allowed"]
    for target, key, new in (
        (b["events"][0], "seal", "x"),
        (s.report, "forward_samples", 1),
        (s.tables["random"][0], "trial", 0),
        (s.tables["matched"][0], "matched", 2),
        (s.tables["daily"][0], "cash", 1),
        (b["verdict"], "promotion_allowed", True),
    ):
        old = target[key]
        target[key] = new
        with pytest.raises(ValueError):
            verify(s)
        target[key] = old
    verify(s)


def test_do_not_overwrite_inputs(tmp_path, monkeypatch):
    argv = ["restart"]
    for k in (
        "dataset",
        "stocks",
        "trading",
        "parent",
        "out",
        "manifest-sha256",
        "stocks-sha256",
        "trading-sha256",
        "signal-root",
        "parent-sha256",
        "trades-sha256",
    ):
        argv += ["--" + k, str(tmp_path)]
    monkeypatch.setattr("sys.argv", argv)
    assert main() == 2 and not list(tmp_path.iterdir())
