"""Invented paths distinguish the frozen industry clock from sale and gain dates."""

from __future__ import annotations

import gzip
import json
from dataclasses import replace
from pathlib import Path

import pytest
from test_leaders import CODES, flat, invented, tape_fixture

from qp.research.industry import BANDS
from qp.research.industry.members import Series
from qp.research.industry.panel import build_panel
from qp.research.industry.prepare import sha
from qp.research.industry.signals import observe
from qp.research.leaders import inference
from qp.research.leaders.__main__ import write_report as write_leaders
from qp.research.leaders.signals import Sample
from qp.research.leaders.study import build as leaders
from qp.research.leaders.tape import Quote
from qp.research.persistence import diagnostics as prior_diagnostics
from qp.research.persistence import portfolio as prior_portfolio
from qp.research.persistence.__main__ import write_report as write_parent
from qp.research.persistence.signals import form as parent_form
from qp.research.persistence.study import build as persistence
from qp.research.rotation import BOOKS, CASES, PROTOCOL, diagnostics, portfolio
from qp.research.rotation.__main__ import main, write_report
from qp.research.rotation.attribution import verdict
from qp.research.rotation.diagnostics import contrast, interval
from qp.research.rotation.exposure import legs, match
from qp.research.rotation.outcomes import score
from qp.research.rotation.portfolio import run, validate_mask
from qp.research.rotation.signals import coverage, decisions, form, state
from qp.research.rotation.study import TABLES, build, parent_identity
from qp.research.rotation.validation import verify


@pytest.mark.assets
def test_pinned_decision():
    assert sha(Path(__file__).resolve().parents[3] / "research" / "ROTATION.md") == PROTOCOL
    assert BOOKS == tuple("RAGBHDEF") and len(CASES) == 6
    assert portfolio.RANDOM_PATHS == 999 and diagnostics.DRAWS == 10_000


def episode(last=280):
    t = tape_fixture()
    e = invented()
    d = t.stocks.dates[e.t + 5]
    t.market.bars[d][e.etf] = replace(t.market.bars[d][e.etf], adjusted_close=8)
    n = len(t.stocks.dates)
    for c in [CODES[0], *CODES[3:8]]:
        p = [10] * n
        p[e.t + 5] = 9
        t.stocks.prices[c] = Series(flat(p), flat([20000] * n))
    band = Sample(e.t + 1, last, [], [e], {})
    prior = parent_form(t.stocks, band)[2]
    return t, e, band, prior, form(t, band, prior)


def test_strict_majority_coverage_and_unsupported_exit():
    assert [coverage(n) for n in (4, 5, 6, 7, 9, 10, 11)] == [5, 5, 5, 6, 8, 8, 9]
    assert state(0.02, 10, 5, 1, 10) == "split" and state(-0.02, 10, 0, 5, 8) == "fade"
    assert state(0.02, 10, 5, 3, 8) == "continue" and state(0, 8, 8, 0, 8) == "split"
    assert state(-0.02, 9, 0, 7, 7) == state(None, 9, 0, 9, 9) == "unknown"
    with pytest.raises(ValueError):
        state(0.1, 9, 6, 5, 9)
    assert decisions("unknown", True, True, None) == ("B", "E")
    assert decisions("fade", None, True, True) == ("G", "D", "E")
    assert decisions("fade", True, None, None) == ("R", "G", "B", "E")


def test_trio_excluded_and_later_prices_cannot_change_orders():
    t, e, band, prior, (rows, peers, tickets) = episode()
    assert {x["code"] for x in peers} == set(CODES[3:])
    assert rows[0]["regime"] == "fade" and rows[0]["down"] == 5 and rows[0]["valid"] == 9
    assert tickets[e.key].exit("R") == tickets[e.key].exit("H") == tuple(CODES[:1])
    assert tickets[e.key].exit("G") == e.picks["A"]
    for i in range(e.t + 6, band.end + 1):
        t.market.bars[t.stocks.dates[i]] = {}
        t.cache[i, CODES[0]] = None
    assert form(t, band, prior) == (rows, peers, tickets)
    t, e, band, prior, (rows, peers, tickets) = episode(260)
    assert not rows and not peers and not tickets[e.key].rows
    assert score(t, e, prior[e.key], tickets[e.key], 260, "admitted") == ([], [], [])


def test_endpoint_excludes_first_five_days_and_final_close():
    t, e, band, prior, (_, _, tickets) = episode()
    c = CODES[0]
    t.cache[e.t + 6, c] = Quote(8000, 8000, 8)
    t.cache[e.t + 21, c] = Quote(11000, 5000, 5)
    rows, _, _ = score(t, e, prior[e.key], tickets[e.key], band.end, "admitted")
    assert rows[0]["relative"] == pytest.approx(11 / 8 - 1) and rows[0]["peer_return"] == 0
    assert rows[0]["recovered"] and not rows[0]["severe"] and rows[0]["reached"]
    assert rows[0]["closes"] == 15 and rows[0]["worst"] == 0
    for peer in CODES[3:5]:
        t.cache[e.t + 21, peer] = None
    rows, _, _ = score(t, e, prior[e.key], tickets[e.key], band.end, "admitted")
    assert rows[0]["relative"] is None and rows[0]["reason"] == "thin"
    rows, _, _ = score(t, e, prior[e.key], tickets[e.key], e.t + 20, "admitted")
    assert all(x["end"] is None and x["worst"] is None and x["reason"] == "censored" for x in rows)


def test_only_reviewed_seats_retry_and_same_capital_matches_fees():
    t, e, band, _, (_, _, tickets) = episode()

    def play(book, case="standard"):
        return run(t, band.start, band.end, [e], set(), tickets, book, case, trace=True)[1]

    r = play("R")
    a = play("A")
    assert [h["days"] for h in r.holdings] == [5, 20, 20]
    assert [h["days"] for h in play("R", "delay").holdings] == [6, 20, 20]
    assert [h["days"] for h in play("G", "review_all").holdings] == [6, 6, 6]
    assert play("A", "delay") == a
    assert sum(x["net"] for x in legs(r)) == pytest.approx(r.daily[-1]["nav"] - 300000)
    p = match(legs(r)[5], legs(a)[5])
    assert p["prior"] == p["A_prior"] and p["common_post"] == p["post"] < p["A_post"]
    assert p["matched"] == pytest.approx(-p["fees"])
    t.cache[e.t + 6, CODES[0]] = None
    assert play("R").holdings[0]["days"] == 7
    assert not run(t, band.start, e.t + 5, [e], set(), tickets, "R", "standard", trace=True)[1].holdings[0]["closed"]


def test_common_amount_is_downscaled_twice_includes_unmatched_exit_fees():
    x = dict(day="1", prior=0, post=200, overnight=0, intraday=20, fees=5, net=15)
    y = dict(day="1", prior=300, post=100, overnight=-20, intraday=10, fees=2, net=-12)
    z = match(x, y)
    assert z["common_prior"] == 0 and z["common_post"] == 100
    assert z["actual"] == 27 and z["matched"] == -3 and z["unmatched"] == 30
    with pytest.raises(ValueError):
        match(x, dict(y, day="2"))


def test_counterfactuals_do_not_select_by_entry_fill():
    _, e, _, _, (_, _, tickets) = episode()
    validate_mask([e], tickets, "within", {e.key: (CODES[1],)})
    validate_mask([e], tickets, "pullbacks", {e.key: (CODES[0],)})
    for kind, chosen in (("within", ()), ("within", (CODES[3],)), ("pullbacks", (CODES[1],))):
        with pytest.raises(ValueError):
            validate_mask([e], tickets, kind, {e.key: chosen})


def test_undefined_draws_are_not_zero():
    x = [dict(entry="2021-01-10", regime="continue", relative=0.1)]
    assert interval(x, ["2021-0" + str(i) for i in range(1, 7)])["high"] is None
    assert contrast(x)["gap"] is None


def test_three_generations_of_cash_and_rejected_corruption(tmp_path, monkeypatch):
    for module, key, n in (
        (inference, "RANDOM_BOOKS", 7),
        (inference, "DRAWS", 110),
        (prior_portfolio, "RANDOM_PATHS", 7),
        (prior_diagnostics, "DRAWS", 110),
        (portfolio, "RANDOM_PATHS", 7),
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
    with pytest.raises(ValueError, match="changed parent"):
        parent_identity(f, "0" * 64, {}, pin)
    with pytest.raises(ValueError, match="trade archive"):
        build(tape, {}, root, f, sha(f), sha(prior), "0" * 64)
    s = build(tape, {}, root, f, sha(f), sha(prior), pin)
    out = tmp_path / "out"
    name = write_report(s, out)
    assert len(s.tables["random"]) == 28 and len(s.tables["windows"]) == 12
    assert len(s.tables["forecasts"]) == len(s.tables["outcomes"]) == 6
    assert len(list(out.iterdir())) == len(TABLES) + 2
    assert sha(out / name) in name
    assert all(sha(out / r.split()[1]) == r.split()[0] for r in (out / "SHA256SUMS").read_text().splitlines())
    b = s.report["bands"]["recent"]
    data = json.loads(gzip.decompress((out / name).read_bytes()))
    assert data["verdict"]["promotion_allowed"] is False and data["verdict"]["stop"]
    for target, key, new in (
        (s.report, "forward_samples", 1),
        (b["forecasts"][0], "lag", None),
        (s.tables["breadth"][0], "code", b["forecasts"][0]["code"]),
        (s.tables["universe"][0], "change", 123),
        (b["outcomes"][0], "forecast", "f" * 64),
        (s.tables["random"][0], "trial", 0),
        (s.tables["matched"][0], "matched", 2),
        (s.tables["daily"][0], "cash", 1),
        (b["cases"]["standard"]["stats"]["A"], "profit", 1),
        (b["verdict"], "promotion_allowed", True),
    ):
        previous = target[key]
        target[key] = new
        with pytest.raises(ValueError):
            verify(s)
        target[key] = previous
    verify(s)
    b["cases"]["standard"]["economics"]["spread"] = 1
    b["cases"]["standard"]["equal"]["R"]["matched"] = -1
    assert verdict(b["cases"], b["tests"]["admitted"], b["controls"])["stop"]


def test_do_not_overwrite_inputs(tmp_path, monkeypatch):
    argv = ["rotation"]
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
        "leaders-sha256",
        "trades-sha256",
    ):
        argv += ["--" + k, str(tmp_path)]
    monkeypatch.setattr("sys.argv", argv)
    assert main() == 2 and not list(tmp_path.iterdir())
