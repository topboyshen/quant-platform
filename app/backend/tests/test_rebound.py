"""Synthetic openings and ledgers only."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_horizon import sample as fade_sample
from test_leaders import CODES, tape_fixture

from qp.research.capture import portfolio as capture
from qp.research.capture.__main__ import write_report as write_capture
from qp.research.capture.study import build as build_capture
from qp.research.horizon import portfolio as horizon
from qp.research.horizon.__main__ import write_report as write_horizon
from qp.research.horizon.study import build as build_horizon
from qp.research.industry import BANDS
from qp.research.industry.panel import build_panel
from qp.research.industry.prepare import sha
from qp.research.industry.signals import observe
from qp.research.leaders import inference
from qp.research.leaders.__main__ import write_report as write_leaders
from qp.research.leaders.study import build as leaders
from qp.research.leaders.tape import Quote
from qp.research.persistence import diagnostics as prior_diagnostics
from qp.research.persistence import portfolio as prior_portfolio
from qp.research.persistence.__main__ import write_report as write_parent
from qp.research.persistence.study import build as persistence
from qp.research.precursor import portfolio as precursor
from qp.research.precursor.__main__ import write_report as write_early
from qp.research.precursor.study import build as build_early
from qp.research.rebound import PROTOCOL
from qp.research.rebound import portfolio as rebound
from qp.research.rebound.__main__ import main, write_report
from qp.research.rebound.outcomes import compare, probability, reveal
from qp.research.rebound.signals import confirm, freeze, openings, path, scan, screen
from qp.research.rebound.study import TABLES, build
from qp.research.rebound.validation import verify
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
    assert sha(Path(__file__).resolve().parents[3] / "research" / "REBOUND.md") == PROTOCOL
    assert rebound.RANDOM_PATHS == 999 and diagnostics.DRAWS == 10000


def sample(weak=False, gap=None, burst=False):
    t, e, _ = fade_sample()
    values = [100, 96, 92, 94, 96, 95, 95, 96, 97, 96, 96] + [96] * 10
    if weak:
        values[10] = 84
    if burst:
        values[13] = 120
    for i, v in enumerate(values, 1):
        for c in CODES[:3]:
            t.cache[e.t + i, c] = Quote(10000, 10000, v)
    if gap:
        t.cache[e.t + gap, CODES[2]] = None
    x = freeze(t, e, "admitted", 300)[0]
    return t, e, x, confirm(t, e, x, 300)


def test_waves_and_strict_ties():
    t, e, x, y = sample()
    assert x["votes"] == 2 and x["state"] == "coil" and not x["breadth"]
    assert x["asof"] == t.stamp(e.t + 11) and y["asof"] == t.stamp(e.t + 16) and not y["active"]
    assert sample(True)[2]["state"] == "weak"
    assert sample(gap=5)[2]["state"] == "unknown"
    assert sample(gap=11)[2]["ten"] is None
    assert sample(gap=14)[3]["active"] is None
    assert sample(burst=True)[3]["active"] is True
    assert sample(burst=True)[2] == x
    assert confirm(t, e, x, e.t + 15)["active"] is None
    assert freeze(t, e, "admitted", e.t + 10)[0]["asof"] is None
    tied = [0.0] * 11
    assert screen(tied, x["review"])["state"] == "clear"
    result = screen([0.0, -0.1] * 5 + [0.0], x["review"])
    assert result["floor"] and not result["tight"]
    assert screen(x["prefix"], {"regime": "unknown"})["state"] == "unknown"
    with pytest.raises(ValueError):
        screen(x["prefix"] + [0.1], x["review"])


def test_no_leakage_and_no_implicit_closeouts():
    t, e, x, y = sample()
    before = freeze(t, e, "admitted", e.t + 11)
    for i in range(e.t + 12, e.t + 22):
        for c in CODES[:3]:
            t.cache[i, c] = None
        t.market.bars[t.stocks.dates[i]].clear()
    assert before == freeze(t, e, "admitted", 300)
    seats = openings(t, e, e.t + 21, 21)
    result = reveal(x, seats)
    assert result["big"] is result["bridge"] is result["tail"] is None
    assert result["observed"] == 0
    assert x["eligible"]
    seats[0]["opens"][3] = -1.0
    with pytest.raises(ValueError):
        path(seats, 21)


def test_recovery_is_not_acceleration_or_terminal_success():
    curve = [0.0, 0.125, 0.0, 0.0, -0.125, -0.25, -0.125, -0.25, -0.125, -0.125, -0.125]
    x = scan(curve + [0.0, 0.125, 0.125, 0.375, None, 1.0])
    assert (x["recover"], x["reach"], x["burst"], x["observed"]) == (11, 12, 14, 4)
    assert scan(curve + [0.0, 0.125, None, 0.5])["burst"] is None
    assert scan(curve + [0.0, 0.0, 0.125, 0.125, 0.25])["burst"] is None
    t, e, x, y = sample(burst=True)
    r = reveal(x, openings(t, e, 300, 21))
    assert not r["big"] and r["reach"] == r["burst"] == 13
    assert r["tail"] == pytest.approx(0)


def test_rates_use_both_denominators_and_omit_unresolved_outcomes():
    rows = [
        dict(state=state, eligible=True, entry="2020-01-01", big=big, tail=tail)
        for state, big, tail in [
            ("coil", True, 0.2),
            ("weak", True, 0.1),
            ("weak", False, -0.1),
            ("weak", False, 0.0),
            ("coil", None, None),
        ]
    ]
    r = compare(rows)
    assert (r["eligible"], r["n"], r["precision"], r["recall"]) == (5, 4, 1, 0.5)
    assert r["lift"] == pytest.approx(2 / 3) and r["edge"] == pytest.approx(0.2)
    assert probability(4, 2, 1, 1) == 0.5 and probability(0, 0, 0, 0) is None
    assert compare([])["precision"] is None
    with pytest.raises(ValueError):
        probability(4, 2, 3, 0)


@pytest.mark.parametrize(
    "book,weak,burst,case,exit_at",
    [
        ("B", False, False, "standard", 21),
        ("B", True, False, "standard", 12),
        ("B", True, False, "delay", 13),
        ("B", True, True, "lag_all", 13),
        ("L", False, False, "standard", 12),
        ("I", True, False, "standard", 21),
        ("I", False, False, "double", 12),
        ("F", True, True, "standard", 12),
        ("F", False, True, "standard", 21),
        ("F", False, False, "standard", 17),
        ("A", True, True, "standard", 21),
        ("A", True, False, "lag_all", 18),
        ("A", True, False, "delay", 17),
    ],
)
def test_auction_orders(book, weak, burst, case, exit_at):
    t, e, x, y = sample(weak, burst=burst)
    stats, j = rebound.run(
        t,
        e.t + 1,
        300,
        [e],
        set(),
        {e.key: x},
        book,
        case,
        trace=True,
        later={e.key: y} if book in ("A", "F") else None,
    )
    assert stats["buys"] == stats["sells"] == 3
    assert j.trades[0]["day"] == t.stamp(e.t + 1 + int(case == "lag_all"))
    assert [v["day"] for v in j.trades[3:]] == [t.stamp(e.t + exit_at)] * 3


def test_missing_data_retry_and_masks():
    t, e, x, y = sample(True)
    t.cache[e.t + 12, CODES[0]] = None
    args = t, e.t + 1, 300, [e], set(), {e.key: x}, "B", "standard"
    _, j = rebound.run(*args, trace=True)
    assert j.trades[-1]["day"] == t.stamp(e.t + 14)
    for bad in (dict(null={e.key}), dict(flip="fake"), dict(null=set(), flip=e.key), dict(later={e.key: y})):
        with pytest.raises(ValueError):
            rebound.run(*args, **bad)
    x["asof"] = t.stamp(e.t + 10)
    with pytest.raises(ValueError, match="day eleven"):
        rebound.run(*args)


def test_nine_generations_of_cash_and_rejected_corruption(tmp_path, monkeypatch):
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
        (rebound, "RANDOM_PATHS", 7),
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
    sdir = tmp_path / "capture"
    parent = sdir / write_capture(
        build_capture(tape, {}, root, parent, sha(parent), sha(udir / "trades.csv")), sdir, True
    )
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
        (b["events"][0]["later"], "active", "x"),
        (b["cases"]["standard"]["breakdown"][0], "total", 555),
        (b["cases"]["standard"]["attribution"][0], "wait", -1),
        (b["test"]["profile"][0], "n", -1),
        (b["test"], "lift", 200),
        (b["events"][0], "votes", 500),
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
    argv = ["rebound"]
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
