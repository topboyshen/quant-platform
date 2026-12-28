"""Synthetic openings and ledgers only."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_horizon import sample as fade_sample
from test_leaders import CODES, flat, tape_fixture

from qp.research.capture import PROTOCOL
from qp.research.capture import portfolio as capture
from qp.research.capture.__main__ import main, write_report
from qp.research.capture.concentration import concentration
from qp.research.capture.outcomes import compare, returns, score
from qp.research.capture.signals import decide, freeze
from qp.research.capture.study import TABLES, build
from qp.research.capture.validation import verify
from qp.research.horizon import portfolio as horizon
from qp.research.horizon.__main__ import write_report as write_horizon
from qp.research.horizon.study import build as build_horizon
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
    assert sha(Path(__file__).resolve().parents[3] / "research" / "CAPTURE.md") == PROTOCOL
    assert capture.RANDOM_PATHS == 999 and diagnostics.DRAWS == 10000


def sample(gap=None):
    t, e, x = fade_sample()
    n = len(t.stocks.dates)
    p = flat([10] * n)
    p[e.t + 10] = 11
    if gap:
        p[e.t + gap] = 0
    t.stocks.prices[CODES[1]] = Series(p, flat([20000] * n))
    return t, e, freeze(t, e, x, 300)


def test_retention_is_locked_at_the_review():
    t, e, x = sample()
    assert x["confirmed"] == 10 and x["keep"] == dict(C=[CODES[1]], W=[CODES[2]], E=[CODES[1]])
    assert x == sample(11)[-1]
    y = sample(5)[-1]
    assert not y["ready"] and y["keep"]["C"] == x["codes"]
    assert decide(CODES[:3], [-0.1] * 3, 15)["keep"] == dict(C=[CODES[0]], W=[CODES[2]], E=[])
    with pytest.raises(ValueError):
        decide(CODES[:3], [0.2] * 3, 5)
    assert score(t, e, e.t + 20, x)[0]["big"] is None
    assert score(t, e, e.t + 21, x)[0]["edge"] == 0


@pytest.mark.parametrize(
    "book,case,early,n",
    [
        ("K", "lag_all", 21, 0),
        ("D", "delay", 11, 3),
        ("S", "standard", 6, 3),
        ("Q", "standard", 16, 3),
        ("C", "standard", 11, 2),
        ("C", "delay", 12, 2),
        ("W", "lag_all", 12, 2),
        ("E", "double", 11, 2),
        ("T", "lag_all", 12, 3),
    ],
)
def test_clocks(book, case, early, n):
    t, e, x = sample()
    stats, j = capture.run(t, e.t + 1, 300, [e], set(), {e.key: x}, book, case, trace=True)
    assert stats["buys"] == stats["sells"] == 3
    assert j.trades[0]["day"] == t.stamp(e.t + 1 + int(case == "lag_all"))
    assert [v["day"] for v in j.trades[3:]] == [t.stamp(e.t + early)] * n + [t.stamp(e.t + 21)] * (3 - n)


def test_no_replacement_and_no_synthetic_fills():
    t, e, x = sample()
    t.cache[e.t + 1, CODES[1]] = None
    t.cache[e.t + 11, CODES[0]] = None
    stats, j = capture.run(t, e.t + 1, 300, [e], set(), {e.key: x}, "C", "standard", trace=True)
    assert stats["buys"] == stats["sells"] == 2
    # Missing opening on day 11 also removes the day 12 reference.
    assert [v["day"] for v in j.trades[2:]] == [t.stamp(e.t + 11), t.stamp(e.t + 13)]
    stats, j = capture.run(
        t, e.t + 1, 300, [e], set(), {e.key: x}, "K", "standard", trace=True, skip=frozenset([e.key])
    )
    assert not j.trades and stats["profit"] == 0


def test_day_contribution_missing_intermediate_and_endpoints():
    t, e, x = sample()
    seats = [dict(code=k, opens=[100, 120, 100, 110] + [110] * 17) for k in x["codes"]]
    y = returns(x, seats)
    assert y["big"] and y["complete"] and y["best"] == 1 and y["residual"] == pytest.approx(-0.2)
    assert sum(y["moves"]) == pytest.approx(y["whole"])
    seats[0]["opens"][7] = None
    y = returns(x, seats)
    assert y["big"] and not y["complete"] and y["top3"] is None
    assert y["moves"][6:8] == [None, None]
    seats[0]["opens"][-1] = None
    assert returns(x, seats)["big"] is None
    assert not compare([], [f"2020-0{i}" for i in range(1, 8)])["defined"]


def test_net_is_not_the_share_denominator():
    z = concentration({"d": 100, "c": 100, "a": 100, "b": 100, "loss": -500})
    assert z["share"] == 0.75 and z["effective"] == 4 and z["without"] == -4
    assert z["leaders"][0]["key"] == "a"
    assert concentration({"loss": -200})["share"] is None


def test_reject_invalid_seat_or_review():
    t, e, x = sample()
    for changes in ({e.key: CODES[3]}, {}, {"other": CODES[1]}):
        with pytest.raises(ValueError, match="random seat"):
            capture.run(t, e.t + 1, 300, [e], set(), {e.key: x}, "C", "standard", null=changes)
    x["reviews"][0]["asof"] = "late"
    with pytest.raises(ValueError, match="clock"):
        capture.run(t, e.t + 1, 300, [e], set(), {e.key: x}, "C", "standard")


def test_eight_generations_of_cash_and_rejected_corruption(tmp_path, monkeypatch):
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
        (capture, "RANDOM_PATHS", 7),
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
    udir = tmp_path / "horizon"
    parent = udir / write_horizon(
        build_horizon(tape, {}, root, parent, sha(parent), sha(sdir / "trades.csv")), udir, True
    )
    sdir = udir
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
        (b["cases"]["standard"]["focus"]["C"]["days"], "net", 555),
        (b["cases"]["standard"]["attribution"][0], "retained", -1),
        (b["test"]["profile"][0], "n", -1),
        (b["test"], "mean", 200),
        (b["impact"]["K"][0], "profit", 500),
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
    argv = ["capture"]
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
