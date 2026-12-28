"""Synthetic timing, portfolio, expense and corruption challenges for competing sectors."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_leaders import CODES, invented
from test_patience import rebound_fixture
from test_rebound import sample

from qp.research.competition import BOOKS, PROTOCOL
from qp.research.competition import portfolio as engine
from qp.research.competition.__main__ import main, write_report
from qp.research.competition.diagnostics import verdict
from qp.research.competition.signals import Candidate, decide, strength
from qp.research.competition.study import TABLES, build
from qp.research.competition.validation import verify, verify_fees
from qp.research.industry.prepare import sha
from qp.research.patience.__main__ import write_report as write_patience
from qp.research.patience.study import build as build_patience
from qp.research.rebound.signals import freeze
from qp.research.rotation import diagnostics
from qp.research.trend.signals import digest


@pytest.mark.assets
def test_pinned_protocol():
    assert sha(Path(__file__).resolve().parents[3] / "research" / "COMPETITION.md") == PROTOCOL
    assert engine.RANDOM_PATHS == 999 and diagnostics.DRAWS == 10000


def offer(t, e, active=True):
    return dict(
        event=e.key,
        origin=e.seal,
        signal=t.stamp(e.t),
        entry=t.stamp(e.t + 1),
        group=e.group,
        qualifies=e.common >= 5,
        active=active,
        strength=1.01 if active else 1.0,
    )


def test_cross_section():
    assert strength(0.1, 0.3) == 0.3333333333
    assert strength(None, None) is None
    for pair in [(0, 0.2), (0.1, None), (0.1, 0), (0.1, float("nan")), (1.1, 0.5)]:
        with pytest.raises(ValueError):
            strength(*pair)
    items = [
        Candidate("a", "A", True, True, 1.01),
        Candidate("b", "B", True, True, 1.24),
        Candidate("c", "C", True, True, 1.24),
        Candidate("d", "D", True, False, 1),
        Candidate("e", "E", False, True, 1.3),
    ]
    held = {"D": "old", "Z": "other"}
    c = decide(items, held, "C")
    assert c["b"]["admitted"] and c["a"]["reason"] == c["c"]["reason"] == "capacity"
    assert c["c"]["earlier"] == ["b"] and c["e"]["reason"] == "thin_market"
    assert c["d"]["reason"] == "inactive" and c["d"]["same"]
    assert all(x["free"] == 1 and x["contenders"] == 3 and x["contest"] for x in c.values())
    assert decide(items, held, "R")["a"]["admitted"]
    assert decide(items, held, "F")["a"]["admitted"]
    assert decide(items, held, "N")["d"]["reason"] == "overlap"
    assert decide(items, {}, "N")["d"]["admitted"]
    assert decide(items, held, "P", {"c"})["c"]["admitted"]
    assert decide(items, held, "P", set())["c"]["reason"] == "shadow"
    assert not any(r["contest"] for r in decide(items, dict(held, T="third"), "D").values())
    for book, shadow in [("P", None), ("D", set()), ("bad", None)]:
        with pytest.raises(ValueError):
            decide(items, held, book, shadow)
    with pytest.raises(ValueError):
        decide(items + items[:1], held, "C")


def test_permutations_preserve_both_components_and_year():
    years = {"2000": ["a", "b"], "2001": ["c"]}
    offers = {k: dict(active=v, strength=s) for k, v, s in [("a", True, 2), ("b", False, 0.9), ("c", True, 3)]}
    good = {"a": (False, 0.9), "b": (True, 2), "c": (True, 3)}
    engine.check_labels(years, offers, good)
    for other in [{}, dict(good, a=(True, 0.9), b=(False, 2)), dict(good, b=good["c"], c=good["b"])]:
        with pytest.raises(ValueError):
            engine.check_labels(years, offers, other)


@pytest.mark.parametrize(
    "book,case,buy,sell",
    [
        ("C", "standard", 1, 17),
        ("C", "adverse", 1, 17),
        ("R", "adverse", 1, 17),
        ("C", "double", 1, 17),
        ("K", "lag_all", 2, 21),
        ("C", "delay", 2, 17),
        ("R", "delay", 1, 17),
        ("F", "lag_all", 2, 18),
        ("V", "lag_all", 2, 18),
    ],
)
def test_order_times_and_costs(book, case, buy, sell):
    t, e, x, _ = sample()
    state, log = engine.run(t, e.t + 1, 300, [e], set(), {e.key: x}, {e.key: offer(t, e)}, book, case, trace=True)
    assert state["buys"] == state["sells"] == 3
    assert [v["day"] for v in log.trades] == [t.stamp(e.t + buy)] * 3 + [t.stamp(e.t + sell)] * 3
    verify_fees(log.trades, state, book, case)
    log.trades[0]["slippage"] += 0.01
    with pytest.raises(ValueError, match="cost"):
        verify_fees(log.trades, state, book, case)


@pytest.mark.parametrize("mode,expected", [("ok", "next"), ("blocked", "last"), ("empty", None)])
def test_reservations_respect_actual_fills(mode, expected):
    t, e, _, _ = sample()
    stream = [e, invented(e.t + 16, key="same"), invented(e.t + 17, key="next"), invented(e.t + 19, key="last")]
    tickets = {v.key: freeze(t, v, "admitted", 300)[0] for v in stream}
    offers = {v.key: offer(t, v) for v in stream}
    if mode == "blocked":
        t.cache[e.t + 17, CODES[0]] = None
    if mode == "empty":
        for code in CODES[:3]:
            t.cache[e.t + 1, code] = None
    _, log = engine.run(t, e.t + 1, 300, stream, set(), tickets, offers, "C", "standard", trace=True)
    assert log.admitted == ({e.key, expected} if expected else {e.key})
    assert log.saved.get(e.key, 0) == {"ok": 3, "blocked": 1, "empty": 0}[mode]
    assert log.decisions["same"]["reason"] == "overlap"
    offers[e.key]["active"] = False
    _, restricted = engine.run(
        t, e.t + 1, 300, stream, set(), tickets, offers, "P", "standard", trace=True, shadow=log.calendar
    )
    assert restricted.admitted == ({expected} if expected else set())
    assert restricted.decisions["same"]["reason"] == "shadow"
    _, unrestricted = engine.run(t, e.t + 1, 300, stream, set(), tickets, offers, "F", "standard", trace=True)
    assert "same" in unrestricted.admitted


def test_delay_cannot_extend_window_or_revise_reservations():
    t, e, x, _ = sample()
    args = (t, e.t + 1, e.t + 1, [e], set(), {e.key: x}, {e.key: offer(t, e)})
    _, log = engine.run(*args, "C", "delay", trace=True)
    assert log.admitted == {e.key} and not log.trades and len(log.issues) == 3
    assert all("late_beyond_window" in v.values() for v in log.issues)
    for kw in [dict(shadow={}), dict(labels={}), dict(flip="other")]:
        with pytest.raises(ValueError):
            engine.run(*args, "C", "standard", **kw)
    with pytest.raises(ValueError):
        engine.run(*args, "P", "standard")
    x["asof"] = t.stamp(e.t + 10)
    with pytest.raises(ValueError, match="exit review"):
        engine.run(t, e.t + 1, 300, *args[3:], "C", "standard")


@pytest.mark.parametrize(
    "profit,spread,matched,stopped", [(0, 1, 1, True), (1, 0, 1, True), (1, 1, 0, True), (1, 1, 1, False)]
)
def test_gates_never_authorize(profit, spread, matched, stopped):
    stats = {k: dict(profit=profit if k == "C" else 0, drawdown=0.1) for k in BOOKS}
    z = dict(
        stats=stats,
        capacity=dict(skip=0, refill=0, order=0, sparse=True, change_sparse=False, order_sparse=True),
        economics=dict(spread=spread),
        equal=dict(R=dict(matched=matched)),
    )
    v = verdict(z, dict(median=0))
    assert v["stop"] is stopped and not v["promotion_allowed"]
    assert v["status"] == ("stop" if stopped else "insufficient")


def test_eleven_generations_and_rejected_corruption(tmp_path, monkeypatch):
    tape, root, parent, pin = rebound_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(engine, "RANDOM_PATHS", 7)
    sdir = tmp_path / "patience"
    parent = sdir / write_patience(
        build_patience(tape, {}, root, parent, sha(parent), sha(parent.parent / "trades.csv")), sdir, True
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
    z = b["cases"]["standard"]
    assert len(s.tables["decisions"]) == 40 * len(s.tables["offers"])
    assert len(s.tables["costs"]) == 720
    assert len(s.tables["benchmarks"]) == 30
    assert all(x["standalone"] for x in z["windows"])
    for target, key, new in (
        (b["events"][0], "evidence", "bad"),
        (b["events"][0], "seal", "bad"),
        (b["events"][0]["field"][0], "source", "x"),
        (b["influence"][0], "difference", 1e8),
        (b["omissions"][0], "hold", 1e8),
        (z["capacity"], "order", 4e8),
        (z["attribution"][0]["choices"]["C"], "free", 99),
        (z["benchmarks"]["V"]["costs"][4], "future", -10),
        (z["benchmarks"]["K"]["windows"][0], "standalone", False),
        (z["payouts"]["P"], "full", 999),
        (z["equal"]["R"], "matched", -1e6),
        (s.report, "forward_samples", 1),
        (s.tables["random"][0], "mask_sha256", "x"),
        (s.tables["monthly"][0], "opening", 100),
        (s.tables["trades"][0], "commission", 0),
        (s.tables["decisions"][0], "contenders", -1),
        (s.tables["daily"][0], "cash", -1),
        (b["verdict"], "promotion_allowed", True),
    ):
        old = target[key]
        target[key] = new
        # Even after the attacker replaces the in-memory table commitment.
        for name, table in s.tables.items():
            if any(v is target for v in table):
                s.report["table_roots"][name] = digest(table)
        with pytest.raises(ValueError):
            verify(s)
        target[key] = old
        for name, table in s.tables.items():
            if any(v is target for v in table):
                s.report["table_roots"][name] = digest(table)
    verify(s)


def test_do_not_overwrite_inputs(tmp_path, monkeypatch):
    argv = ["competition"]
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
