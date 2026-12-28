"""Synthetic openings and ledgers only."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_leaders import CODES, invented, tape_fixture
from test_rebound import sample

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
from qp.research.leaders.execution import charges
from qp.research.leaders.study import build as leaders
from qp.research.leaders.tape import Quote
from qp.research.patience import BOOKS, PROTOCOL
from qp.research.patience import portfolio as stop
from qp.research.patience.__main__ import main, write_report
from qp.research.patience.diagnostics import efficiency, verdict
from qp.research.patience.outcomes import detail, exclusions, red, score
from qp.research.patience.study import TABLES, build
from qp.research.patience.validation import verify, verify_fees
from qp.research.persistence import diagnostics as prior_diagnostics
from qp.research.persistence import portfolio as prior_portfolio
from qp.research.persistence.__main__ import write_report as write_parent
from qp.research.persistence.study import build as persistence
from qp.research.precursor import portfolio as precursor
from qp.research.precursor.__main__ import write_report as write_early
from qp.research.precursor.study import build as build_early
from qp.research.rebound import portfolio as rebound
from qp.research.rebound.__main__ import write_report as write_rebound
from qp.research.rebound.signals import confirm, freeze, openings
from qp.research.rebound.study import build as build_rebound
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
    assert sha(Path(__file__).resolve().parents[3] / "research" / "PATIENCE.md") == PROTOCOL
    assert stop.RANDOM_PATHS == 999 and diagnostics.DRAWS == 10000


@pytest.mark.parametrize(
    "book,case,offset",
    [
        ("R", "standard", 17),
        ("R", "delay", 18),
        ("R", "lag_all", 18),
        ("K", "standard", 21),
        ("L", "standard", 12),
        ("W", "delay", 17),
        ("X", "standard", 12),
        ("S", "standard", 17),
        ("A", "standard", 17),
        ("B", "standard", 21),
        ("U", "standard", 17),
        ("V", "lag_all", 18),
    ],
)
def test_order_times(book, case, offset):
    t, e, x, y = sample()
    state, log = stop.run(
        t,
        e.t + 1,
        300,
        [e],
        set(),
        {e.key: x},
        book,
        case,
        trace=True,
        later={e.key: y} if book in ("S", "A") else None,
    )
    assert state["buys"] == state["sells"] == 3
    assert log.trades[0]["day"] == t.stamp(e.t + 1 + int(case == "lag_all"))
    assert [v["day"] for v in log.trades[3:]] == [t.stamp(e.t + offset)] * 3
    verify_fees(log.trades, state, book, case)
    log.trades[0]["stamp"] += 0.01
    with pytest.raises(ValueError, match="cost"):
        verify_fees(log.trades, state, book, case)


@pytest.mark.parametrize("mode,expected", [("ok", "next"), ("blocked", "last"), ("empty", None)])
def test_no_auction_time_travel(mode, expected):
    t, e, x, _ = sample()
    stream = [e, invented(e.t + 16, key="same"), invented(e.t + 17, key="next"), invented(e.t + 19, key="last")]
    tickets = {s.key: freeze(t, s, "admitted", 300)[0] for s in stream}
    if mode == "blocked":
        t.cache[e.t + 17, CODES[0]] = None
    if mode == "empty":
        for code in CODES[:3]:
            t.cache[e.t + 1, code] = None
    for book in ("R", "W"):
        _, log = stop.run(t, e.t + 1, 300, stream, set(), tickets, book, "standard", trace=True)
        if book == "W" or expected is None:
            assert log.admitted == {e.key} and not log.saved
        else:
            assert log.admitted == {e.key, expected}
            assert log.saved[e.key] == (3 if mode == "ok" else 1)
            assert log.released[e.key] == t.stamp(e.t + (18 if mode == "ok" else 20))


def test_missing_or_nonnegative_is_not_a_loss():
    t, e, x, y = sample(gap=4)
    assert not x["eligible"]
    assert stop.first_order("R", x, 5) is None
    assert stop.first_order("U", x, 5) == 17
    assert red(y) is None
    assert red({"curve": [0.0] * 16}) is False
    assert red({"curve": [0.0] * 15 + [-1e-11]}) is True
    with pytest.raises(ValueError):
        red({"curve": [0.0] * 17})


def test_repair_timing_and_gap():
    t, e, x, y = sample()
    dates = [t.stamp(e.t + i) for i in range(1, 22)]
    for j, kind in ((15, "pre"), (16, "open"), (17, "late"), (None, "never")):
        for i in range(11, 21):
            for code in CODES[:3]:
                t.cache[e.t + i + 1, code] = Quote(10000, 10000, 100 if i == j else 90)
        y = confirm(t, e, x, 300)
        row = score(x, y, openings(t, e, 300, 21), dates)
        assert row["clock"] == kind
        assert (1 + row["waiting"]) * (1 + row["after"]) == pytest.approx(1 + row["tail"])
    t.cache[e.t + 15, CODES[0]] = None
    y = confirm(t, e, x, 300)
    row = score(x, y, openings(t, e, 300, 21), dates)
    assert row["clock"] == "unknown" and row["red"] is None
    months = [dates[0][:7], "2040-01", "2040-02", "2040-03"]
    stats = detail([row], months)
    assert stats["profile"][0]["unrecovered"] == 1 and stats["profile"][-1]["unknown"] == 1
    assert stats["sparse"]
    assert detail([], months)["after_interval"]["low"] is None


def test_deadlines_do_not_read_second_round_or_expire_late():
    t, e, x, y = sample()
    args = (t, e.t + 1, 300, [e], set(), {e.key: x})
    for book in ("W", "R"):
        for extra in range(10):
            _, log = stop.run(*args, book, "lag_all", extra=extra, trace=True)
            assert log.trades[-1]["day"] == t.stamp(e.t + min(21, 13 + extra))
    for bad in (
        dict(extra=-1),
        dict(extra=10),
        dict(later={e.key: y}),
        dict(null=set()),
        dict(omit="other"),
        dict(null={e.key}, omit=e.key),
    ):
        with pytest.raises(ValueError):
            stop.run(*args, "R", "standard", **bad)
    x["asof"] = t.stamp(e.t + 10)
    with pytest.raises(ValueError, match="shifted"):
        stop.run(*args, "R", "standard")


def test_merged_group_and_zero_capital():
    assert ("exclude_group", "09+32", {"a"}) in exclusions([dict(entry="2000-01-01", event="a", group="09+32")])
    assert efficiency([]) == dict(capital_days=0, efficiency=None)
    assert efficiency([dict(prior=10000, post=0, net=-5)]) == dict(capital_days=5000, efficiency=-10)


def test_commission_floor_stamp_and_transfer_boundaries():
    assert charges("2022-04-28", True, False, 1000000, False, False).transfer == 20
    assert charges("2022-04-29", True, False, 1000000, False, False).transfer == 10
    assert charges("2023-08-27", True, True, 1000000, False, False).stamp == 1000
    assert charges("2023-08-28", True, True, 1000000, False, False).stamp == 500
    assert charges("2023-08-28", True, False, 1000000, False, False).stamp == 0
    assert charges("2024-01-02", True, False, 1000000, False, False).commission == 500
    assert charges("2024-01-02", True, False, 1000000, True, False).commission == 1000
    assert charges("2024-01-02", True, False, 1000000, False, True).slippage == 2000


@pytest.mark.parametrize(
    "profit,spread,matched,stopped", [(0, 1, 1, True), (1, 0, 1, True), (1, 1, 0, True), (1, 1, 1, False)]
)
def test_gates_never_authorize(profit, spread, matched, stopped):
    stats = {k: dict(profit=profit if k == "R" else 0, drawdown=0.1) for k in BOOKS}
    z = dict(
        stats=stats,
        capacity=dict(exit=0, wait=0, late=0, reuse=0),
        economics=dict(spread=spread),
        equal=dict(K=dict(matched=matched)),
    )
    v = verdict(z, dict(sparse=True), dict(median=0))
    assert v["stop"] is stopped and not v["promotion_allowed"]
    assert v["status"] == ("stop" if stopped else "insufficient")


def rebound_fixture(tmp_path, monkeypatch):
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
        (stop, "RANDOM_PATHS", 7),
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
    rebound_dir = tmp_path / "rebound"
    parent = rebound_dir / write_rebound(
        build_rebound(tape, {}, root, parent, sha(parent), sha(sdir / "trades.csv")), rebound_dir, True
    )
    return tape, root, parent, pin


def test_ten_generations_of_cash_and_rejected_corruption(tmp_path, monkeypatch):
    tape, root, parent, pin = rebound_fixture(tmp_path, monkeypatch)
    sdir = parent.parent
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
        (b["cases"]["standard"]["capacity"], "total", 555),
        (b["grid"][2], "profit", 100),
        (b["grid"][5], "capital_days", -1),
        (b["omissions"][0], "spread", 8),
        (s.tables["locked"][0], "matched", 300),
        (s.tables["costs"][0], "edge", 555),
        (s.tables["monthly"][0], "opening", 100),
        (s.tables["trades"][0], "commission", 0),
        (b["cases"]["standard"]["attribution"][0], "wait", -1),
        (b["test"]["profile"][0], "known", -1),
        (b["test"], "wait", 200),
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
    argv = ["patience"]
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
