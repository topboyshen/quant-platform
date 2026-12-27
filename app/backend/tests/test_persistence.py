"""An invented market tests the decision clock, rival accounts and retrospective labels."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest
from test_leaders import CODES, flat, invented, tape_fixture

from qp.research.industry import BANDS
from qp.research.industry.members import Series
from qp.research.industry.panel import build_panel
from qp.research.industry.prepare import sha
from qp.research.industry.signals import observe as sector_signals
from qp.research.leaders import inference
from qp.research.leaders.__main__ import write_report as save_parent
from qp.research.leaders.signals import Sample
from qp.research.leaders.study import build as make_parent
from qp.research.leaders.tape import Quote
from qp.research.persistence import BOOKS, CASES, HORIZONS, PROTOCOL, diagnostics, portfolio
from qp.research.persistence.__main__ import main, write_report
from qp.research.persistence.attribution import ledger_rows, reconcile, verdict
from qp.research.persistence.diagnostics import auc, diagnostic, flag, interval
from qp.research.persistence.outcomes import labels
from qp.research.persistence.portfolio import random_control, run
from qp.research.persistence.signals import classify, form, last_six, observe
from qp.research.persistence.study import TABLES, build, parent_identity
from qp.research.persistence.validation import verify


@pytest.mark.assets
def test_frozen_persistence_question():
    assert sha(Path(__file__).resolve().parents[3] / "research" / "PERSISTENCE.md") == PROTOCOL
    assert BOOKS == tuple("PASXDEMF") and len(CASES) == 6
    assert HORIZONS == ((0, 5), (0, 10), (0, 20), (5, 15))
    assert portfolio.RANDOM_PATHS == 999 and diagnostics.DRAWS == 10000


def episode():
    tape = tape_fixture()
    e = invented()
    n = len(tape.stocks.dates)
    # Confirmation and review have opposite leaders. Unadjusted trade prices
    # are flat. Tests of forward returns use a fresh tape with a flat adjusted series.
    for c, data in zip(
        CODES[:2], ([15, 14, 13, 12, 11, 10, 11, 12, 13, 14, 15], [5, 6, 7, 8, 9, 10, 9, 8, 7, 6, 5]), strict=True
    ):
        series = [10] * n
        series[e.t - 5 : e.t + 6] = data
        tape.stocks.prices[c] = Series(flat(series), flat([20_000] * n))
    band = Sample(257, 280, [], [e], {})
    return tape, e, form(tape.stocks, band)[2]


def test_three_strict_signs_and_zero_information():
    tie = classify([10] * 6, [200] * 5, 0, 8)
    assert tie["up"] == tie["down"] == tie["score"] == 0 and tie["warn"] is False
    signs = classify([10, 11, 10, 10, 12, 10], [2, 1, 9999, 1, 2], 0, 8)
    assert signs["score"] == 1 and signs["state"] == "mixed" and signs["up"] == signs["down"] == 3
    signs = classify([10, 11, 10, 10, 12, 10], [2, 1, 9999, 1, 3], 0, 8)
    assert signs["score"] == 2 and signs["warn"] and not signs["relative"]
    assert classify([], [], 0, 9)["warn"] is None
    assert classify([10] * 6, [1] * 5, 0, 7)["state"] == "unknown"
    with pytest.raises(ValueError):
        classify([10] * 6, [1] * 4 + [float("nan")], 0, 9)
    with pytest.raises(ValueError):
        last_six(Series(flat([10] * 6), flat([1] * 6)), 4)


def test_two_clocks_fixed_population_and_censored_review():
    t, e, orders = episode()
    assert [r["score"] for r in orders["e"].first] == [3, 0, 0]
    assert [r["score"] for r in orders["e"].review] == [0, 3, 0]
    first, review = observe(t.stocks, e, 0), observe(t.stocks, e, 5)
    for offset, expected in ((5, review), (0, first)):
        for c, data in t.stocks.prices.items():
            stop = e.t + offset + 1
            t.stocks.prices[c] = Series(data.price[:stop], flat([20000] * stop))
        assert observe(t.stocks, e, offset) == expected
    _, frozen, decisions = form(t.stocks, Sample(257, 260, [], [e], {}))
    assert len(frozen) == 3 and not decisions["e"].review
    assert labels(t, e, decisions["e"], 5, 15, 260, "admitted") == ([], [])
    t = tape_fixture()
    assert run(t, 257, 260, [e], set(), decisions, "D", "standard")[0]["open_lots"] == 3
    with pytest.raises(ValueError, match="review clock"):
        run(t, 257, 262, [e], set(), decisions, "D", "standard")
    with pytest.raises(ValueError, match="order"):
        form(t.stocks, Sample(257, 260, [], [e, e], {}))


def test_gaps_and_small_sets_never_produce_automatic_exits():
    t, e, _ = episode()
    n = len(t.stocks.dates)
    for c in CODES[-5:]:
        data = [20000] * n
        data[e.t] = 0
        t.stocks.prices[c] = Series(flat([10] * n), flat(data))
    _, rows, orders = form(t.stocks, Sample(257, 280, [], [e], {}))
    assert all(x["peers"] == 7 and x["warn"] is None for x in rows)
    for book, buys in (("P", 0), ("S", 0), ("X", 0), ("A", 3), ("D", 3)):
        s, j = run(t, 257, 280, [e], set(), orders, book, "standard", trace=True)
        assert s["buys"] == buys
        assert all(x["days"] == 20 for x in j.holdings)


def test_review_labels_do_not_include_the_first_five_days_or_last_close():
    t, e, orders = episode()
    tape = orders["e"]
    t = tape_fixture()
    t.cache[262, CODES[0]] = Quote(8000, 8000, 8)
    t.cache[277, CODES[0]] = Quote(10000, 4000, 4)
    t.cache[260, CODES[1]] = Quote(10000, 9000, 9)
    initial, _ = labels(t, e, tape, 0, 20, 280, "admitted")
    review, group = labels(t, e, tape, 5, 15, 280, "admitted")
    assert initial[0]["change"] == 0 and initial[0]["rank"] == 1 and initial[0]["severe"]
    assert initial[1]["severe"] and initial[1]["upper"] and not initial[2]["upper"]
    assert review[0]["change"] == 0.25 and review[0]["worst"] == 0 and len(group) == 12
    assert review[1]["start"] == t.stamp(262) and review[1]["severe"] is False
    t.cache[268, CODES[0]] = None
    assert labels(t, e, tape, 5, 15, 280, "admitted")[0][0]["severe"] is None
    t.cache[277, CODES[0]] = None
    a, _ = labels(t, e, tape, 0, 20, 280, "admitted")
    assert a[0]["reason"] == "missing" and a[0]["rank"] is None and a[0]["change"] is None
    for c in CODES[-4:]:
        t.cache[277, c] = None
    a, _ = labels(t, e, tape, 0, 20, 280, "admitted")
    assert a[1]["reason"] == "thin" and a[1]["bottom"] is None
    short, _ = labels(t, e, tape, 0, 20, 276, "admitted")
    assert all(x["reason"] == "censored" and x["end"] is None and x["severe"] is None for x in short)
    with pytest.raises(ValueError):
        labels(t, e, tape, 5, 20, 280, "admitted")


def test_diagnostic_denominators_ties_and_undefined_blocks(monkeypatch):
    monkeypatch.setattr(diagnostics, "DRAWS", 110)
    t, e, orders = episode()
    t.cache[277, CODES[0]] = Quote(7000, 7000, 7)
    rows, _ = labels(t, e, orders["e"], 0, 20, 280, "admitted")
    d = diagnostic(rows + [dict(rows[0], warn=None), dict(rows[0], rank=None)])
    assert d["unknown"] == d["missing"] == d["caught"] == d["mixed_events"] == 1
    assert d["precision"] == d["recall"] == d["delta"] == d["within"] == d["auc"] == d["retention"] == 1
    assert auc([dict(x, score=2) for x in rows]) == 0.5 and auc([]) is None
    assert diagnostic([])["delta"] is None
    months = [f"2020-0{i}" for i in range(1, 5)]
    bounds = interval(rows, months)
    assert bounds["defined"] == 110 and bounds["low"] == bounds["high"] == 1
    assert flag(dict(delta=1, interval=bounds)) == "historical_only"
    bounds = interval(rows[1:], months)
    assert bounds["omitted"] == 110 and bounds["low"] is None and bounds["estimate"] is None
    assert flag(dict(delta=None, interval=bounds)) == "uncertain"
    assert flag(dict(delta=0, interval=bounds)) == "unsupported"
    with pytest.raises(ValueError):
        interval(rows, months[::-1])


def test_same_budget_substitution_scheduled_review_and_delayed_exit():
    t, e, orders = episode()

    def simulate(book, case="standard", end=280):
        return run(t, 257, end, [e], set(), orders, book, case, trace=True)

    a, full = simulate("A")
    p, filtered = simulate("P")
    assert p["buys"] == 2 and a["buys"] == 3 and p["blocked"] == 0
    assert filtered.trades[:2] == [
        {**x, "cash_after": y["cash_after"], "settled_after": y["settled_after"]}
        for x, y in zip(full.trades[1:3], filtered.trades[:2], strict=True)
    ]
    assert [x["code"] for x in simulate("X")[1].trades[:3]] == [CODES[3], CODES[1], CODES[2]]
    assert simulate("S")[0] == p
    assert simulate("D")[1].trades[3]["code"] == CODES[1]
    assert [x["day"] for x in simulate("D")[1].trades[3:]] == [t.stamp(262), t.stamp(277), t.stamp(277)]
    for b in BOOKS:
        assert simulate(b, "lag_all")[1].trades[0]["day"] == t.stamp(258)
    assert simulate("E", "lag_all")[1].holdings[0]["days"] == 4
    assert simulate("P", "late", 257)[0]["issues"] == {"held_cash": 1, "late_beyond_window": 2}
    t.cache[262, CODES[1]] = Quote(9000, 10000, 10)
    s, j = simulate("D")
    assert s["retries"] == 1 and j.trades[3]["day"] == t.stamp(263)
    assert simulate("A")[0]["profit"] == a["profit"]
    orders["e"].first[0]["asof"] = t.stamp(257)
    with pytest.raises(ValueError, match="another roster"):
        simulate("A")


def test_mask_requires_equal_plans_and_same_seats_even_if_order_fails(monkeypatch):
    monkeypatch.setattr(portfolio, "RANDOM_PATHS", 15)
    t, e, orders = episode()
    t.cache[257, CODES[1]] = None
    for book in ("P", "D"):
        control, paths = random_control(t, 257, 280, [e], orders, book, 0)
        assert control["planned"] == 1 and control["at_least"] == 0
        assert len({x["mask_sha256"] for x in paths}) == 3
        assert random_control(t, 257, 280, [e], orders, book, 0) == (control, paths)
        for bad in ((), (CODES[4],), (CODES[1],) * 2):
            with pytest.raises(ValueError, match="random control"):
                run(t, 257, 280, [e], set(), orders, book, "standard", mask={"e": bad})
    assert run(t, 257, 280, [e], set(), orders, "D", "standard")[0]["blocked"] == 1


def test_exact_attribution_and_no_double_count():
    t, e, orders = episode()
    t.cache[277, CODES[0]] = Quote(9800, 9800, 9.8)
    results = {k: run(t, 257, 280, [e], set(), orders, k, "standard", trace=True) for k in ("P", "A", "D")}
    marks = sum((labels(t, e, orders["e"], o, h, 280, "admitted")[0] for o, h in HORIZONS), [])
    seats = ledger_rows([e], marks, {k: v[1] for k, v in results.items()})
    stats = {k: v[0] for k, v in results.items()}
    _, impact, effect = reconcile(seats, stats)
    assert effect["edge"] == effect["avoided"] > 0 and effect["forgone"] == effect["resize"] == 0
    assert impact["event"]["remaining"] == 0 and impact["group"]["net_share"] == 1
    seats[0]["P"] += 0.01
    with pytest.raises(ValueError, match="unreconciled"):
        reconcile(seats, stats)


def test_frozen_parent_replay_and_tamper_detection(tmp_path, monkeypatch):
    for module, field, number in (
        (inference, "RANDOM_BOOKS", 7),
        (inference, "DRAWS", 110),
        (portfolio, "RANDOM_PATHS", 7),
        (diagnostics, "DRAWS", 110),
    ):
        monkeypatch.setattr(module, field, number)
    tape = tape_fixture(True)
    sessions = tape.market.sessions
    for name in BANDS:
        monkeypatch.setitem(BANDS, name, (str(sessions[0]), str(sessions[-1])))
    root = sector_signals(tape.market, build_panel(tape.stocks))[-1].record["seal"]
    parent = make_parent(tape, {}, root)
    folder = tmp_path / "source"
    report = folder / save_parent(parent, folder, True)
    with pytest.raises(ValueError, match="changed parent"):
        parent_identity(report, "0" * 64, {})
    with pytest.raises(ValueError, match="incompatible"):
        build(tape, {"different": True}, root, report, sha(report))
    study = build(tape, {}, root, report, sha(report))
    out = tmp_path / "out"
    name = write_report(study, out)
    assert len(study.tables["random"]) == 28 and len(study.tables["windows"]) == 12
    assert len(study.tables["forecasts"]) == 12 and len(study.tables["outcomes"]) == 24
    assert all(sha(out / r.split()[1]) == r.split()[0] for r in (out / "SHA256SUMS").read_text().splitlines())
    assert len(list(out.iterdir())) == len(TABLES) + 2 and sha(out / name) in name
    data = json.loads(gzip.decompress((out / name).read_bytes()))
    assert data["verdict"]["promotion_allowed"] is False and data["verdict"]["stop"]
    b = study.report["bands"]["recent"]
    for case in ("late", "adverse", "partial"):
        for book in BOOKS[1:]:
            assert b["cases"][case]["stats"][book] == b["cases"]["standard"]["stats"][book]
    for target, key, new in (
        (study.report, "forward_samples", 1),
        (b["forecasts"][0], "score", 4),
        (b["outcomes"][0], "forecast", "f" * 64),
        (study.tables["daily"][0], "cash", 1),
        (study.tables["universe"][0], "change", 123),
        (study.tables["random"][0], "trial", 0),
        (study.tables["costs"][0], "wins", 22),
        (b["cases"]["standard"]["stats"]["M"], "profit", 0),
        (b["verdict"], "promotion_allowed", True),
    ):
        previous = target[key]
        target[key] = new
        with pytest.raises(ValueError):
            verify(study)
        target[key] = previous
    verify(study)
    z = b["cases"]["standard"]
    z["economics"]["spread"] = 1
    z["stats"]["P"]["profit"] = -0.01
    assert verdict(b["cases"], b["diagnostics"][2], b["controls"]["P"])["stop"]


def test_refuse_in_place_replay(monkeypatch, tmp_path):
    argv = ["study"]
    for key in (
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
    ):
        argv += ["--" + key, str(tmp_path)]
    monkeypatch.setattr("sys.argv", argv)
    assert main() == 2 and not list(tmp_path.iterdir())
