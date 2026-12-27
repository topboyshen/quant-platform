"""Invented calendars, securities and account paths. No personal research artifacts."""

from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import json
import struct
from array import array
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from qp.research.industry import BANDS, BY_CODE, GROUPS
from qp.research.industry.members import Series, Stocks
from qp.research.industry.panel import build_panel
from qp.research.industry.prepare import sha
from qp.research.industry.signals import observe
from qp.research.leaders import BOOKS, CASES, PROTOCOL, inference
from qp.research.leaders.__main__ import cell, check_chain, main, verify, write_report
from qp.research.leaders.account import Account, run
from qp.research.leaders.effects import breakdown, concentration, describe, outcome
from qp.research.leaders.execution import Lot, charges, collar, quantity, refusal, value
from qp.research.leaders.inference import bridge, costs, randomized, verdict
from qp.research.leaders.prepare import freeze
from qp.research.leaders.signals import Event, allocate, eligibility, rank, sample
from qp.research.leaders.study import build
from qp.research.leaders.tape import Distribution, Prices, Quote, Tape, company_names, distributions, stock_price
from qp.research.personal.market import Action, Bar, Date, Market
from qp.research.personal.report import Row, encoded
from qp.research.trend.signals import BENCH

DAY = dt.timedelta(days=1)
ETF = GROUPS["44"][0]
CODES = [f"{i:06}" for i in range(1, 13)]


def flat(values):
    return array("f", values)


def tape_fixture(broad=False):
    months = {f"2020-{i:02d}": [Date(2020, i, j) for j in range(2, 12)] for i in range(1, 13)}
    sessions = sum(months.values(), []) + [Date(2021, 1, 2)]
    dates = [sessions[0] - i * DAY for i in range(255, 0, -1)] + sessions
    bars: dict[Date, dict[str, Bar]] = {}
    for i, day in enumerate(dates):
        bars[day] = {}
        for c in [*BY_CODE, BENCH]:
            rate = 10 + i * 0.001 if c != BENCH else 10.0
            bars[day][c] = Bar(rate, rate, rate, rate, 1e6, 1e7)
    fund = Market("a" * 64, {c: c for c in BY_CODE}, sessions, bars, {}, {}, months)
    labels = dict.fromkeys(CODES, "44")
    if broad:
        for j, g in enumerate(GROUPS):
            if g != "44":
                labels.update({f"{200 + j * 10 + i:06}": g.split("+")[0] for i in range(10)})
        labels.update({f"{c:06}": "22" for c in range(3000, 5500)})
    weights = dict.fromkeys(labels, 100 / len(labels))
    n = len(dates)
    prices: dict[str, Series] = {}
    raw: dict[str, Prices] = {}
    base = flat([10] * n)
    amount = flat([20000] * n)
    f = flat([1] * n)
    volume = flat([2000] * n)
    constant = Series(base, amount)
    default = Prices(base, base, f, volume)
    for c in labels:
        if broad and c in CODES:
            p = flat([10 + min(max(0, i - 265), 15) * int(c) / 100 for i in range(n)])
            prices[c] = Series(p, amount)
            raw[c] = Prices(p, p, f, volume)
            weights[c] *= 1.15 - int(c) / 40
        else:
            prices[c] = constant
            raw[c] = default
    pubs = {dates[200]: labels, dates[300]: labels}
    stocks = Stocks(dates, prices, pubs, dict.fromkeys(dates[210::15], weights), {}, "b" * 64)
    names = {(s, c): ("样本", False) for s in pubs for c in labels}
    return Tape(stocks, fund, names, raw, {}, "c" * 64)


def invented(t=256, group="44", key="e", common=8):
    pool: dict[str, Row] = {
        c: dict(code=c, amount=2e7, weight=i + 1, early=-i, late=i, whole=-i, reason="", name="样本")
        for i, c in enumerate(CODES)
    }
    return Event(t, key, group, common, ETF, rank(pool, ETF), pool, "f" * 64)


@pytest.mark.assets
def test_protocol_is_immutable():
    assert sha(Path(__file__).resolve().parents[3] / "research" / "LEADERS.md") == PROTOCOL
    assert BANDS["recent"] == ("2024-03-01", "2026-11-13")
    assert BOOKS == ("A", "M", "L", "R", "F") and len(CASES) == 5


def test_dated_filters_strength_ties_and_peer_exclusion():
    args = ("000001", "样本", False, True, 0.01, 2e7, 10000)
    assert eligibility(*args) == ""
    for field, changed, expected in [
        (0, "300001", "board"),
        (0, "688001", "board"),
        (1, "*ST警", "warning"),
        (1, "某某退", "warning"),
        (2, True, "conflict"),
        (3, False, "history"),
        (4, 0, "weight"),
        (5, 2e7 - 0.01, "amount"),
        (6, 166670, "lot"),
    ]:
        trial: list[Any] = list(args)
        trial[field] = changed
        assert eligibility(*trial) == expected
    e = invented()
    assert e.picks["A"] == tuple(CODES[:3]) and e.picks["L"] == tuple(CODES[-1:-4:-1])
    assert e.picks["M"] == tuple(CODES[3:6]) and e.picks["F"] == (ETF,)
    tied = {c: dict(r, weight=1, early=1) for c, r in reversed(list(e.members.items()))}
    assert rank(tied, ETF)["A"] == tuple(CODES[:3])
    assert rank(tied, ETF)["M"] == tuple(CODES[3:6])
    assert rank({c: tied[c] for c in CODES[:7]}, ETF) == {}
    assert rank({}, ETF) == {}


def test_clock_never_recycles_failed_slots_but_resets_each_window():
    events = [
        invented(256, "44", "a"),
        invented(256, "27", "b"),
        invented(257, "44", "c"),
        invented(257, "15", "d"),
        invented(258, "66", "e"),
        invented(276, "44", "f"),
        invented(277, "67", "g", 4),
        replace(invented(278, "06", "h"), picks={}),
    ]
    assert allocate(events, 257, 300) == dict(
        a="admitted",
        b="admitted",
        c="overlap",
        d="admitted",
        e="capacity",
        f="admitted",
        g="thin_market",
        h="thin_group",
    )
    assert allocate(events, 259, 260) == {"e": "admitted"}
    with pytest.raises(ValueError):
        allocate(events + events, 257, 300)


def test_price_ticks_cash_fees_and_tax_dates():
    assert stock_price(0.366, 0.1) == 3660
    with pytest.raises(ValueError):
        stock_price(1.234, 1)
    assert collar(10010, False, True) == 10410
    assert collar(10010, True, True) == 9610
    assert collar(1001, False, False) == 1041
    assert value(100, 10010) == 100100
    assert charges("2022-04-28", True, True, 1_000_000, False, False).transfer == 20
    assert charges("2022-04-29", True, True, 1_000_000, False, False).transfer == 10
    assert charges("2023-08-27", True, True, 1_000_000, False, False).stamp == 1000
    assert charges("2023-08-28", True, True, 1_000_000, False, False).stamp == 500
    assert charges("2024-08-28", True, False, 1_000_000, False, False).stamp == 0
    assert charges("2024-08-28", False, True, 1_000_000, False, False).total() == 1000
    assert charges("2024-08-28", True, True, 1_000_000, True, False).total() == 3510
    assert charges("2024-08-28", True, True, 1_000_000, False, True).total() == 3010
    assert quantity("2024-01-01", True, 100000, 10000, False, False, False) == 0
    assert quantity("2024-01-01", True, 401000, 10000, False, False, True) == 200
    with pytest.raises(ValueError):
        collar(1001, True, True)
    with pytest.raises(ValueError):
        quantity("d", True, 123, 0, False, False, False)


def test_same_open_with_different_closes_never_changes_entry_or_order_size():
    t = tape_fixture()
    e = invented()

    def trades():
        _, j = run(t, 257, 257, [e], set(), "A", "standard", trace=True)
        return j.trades

    result = trades()
    t.cache[257, CODES[0]] = Quote(10000, 6000, 6)
    assert trades() == result
    t.cache[257, CODES[0]] = Quote(10300, 9900, 9.9)
    assert trades()[0]["qty"] == result[0]["qty"]
    t.cache[257, CODES[0]] = Quote(10410, 10410, 10.41)
    t.cache[257, CODES[1]] = None
    s, j = run(t, 257, 257, [e], set(), "A", "standard", trace=True)
    assert s["blocked"] == 2 and set(s["issues"]) == {"outside_limit", "no_open"}
    assert [x["code"] for x in j.trades] == [CODES[2]]
    assert s["open_lots"] == 1 and not j.holdings[0]["closed"]
    t.cache[257, CODES[0]] = Quote(10400, 10000, 10)
    assert not refusal(t, 257, CODES[0], False, 10400)


def test_refused_sale_stale_mark_and_t_plus_one_withdrawal():
    t = tape_fixture()
    e = invented()
    t.cache[277, CODES[0]] = Quote(9000, 9100, 9.1)
    t.cache[278, CODES[0]] = None
    s, j = run(t, 257, 280, [e], set(), "A", "standard", trace=True)
    assert s["retries"] == 3 and s["issues"] == dict(outside_limit=1, stale_close=1, no_open=1, no_reference=1)
    assert j.trades[-1]["day"] == t.stamp(280)
    assert j.daily[-1]["unsettled"] > 0 and j.daily[-1]["available"] < s["cash"]
    assert s["profit"] == -s["costs"] and s["open_lots"] == 0
    a = Account(t, "A", "standard", draw=True)
    a.advance(257, [e], False, False, None)
    a.lots[CODES[0]].due = 257
    with pytest.raises(ValueError, match="resale"):
        a.exits()
    a.lots[CODES[0]].due = 258
    a.cash = 0
    a.advance(258, [], True, True, None)
    assert a.cash > 0 and not a.paid and a.missed == 3_000_000
    a.advance(259, [], True, True, None)
    assert a.paid > 0 and a.cash == 0


def test_dividend_stock_split_pending_cash_and_no_lookahead_for_late_notice():
    t = tape_fixture()
    c = CODES[0]
    action = Distribution(Decimal(".25"), Decimal(".1"), Decimal(".2"), True)
    t.actions[260, c] = action
    t.cache[260, c] = Quote(7500, 7500, 10)
    stats, j = run(t, 257, 260, [invented()], set(), "A", "standard", trace=True)
    shares = j.trades[0]["qty"]
    assert stats["gross_cash"] == shares * 0.25
    assert stats["tax"] == pytest.approx(shares * 0.07)
    assert stats["receivable"] == pytest.approx(shares * 0.18)
    assert j.daily[-1]["positions"][c][0] == shares * 13 // 10
    assert j.daily[-1]["available"] == j.daily[0]["cash"]
    assert "rights_gap" not in stats["issues"]
    t.actions[260, c] = replace(action, known=False)
    stats, _ = run(t, 257, 260, [invented()], set(), "A", "standard")
    assert stats["gross_cash"] == 0 and stats["issues"] == {"late_notice": 1, "rights_gap": 1}
    t.actions[257, c] = action
    stats, _ = run(t, 257, 260, [invented()], set(), "A", "standard")
    assert stats["issues"] == {"ex_date": 1}
    lot = Lot("e", "44", ETF, 1, 2, 500, 2000, 100000, 0)
    assert lot.ex(Distribution(Decimal(0), Decimal(0), Decimal(1), True, True)) == (0, 0)
    assert lot.qty == 1000


def test_concentration_keeps_negative_and_unobserved_outcomes_separate():
    m = concentration(dict(a=0.4, b=0.2, c=0.2, d=0.2, e=-0.5), ("a", "d", "e"))
    assert m["top3"] == pytest.approx(0.8) and m["captured"] == pytest.approx(0.6)
    assert m["hhi"] == pytest.approx(0.28) and m["effective"] == pytest.approx(1 / 0.28)
    assert m["negative"] == -0.5 and m["hits"] == 1
    assert m["excluding_top3"] == -0.15
    for empty in ({}, {"a": -0.5, "b": 0.0}):
        assert concentration(empty, ())["hhi"] is None
    t = tape_fixture()
    e = invented()
    t.cache[277, CODES[0]] = None
    group, rows = outcome(t, e, 277, 20, "admitted")
    assert group["eligible"] == 12 and group["matched"] == 11 and group["edge"] is None
    assert rows[0]["change"] is None and group["hits"] is None
    late, r = outcome(t, e, 276, 20, "admitted")
    assert not r and late["end"] is None
    assert describe([late, group], 20, True)["censored"] == 1
    with pytest.raises(ValueError):
        outcome(t, e, 270, 1, "admitted")
    with pytest.raises(ValueError):
        breakdown([], 1, 0)


def test_two_largest_edges_use_positive_mass_but_subtract_from_net():
    # One missing fill, one losing comparison and a repeated issuer across entries.
    lots: list[Row] = []
    for cycle, (active, matched) in enumerate(((100, 10), (60, 20), (20, 0), (10, 60))):
        for book, amount in (("A", active), ("M", matched)):
            if amount:
                lots.append(dict(book=book, event=str(cycle), group=str(cycle // 2), code=book, net=amount))
    lines, impact = breakdown(lots, 190, 90)
    assert [row["edge"] for row in lines if row["dimension"] == "event"] == [90, 40, 20, -50]
    top = impact["event_edge"]
    assert top["keys"] == ["0", "1"] and top["removed"] == 130
    assert top["total"] == 100 and top["remaining"] == -30
    assert top["positive"] == 150 and top["positive_share"] == pytest.approx(130 / 150)
    assert impact["code_profit"]["removed"] == 190 and impact["group_edge"]["removed"] == 130


def test_horizon_delay_capacity_and_no_replacement_on_unclosed_exit():
    t = tape_fixture()
    e = invented()
    full, base = run(t, 257, 278, [e], set(), "A", "standard", trace=True)
    _, delayed = run(t, 257, 278, [e], set(), "A", "late", trace=True)
    half, partial = run(t, 257, 278, [e], set(), "A", "partial", trace=True)
    double, _ = run(t, 257, 278, [e], set(), "A", "double")
    assert delayed.trades[0]["day"] == t.stamp(258) and delayed.trades[-1]["day"] == base.trades[-1]["day"] == t.stamp(
        277
    )
    assert half["max_exposure"] < full["max_exposure"] and full["profit"] > double["profit"]
    assert partial.trades[0]["qty"] == base.trades[0]["qty"] // 200 * 100
    t.cache[277, CODES[0]] = None
    stats, j = run(t, 257, 278, [e, invented(276, key="two")], set(), "A", "standard", trace=True)
    assert stats["issues"]["unclosed"] == 3 and stats["open_lots"] == 1
    assert all(x["event"] != "two" for x in j.trades)
    with pytest.raises(ValueError):
        run(t, 259, 280, [e], set(), "M", "standard")
    with pytest.raises(ValueError):
        run(t, 257, 280, [e], set(), "A", "bogus")


def test_random_control_is_funded_and_replayable(monkeypatch):
    monkeypatch.setattr(inference, "RANDOM_BOOKS", 23)
    t = tape_fixture()
    e = invented()
    first = randomized(t, 257, 278, [e], 0)
    assert first == randomized(t, 257, 278, [e], 0)
    info, paths = first
    assert info["paths"] == info["below"] == 23
    assert all(x["buys"] == 3 and x["costs"] > 0 and x["profit"] == -x["costs"] for x in paths)
    assert len({x["picks_sha256"] for x in paths}) > 10


def test_bootstrap_partial_tail_expenses_and_decision_are_separate(monkeypatch):
    monkeypatch.setattr(inference, "DRAWS", 100)
    a = [
        dict(month=str(i), through=str(i), opening=300000 + i, ending=300001 + i, net=1, complete=i < 12, paid=0)
        for i in range(13)
    ]
    m = [dict(x, opening=300000, ending=300000, net=0) for x in a]
    pairs = bridge(a, m)
    base, cases = costs(pairs, [])
    assert base["spread"] == 13 and base["months"] == 12
    assert cases[0]["low"] == pytest.approx(12, abs=0.01) and cases[1]["edge"] == 13 - 12 * 100
    assert cases[7]["edge"] == 13 - 12 * 100 - 600
    a[3]["paid"] = 100
    with pytest.raises(ValueError):
        bridge(a, m)
    with pytest.raises(ValueError):
        inference.resample(pairs[:2], 3)
    cases0: dict[str, Row] = {
        k: dict(
            economics=base,
            stats={book: dict(profit=13 if book == "A" else 0, drawdown=0.1) for book in BOOKS},
            impact={"g": dict(total=13, remaining=-2)},
            costs=cases,
        )
        for k in CASES
    }
    cases0["partial"]["stats"]["A"]["drawdown"] = 0.16
    decision = verdict(cases0)
    assert (
        decision["status"] == "insufficient" and decision["pause"] == ["partial"] and not decision["promotion_allowed"]
    )
    assert decision["concentrated"] == ["g"]
    base["spread"] = 0
    assert verdict(cases0)["stop"]


def test_replay_chains_and_selection_survive_removal_of_future(monkeypatch, tmp_path):
    monkeypatch.setattr(inference, "RANDOM_BOOKS", 7)
    monkeypatch.setattr(inference, "DRAWS", 110)
    t = tape_fixture(True)
    sessions = t.market.sessions
    for name in BANDS:
        monkeypatch.setitem(BANDS, name, (str(sessions[0]), str(sessions[-1])))
    panel = build_panel(t.stocks)
    signals = observe(t.market, panel)
    root = signals[-1].record["seal"]
    parent = sample(t, panel, signals, BANDS["recent"])
    assert len(parent.events) == 1 and parent.events[0].picks["A"] == tuple(CODES[:3])
    e = parent.events[0]
    stop = e.t + 1
    t2 = tape_fixture(True)
    keep = t2.stocks.dates[: stop + 1]
    t2.stocks.dates = keep
    t2.stocks.index = {k: v for k, v in t2.stocks.index.items() if k <= keep[-1]}
    t2.stocks.labels = {k: v for k, v in t2.stocks.labels.items() if k <= keep[-1]}
    t2.market.bars = {k: v for k, v in t2.market.bars.items() if k <= keep[-1]}
    t2.market.sessions = [s for s in t2.market.sessions if s <= keep[-1]]
    panel2 = build_panel(t2.stocks)
    copy = sample(t2, panel2, observe(t2.market, panel2), (str(sessions[0]), str(keep[-1])))
    assert copy.daily == parent.daily[: len(copy.daily)] and copy.events[0].seal == e.seal
    with pytest.raises(ValueError, match="parent signal"):
        build(t, {}, "0" * 64)
    s = build(t, {}, root)
    assert len(s.tables["random"]) == 14 and len(s.tables["windows"]) == 10
    # Changing A's execution cannot change the peer ledger, the ETF or the comparison clocks.
    for band in s.report["bands"].values():
        cases = band["cases"]
        for mode in ("late", "partial", "adverse"):
            for book in ("M", "L", "R", "F"):
                assert cases[mode]["stats"][book] == cases["standard"]["stats"][book]
            for window, base in zip(cases[mode]["windows"], cases["standard"]["windows"], strict=True):
                for column in ("start", "through", "admitted", "M_profit", "M_paid", "M_nav"):
                    assert window[column] == base[column]
    assert s.report["promotion_allowed"] is False and s.report["forward_samples"] == 0
    path = tmp_path / "out"
    filename = write_report(s, path)
    data = (path / filename).read_bytes()
    assert hashlib.sha256(data).hexdigest() in filename and json.loads(gzip.decompress(data))["protocol"] == PROTOCOL
    assert all(sha(path / r.split()[1]) == r.split()[0] for r in (path / "SHA256SUMS").read_text().splitlines())
    with pytest.raises(FileExistsError):
        write_report(s, path)
    s.report["promotion_allowed"] = True
    with pytest.raises(ValueError, match="scope"):
        verify(s)
    s.report["promotion_allowed"] = False
    s.tables["daily"][0]["cash"] += 1
    with pytest.raises(ValueError, match="unreconciled"):
        verify(s)
    s.tables["daily"][0]["cash"] -= 1
    s.tables["rosters"][0]["weight"] = 77
    with pytest.raises(ValueError, match="changed picks"):
        verify(s)
    assert cell("  =bad") == "'  =bad"
    with pytest.raises(ValueError):
        check_chain([], root)


def test_freeze_validates_parent_calendar_symbols_hashes_and_actions(tmp_path, monkeypatch):
    q = tmp_path / "qlib"
    src = tmp_path / "parent"
    src.mkdir()
    sym = q / "features/sz000001"
    sym.mkdir(parents=True)
    (q / "calendars").mkdir()
    dates = "2019-06-03\n2026-12-25\n"
    (q / "calendars/day.txt").write_text(dates)
    for field in ("open", "close", "factor", "volume"):
        (sym / (field + ".day.bin")).write_bytes(struct.pack("<fff", 0, 1, 1))
    revision = "a" * 32
    receipt = q / ".qlib-dolt-incremental.json"
    receipt.write_bytes(encoded(dict(sourceCommit=revision, status="validated", targetDate="2026-12-25")))
    (src / "calendar.txt").write_text(dates)
    (src / "symbols.txt").write_text("000001\n")
    for name in ("classifications.csv", "weights.csv", "quotes.bin"):
        (src / name).write_bytes(b"placeholder")
    meta = dict(
        qlib_receipt=sha(receipt), days=2, symbols=1, revision=revision, files={p.name: sha(p) for p in src.iterdir()}
    )
    (src / "manifest.json").write_bytes(encoded(meta))
    pin = sha(src / "manifest.json")
    names = tmp_path / "c.csv"
    names.write_text("published,code,name,conflict\n2019-06-03,000001,样本,0\n")
    actions = tmp_path / "d.csv"
    a = "2026-12-25,000001,2019-06-03,2019-06-02,0.02,0,0,1\n"
    actions.write_text("day,code,record,notice,cash,bonus,capital,parts\n" + a)
    out = tmp_path / "new"
    with pytest.raises(ValueError):
        freeze(q, src, "x", names, actions, out)
    digest = freeze(q, src, pin, names, actions, out)
    t = tape_fixture()
    t.stocks = Stocks(
        [Date(2019, 6, 3), Date(2026, 12, 25)],
        {"000001": Series(flat([1, 1]), flat([1, 1]))},
        {Date(2019, 6, 3): {"000001": "66"}},
        {},
        meta,
        pin,
    )
    t.market.actions = {Date(2026, 12, 25): [Action(ETF, "dividend", 0.05, "case")]}
    cut = Tape.read(out, digest, t.stocks, t.market)
    assert cut.quote(1, "000001") == Quote(1000, 1000, 1)
    assert cut.actions[1, ETF].cash == Decimal(".05")
    assert cut.actions[1, "000001"].cash == Decimal(".02")
    assert cut.stamp(1) == "2026-12-25"
    with pytest.raises(ValueError):
        cut.quote(-1, "000001")
    with pytest.raises(ValueError):
        cut.stamp(4)
    with pytest.raises(ValueError):
        freeze(q, src, pin, names, actions, out)
    with pytest.raises(ValueError):
        Tape.read(out, "x", t.stocks, t.market)
    (out / "actions.csv").write_text(actions.read_text() + a)
    with pytest.raises(ValueError):
        Tape.read(out, digest, t.stocks, t.market)
    with pytest.raises(ValueError):
        distributions(out, t.stocks, t.market)
    (out / "names.csv").write_text(names.read_text().replace("样本", "=test"))
    with pytest.raises(ValueError):
        company_names(out, t.stocks)
    monkeypatch.setattr(
        "sys.argv",
        [
            "leaders",
            "--dataset",
            str(src),
            "--stocks",
            str(src),
            "--trading",
            str(out),
            "--manifest-sha256",
            "x",
            "--stocks-sha256",
            "x",
            "--trading-sha256",
            "x",
            "--signal-root",
            "x",
            "--out",
            str(src),
        ],
    )
    assert main() == 2
