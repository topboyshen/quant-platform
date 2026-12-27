"""Synthetic openings and ledgers only."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_leaders import CODES, flat, tape_fixture
from test_rotation import episode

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
from qp.research.persistence.signals import form as first
from qp.research.persistence.study import build as persistence
from qp.research.precursor import PROTOCOL
from qp.research.precursor import portfolio as precursor
from qp.research.precursor.__main__ import main, write_report
from qp.research.precursor.outcomes import compare, score
from qp.research.precursor.portfolio import run as play
from qp.research.precursor.signals import activity, breadth, decide, freeze
from qp.research.precursor.study import TABLES, build
from qp.research.precursor.validation import verify
from qp.research.restart import portfolio as restart
from qp.research.restart.__main__ import write_report as write_restart
from qp.research.restart.signals import freeze as confirm
from qp.research.restart.study import build as build_restart
from qp.research.rotation import diagnostics, portfolio
from qp.research.rotation.__main__ import write_report as write_rotation
from qp.research.rotation.signals import form as fifth
from qp.research.rotation.study import build as rotation


@pytest.mark.assets
def test_pinned_protocol():
    assert sha(Path(__file__).resolve().parents[3] / "research" / "PRECURSOR.md") == PROTOCOL
    assert precursor.RANDOM_PATHS == 999 and diagnostics.DRAWS == 10000


def example(last=280):
    tape, e, band, _, _ = episode(last)
    n = len(tape.stocks.dates)
    for c in [CODES[0], *CODES[3:8]]:
        seq = [10] * n
        seq[e.t + 4] = 7 if c == CODES[0] else 8
        seq[e.t + 5] = 9
        tape.stocks.prices[c] = Series(flat(seq), flat([20000] * n))
    old = first(tape.stocks, band)[2]
    _, panel, records = fifth(tape, band, old)
    peers = {r["code"]: r["prices"] for r in panel} if panel else {c: [] for c in CODES[3:]}
    ticket = records[e.key]
    row = freeze(tape, e, ticket, peers, last, "admitted")
    return tape, e, ticket, peers, row


def test_strict_rise_and_constant_breadth_denominator():
    pool = {str(k): [8, 9, 9, 9, 8, 9] for k in range(5)}
    evidence = breadth(pool)
    assert (evidence["up4"], evidence["up5"], evidence["valid"]) == (0, 5, 5)
    assert decide("fade", [10, 8, 8, 9, 8, 9], evidence, 2)["orders"] == ["I", "B"]
    strong = [10, 8, 8, 9, 7, 9]
    assert decide("split", strong, evidence, 1)["orders"] == list("PIRB")
    assert decide("fade", strong, evidence, 1.01)["orders"] == list("PIRBV")
    assert not decide("continue", strong, evidence, 2)["orders"]
    pool["5"] = []
    assert breadth(pool)["valid"] == 5
    pool["6"] = []
    thin = breadth(pool)
    assert thin["improving"] is thin["peer_day"] is None
    assert decide("unknown", strong, thin, None)["leader"] is None
    assert activity([1, 2, 3, 4, 5]) == 2 and activity([1, 2, 0, 4, 5]) is None
    assert not breadth({"a" + str(i): [10] * 6 for i in range(6)})["improving"]
    assert not decide("split", [10, 9, 9, 9, 9, 9], dict(evidence, peer_day=-0.2), 1.01)["leader"]


def test_early_plan_is_invariant_to_later_confirmation_and_opens():
    t, e, old, peers, x = example()
    assert x["trigger"] and x["seats"][0]["orders"] == list("PIRB")
    assert "confirmed" not in x and "S" not in x["seats"][0]["orders"]
    late = confirm(t, e, old, 280, "admitted")[0]
    assert late["confirmed"]
    y, _ = score(t, e, 280, x, late)
    assert y["bucket"] == "tp" and y["seats"][0]["orders"] == list("PISRB")
    assert y["relative"] == y["whole_relative"] == 0
    for i in range(e.t + 6, 281):
        t.market.bars[t.stocks.dates[i]] = {}
        t.cache[i, CODES[0]] = None
    assert freeze(t, e, old, peers, 280, "admitted") == x
    z, _ = score(t, e, 280, x, confirm(t, e, old, 280, "admitted")[0])
    assert z["confirmed"] is z["relative"] is z["whole_relative"] is None
    assert z["seats"][0]["orders"] == list("PIRB") and z["bucket"] == "unknown"
    with pytest.raises(ValueError, match="roster"):
        freeze(t, e, old, dict(peers, extra=[]), 280, "admitted")


@pytest.mark.parametrize(
    ("book", "case", "at"),
    [
        ("P", "standard", 6),
        ("I", "delay", 6),
        ("S", "delay", 11),
        ("P", "delay", 7),
        ("S", "lag_all", 12),
        ("R", "lag_all", 7),
        ("B", "standard", 6),
    ],
)
def test_expiry_and_delay(book, case, at):
    t, e, _, _, x = example()
    stats, j = play(t, e.t + 1, 280, [e], set(), {e.key: dict(x, delayed=(CODES[0],))}, book, case, trace=True)
    assert stats["buys"] == 1
    assert j.holdings[0]["entry"] == t.stamp(e.t + at)
    assert j.holdings[0]["through"] == t.stamp(e.t + 21)
    assert j.holdings[0]["cost"] <= 300000 / 18


def test_clock_missing_marks_and_random_masks():
    t, e, _, _, x = example(264)
    assert x["trigger"]
    assert not example(260)[-1]["candidate"]

    def run(book="P", **kw):
        return play(t, e.t + 1, 264, [e], set(), {e.key: dict(x, delayed=())}, book, "standard", **kw)[0]

    assert run()["buys"] == 1 and run("S")["buys"] == 0
    assert run(null={(e.key, CODES[0])}) == run()
    for mask in (set(), {(e.key, CODES[2])}):
        with pytest.raises(ValueError, match="random"):
            run(null=mask)
    t.cache[e.t + 6, CODES[0]] = None
    assert run()["buys"] == 0


def test_probability_gap_is_not_a_return_difference():
    a = dict(entry="2022-04-06", candidate=True, trigger=True, confirmed=True)
    b = dict(a, confirmed=False)
    u = dict(a, confirmed=None)
    c = dict(a, trigger=False)
    z = compare([a, b, u, c, dict(b, candidate=False)])
    assert z["positive"] == 2 and z["negative"] == 1 and z["unknown"] == 1
    assert z["gap"] == -0.5 and z["base_rate"] == 2 / 3 and z["recall"] == 0.5 and z["sparse"]
    z = compare([a, b], ["2022-0" + str(i) for i in range(1, 7)])
    assert z["no"] is z["gap"] is z["low"] is None and z["defined"] == 0


def test_five_generations_of_cash_and_rejected_corruption(tmp_path, monkeypatch):
    for module, key, n in (
        (inference, "RANDOM_BOOKS", 7),
        (inference, "DRAWS", 110),
        (prior_portfolio, "RANDOM_PATHS", 7),
        (prior_diagnostics, "DRAWS", 110),
        (portfolio, "RANDOM_PATHS", 7),
        (restart, "RANDOM_PATHS", 7),
        (precursor, "RANDOM_PATHS", 7),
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
        (b["events"][0], "confirmed", "bad"),
        (b["events"][0]["seats"][0], "whole_relative", 100),
        (b["breakdown"][0], "events", 37),
        (b["test"], "gap", 200),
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
    argv = ["precursor"]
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
