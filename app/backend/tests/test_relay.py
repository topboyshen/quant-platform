"""Synthetic openings and ledgers only."""

from __future__ import annotations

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
from qp.research.leaders.study import build as leaders
from qp.research.persistence import diagnostics as prior_diagnostics
from qp.research.persistence import portfolio as prior_portfolio
from qp.research.persistence.__main__ import write_report as write_parent
from qp.research.persistence.study import build as persistence
from qp.research.precursor import portfolio as precursor
from qp.research.precursor.__main__ import write_report as write_early
from qp.research.precursor.study import build as build_early
from qp.research.relay import PROTOCOL
from qp.research.relay import portfolio as relay
from qp.research.relay.__main__ import main, write_report
from qp.research.relay.outcomes import compare, score
from qp.research.relay.signals import decide, freeze
from qp.research.relay.study import TABLES, build, switches
from qp.research.relay.validation import verify
from qp.research.restart import portfolio as restart
from qp.research.restart.__main__ import write_report as write_restart
from qp.research.restart.study import build as build_restart
from qp.research.rotation import diagnostics, portfolio
from qp.research.rotation.__main__ import write_report as write_rotation
from qp.research.rotation.study import build as rotation


@pytest.mark.assets
def test_pinned_protocol():
    assert sha(Path(__file__).resolve().parents[3] / "research" / "RELAY.md") == PROTOCOL
    assert relay.RANDOM_PATHS == 999 and diagnostics.DRAWS == 10000


def sample(last=280):
    tape, e = tape_fixture(), invented()
    n = len(tape.stocks.dates)
    for i, c in enumerate(CODES):
        price = flat([10] * n)
        amounts = flat([20000] * n)
        price[e.t + 5] = [9, 10, 10, 11, 12, 13][i] if i < 6 else 10
        for d in range(e.t + 1, e.t + 6):
            amounts[d] = 10000 if i == 0 else 30000 if i == 5 else 20000
        tape.stocks.prices[c] = Series(price, amounts)
    parent = dict(
        event=e.key,
        origin=e.seal,
        signal=tape.stamp(e.t),
        entry=tape.stamp(e.t + 1),
        review=tape.stamp(e.t + 5) if last >= e.t + 5 else None,
        group=e.group,
        etf=e.etf,
        name="样本",
        regime="fade",
        admission="admitted",
        candidate=True,
        seats=[dict(code=c, orders=["I"] if c == CODES[0] else []) for c in CODES[:3]],
    )
    return tape, e, parent, freeze(tape, e, parent, last)


def test_cross_section_and_cutoff():
    t, e, prior, x = sample()
    assert x["pairs"] == [dict(out=CODES[0], into=CODES[5])]
    assert x["orders"]["H"] == [CODES[5], *CODES[1:3]]
    assert x["orders"]["N"] == x["orders"]["M"] == CODES[3:6][::-1]
    assert x["orders"]["L"] == CODES[6:9] and x["orders"]["I"] == CODES[:1]
    assert sum(s["post"] for s in x["seats"]) == pytest.approx(1)
    assert x["seats"][0]["before"] == 100_000_000
    r = score(t, e, 280, x)
    assert r["gap"] == 0 and r["winner"] == CODES[0]
    for at in range(e.t + 6, 281):
        for c in CODES:
            t.stocks.prices[c].price[at] = 999
            t.stocks.prices[c].traded[at + 1] = 1e12
            t.cache[at, c] = None
    assert freeze(t, e, prior, 280) == x
    assert "winner" not in x and "change" not in x["seats"][0]
    r = score(t, e, 280, x)
    assert r["gap"] is r["winner"] is None


def test_strict_thresholds_and_missing_windows():
    t, e, prior, x = sample()
    seats = x["seats"]
    h = x["orders"]["O"]
    assert not decide([dict(s, after=s["before"]) for s in seats], h, [])["trigger"]
    assert not decide([dict(s, rise=0) for s in seats], h, [])["trigger"]
    with pytest.raises(ValueError):
        decide(seats[::-1], h, [])
    seats[0].update(valid=False, rise=None, before=None, after=None)
    z = decide(seats, h, [])
    assert not z["ready"] and z["orders"]["L"] == h and z["seats"][0]["place"] is None
    assert not sample(e.t + 4)[3]["ready"]
    with pytest.raises(ValueError):
        freeze(t, e, dict(prior, review="bad"), 280)


@pytest.mark.parametrize("case,delta", [("standard", 0), ("adverse", 0), ("double", 0), ("lag_all", 1), ("delay", 0)])
def test_sale_settles_before_replacement_and_expiry_stays_fixed(case, delta):
    t, e, _, x = sample()
    stats, j = relay.run(t, e.t + 1, 280, [e], set(), {e.key: x}, "D", case, trace=True)
    assert stats["buys"] == stats["sells"] == 4
    assert [r["day"] for r in j.trades] == [
        t.stamp(e.t + k) for k in ([1 + delta] * 3 + [6 + delta, 7 + delta] + [21] * 3)
    ]
    moves = switches([x], j.holdings, j.trades, j.issues, [v["day"] for v in j.daily], delta)
    assert moves[0]["status"] == "filled" and moves[0]["funding"] >= moves[0]["paid"] > 0
    assert all(v["cash"] >= 0 and v["available"] >= 0 for v in j.daily)
    day = e.t + 6 + int(case in ("delay", "lag_all"))
    _, fresh = relay.run(t, e.t + 1, 280, [e], set(), {e.key: x}, "H", case, trace=True)
    assert fresh.trades[0]["day"] == t.stamp(day)
    assert fresh.trades[-1]["day"] == t.stamp(e.t + 21)


@pytest.mark.parametrize("missing,code,status", [(1, 0, "no_position"), (6, 0, "sell_no_open"), (7, 5, "buy_no_open")])
def test_no_phantom_funding_or_replacement_retry(missing, code, status):
    t, e, _, x = sample()
    t.cache[e.t + missing, CODES[code]] = None
    _, j = relay.run(t, e.t + 1, 280, [e], set(), {e.key: x}, "D", "standard", trace=True)
    moves = switches([x], j.holdings, j.trades, j.issues, [v["day"] for v in j.daily], 0)
    assert moves[0]["status"] == status and moves[0]["paid"] is None
    assert not any(r["code"] == CODES[5] for r in j.trades)
    if missing == 6:
        assert j.holdings[0]["through"] == t.stamp(e.t + 21)


def test_endpoints_and_random_masks():
    t, e, _, x = sample()
    assert score(t, e, e.t + 11, x)["gap"] is None
    _, j = relay.run(t, e.t + 1, e.t + 6, [e], set(), {e.key: x}, "D", "standard", trace=True)
    assert switches([x], j.holdings, j.trades, j.issues, [v["day"] for v in j.daily], 0)[0]["status"] == "censored_bid"
    for invalid in [{}, {e.key: ()}, {e.key: (CODES[1],)}, {e.key: (CODES[4], CODES[5])}]:
        with pytest.raises(ValueError):
            relay.run(t, e.t + 1, 280, [e], set(), {e.key: x}, "H", "standard", null=invalid)
    z = compare([], ["2024-0" + str(i) for i in range(1, 7)])
    assert z["sparse"] and not z["defined"] and z["gap"] is z["high"] is z["roles"][0]["mean"] is None


def test_multiple_replacements_use_disjoint_sale_proceeds():
    t, e, _, x = sample()
    for k, s in enumerate(x["seats"]):
        s["after"] = s["before"] * (0.5 if k < 3 else 1.5 if k < 6 else 1)
    x.update(decide(x["seats"], x["orders"]["O"], []))
    assert len(x["pairs"]) == 3
    assert [p["out"] for p in x["pairs"]] == CODES[:3]
    assert [p["into"] for p in x["pairs"]] == CODES[3:6][::-1]
    t.cache[e.t + 7, CODES[4]] = None
    _, j = relay.run(t, e.t + 1, 280, [e], set(), {e.key: x}, "D", "standard", trace=True)
    detail = switches([x], j.holdings, j.trades, j.issues, [r["day"] for r in j.daily], 0)
    assert [r["status"] for r in detail] == ["filled", "buy_no_open", "filled"]
    assert all((r["paid"] or 0) <= r["funding"] for r in detail)
    assert len([s for s in j.trades if s["day"] == t.stamp(e.t + 21)]) == 2


def test_insufficient_group_coverage_and_turnover_normalization():
    _, _, _, x = sample()
    seats = x["seats"]
    for z in seats:
        z["after"] = 2 * z["before"]
    assert not decide(seats, x["orders"]["O"], [])["trigger"]
    for z in seats[-3:]:
        z.update(valid=False, before=None, after=None, rise=None)
    result = decide(seats, x["orders"]["O"], [])
    assert result["needed"] == 10 and result["valid"] == 9 and not result["ready"]


def test_six_generations_of_cash_and_rejected_corruption(tmp_path, monkeypatch):
    for module, key, n in (
        (inference, "RANDOM_BOOKS", 7),
        (inference, "DRAWS", 110),
        (prior_portfolio, "RANDOM_PATHS", 7),
        (prior_diagnostics, "DRAWS", 110),
        (portfolio, "RANDOM_PATHS", 7),
        (restart, "RANDOM_PATHS", 7),
        (precursor, "RANDOM_PATHS", 7),
        (relay, "RANDOM_PATHS", 7),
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
        (b["events"][0], "swaps", 30),
        (b["cases"]["standard"], "switches", [{}]),
        (b["events"][0]["seats"][0], "post", 100),
        (b["test"]["roles"][0], "count", -1),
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
    argv = ["relay"]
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
