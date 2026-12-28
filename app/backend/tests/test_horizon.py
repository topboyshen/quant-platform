"""Synthetic openings and ledgers only."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_leaders import CODES, Bar, flat, invented, tape_fixture

from qp.research.horizon import PROTOCOL
from qp.research.horizon import portfolio as horizon
from qp.research.horizon.__main__ import main, write_report
from qp.research.horizon.outcomes import compare, score
from qp.research.horizon.signals import freeze
from qp.research.horizon.study import TABLES, build
from qp.research.horizon.validation import verify
from qp.research.industry import BANDS
from qp.research.industry.members import Series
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
from qp.research.precursor import portfolio as precursor
from qp.research.precursor.__main__ import write_report as write_early
from qp.research.precursor.study import build as build_early
from qp.research.relay import portfolio as relay
from qp.research.relay.__main__ import write_report as write_relay
from qp.research.relay.study import build as build_relay
from qp.research.restart import portfolio as restart
from qp.research.restart.__main__ import write_report as write_restart
from qp.research.restart.study import build as build_restart
from qp.research.rotation import diagnostics, portfolio
from qp.research.rotation.__main__ import write_report as write_rotation
from qp.research.rotation.study import build as rotation


@pytest.mark.assets
def test_pinned_protocol():
    assert sha(Path(__file__).resolve().parents[3] / "research" / "HORIZON.md") == PROTOCOL
    assert horizon.RANDOM_PATHS == 999 and diagnostics.DRAWS == 10000


def sample(last=301):
    t = tape_fixture()
    e = invented()
    n = len(t.stocks.dates)
    for c in CODES[3:]:
        t.stocks.prices[c] = Series(flat([100 - i / 10 for i in range(n)]), flat([20000] * n))
    for at in range(e.t, e.t + 16):
        price = 100 - at / 10
        t.market.bars[t.stocks.dates[at]][e.etf] = Bar(price, price, price, price, 1e6, 1e7)
    return t, e, freeze(t, e, "admitted", last)[0]


def test_two_consecutive_fades_and_censored_tail():
    t, e, x = sample()
    assert x["first"] == 5 and x["confirmed"] == 10
    assert [v["trigger"] for v in x["reviews"]] == [False, True, True]
    assert score(t, e, e.t + 20, x)[0]["tail"] is None
    assert score(t, e, e.t + 21, x)[0]["tail"] == 0
    old = freeze(t, e, "admitted", e.t + 10)
    for i in range(e.t + 11, e.t + 17):
        del t.market.bars[t.stocks.dates[i]][e.etf]
    assert freeze(t, e, "admitted", e.t + 10) == old
    del t.market.bars[t.stocks.dates[e.t + 7]][e.etf]
    y, _ = freeze(t, e, "admitted", e.t + 15)
    assert y["confirmed"] is None and y["reviews"][1]["regime"] == "unknown"
    assert not compare([], ["2020-0" + str(i) for i in range(1, 8)])["defined"]


@pytest.mark.parametrize(
    "book,case,day",
    [
        ("K", "lag_all", 21),
        ("S", "standard", 6),
        ("R", "standard", 11),
        ("D", "delay", 11),
        ("R", "delay", 12),
        ("X", "lag_all", 12),
        ("F", "double", 6),
        ("Q", "standard", 16),
    ],
)
def test_clocks(book, case, day):
    t, e, x = sample()
    stats, j = horizon.run(t, e.t + 1, 300, [e], set(), {e.key: x}, book, case, trace=True)
    assert stats["buys"] == stats["sells"] == 3
    assert j.trades[0]["day"] == t.stamp(e.t + 1 + int(case == "lag_all"))
    assert j.trades[-1]["day"] == t.stamp(e.t + day)


@pytest.mark.parametrize("failed,expected", [("ok", "next"), ("blocked", "later"), ("empty", None)])
def test_cannot_spend_an_unsettled_or_invented_release(failed, expected):
    t, e, x = sample()
    events = [e, invented(e.t + 10, key="sale"), invented(e.t + 11, key="next"), invented(e.t + 13, key="later")]
    tickets = {s.key: freeze(t, s, "admitted", 300)[0] for s in events}
    if failed == "empty":
        for c in CODES[:3]:
            t.cache[e.t + 1, c] = None
    if failed == "blocked":
        t.cache[e.t + 11, CODES[0]] = None
    for book in ("R", "D"):
        _, j = horizon.run(t, e.t + 1, 300, events, set(), tickets, book, "standard", trace=True)
        if book == "D" or not expected:
            assert j.admitted == {e.key} and not j.released
        else:
            assert j.admitted == {e.key, expected}
            assert j.released[e.key] == t.stamp(e.t + (12 if expected == "next" else 14))
            assert all(x["available"] >= 0 for x in j.daily)


def test_future_weakness_cannot_change_earlier_orders():
    t, e, x = sample()
    before, original = horizon.run(t, e.t + 1, 300, [e], set(), {e.key: x}, "R", "standard", trace=True)
    del t.market.bars[t.stocks.dates[e.t + 9]][e.etf]
    y, _ = freeze(t, e, "admitted", 300)
    _, modified = horizon.run(t, e.t + 1, 300, [e], set(), {e.key: y}, "R", "standard", trace=True)
    assert before["buys"] == 3 and y["confirmed"] is None
    assert original.daily[:10] == modified.daily[:10]
    assert original.daily[10] != modified.daily[10]


def test_reject_changed_clocks_and_unmatched_permutations():
    t, e, x = sample()
    for changes in ({e.key: 20}, {}, {"other": 10}):
        with pytest.raises(ValueError, match="permutation"):
            horizon.run(t, e.t + 1, 300, [e], set(), {e.key: x}, "R", "standard", null=changes)
    x["reviews"][0]["asof"] = "late"
    with pytest.raises(ValueError, match="review"):
        horizon.run(t, e.t + 1, 300, [e], set(), {e.key: x}, "R", "standard")


def test_seven_generations_of_cash_and_rejected_corruption(tmp_path, monkeypatch):
    for module, key, n in (
        (inference, "RANDOM_BOOKS", 7),
        (inference, "DRAWS", 110),
        (prior_portfolio, "RANDOM_PATHS", 7),
        (prior_diagnostics, "DRAWS", 110),
        (portfolio, "RANDOM_PATHS", 7),
        (restart, "RANDOM_PATHS", 7),
        (precursor, "RANDOM_PATHS", 7),
        (relay, "RANDOM_PATHS", 7),
        (horizon, "RANDOM_PATHS", 7),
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
    sdir = tmp_path / "s"
    parent = sdir / write_restart(
        build_restart(tape, {}, root, parent, sha(parent), sha(rdir / "trades.csv")), sdir, True
    )
    udir = tmp_path / "u"
    parent = udir / write_early(build_early(tape, {}, root, parent, sha(parent), sha(sdir / "trades.csv")), udir, True)
    sdir = tmp_path / "relay"
    parent = sdir / write_relay(build_relay(tape, {}, root, parent, sha(parent), sha(udir / "trades.csv")), sdir, True)
    with pytest.raises(ValueError, match="changed parent"):
        build(tape, {}, root, parent, "0" * 64, sha(sdir / "trades.csv"))
    with pytest.raises(ValueError, match="trade archive"):
        build(tape, {}, root, parent, sha(parent), pin)
    s = build(tape, {}, root, parent, sha(parent), sha(sdir / "trades.csv"))
    out = tmp_path / "out"
    filename = write_report(s, out)
    assert sha(out / filename) in filename
    assert len(s.tables["random"]) == 14 and len(s.tables["windows"]) == 10
    assert len(list(out.iterdir())) == len(TABLES) + 2
    b = s.report["bands"]["recent"]
    assert not b["verdict"]["promotion_allowed"]
    for target, key, new in (
        (b["events"][0], "seal", "x"),
        (b["events"][0], "confirmed", 999),
        (b["cases"]["standard"]["capacity"], "total", 555),
        (b["cases"]["standard"]["attribution"][0], "reuse", -1),
        (b["test"]["curve"][0], "n", -1),
        (b["test"], "mean", 200),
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
    argv = ["horizon"]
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
