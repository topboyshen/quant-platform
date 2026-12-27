"""Only synthetic history. A row dated tomorrow cannot qualify today's signal."""

from __future__ import annotations

import datetime as dt
from dataclasses import replace

import pytest

from qp.research.personal.market import Bar, Date, Market
from qp.research.personal.report import Row
from qp.research.trend.account import BOOKS, Ledger
from qp.research.trend.signals import BENCH, Tape, digest, observe

CODES = [str(510300 + i) for i in range(10)]
CLASSES = dict.fromkeys(CODES, "broad")


def fixture() -> Market:
    months = {f"2024-{i:02d}": [Date(2024, i, d) for d in range(1, 21)] for i in range(1, 13)}
    sessions = [d for b in months.values() for d in b] + [Date(2025, 1, 2)]
    dates = [sessions[0] - dt.timedelta(days=n) for n in range(252, 0, -1)] + sessions
    bars = {}
    for i, d in enumerate(dates):
        p = 2 + i / 500 if i < 259 else 1 + i / 1000 if i < 270 else 3 + i / 500
        bars[d] = {c: Bar(p, p, p, p, 1e7, 1e7) for c in CODES}
    return Market("a" * 64, dict(zip(CODES, CODES, strict=True)), sessions, bars, {}, {}, months)


def test_confirm_switch_and_budget_are_independent_of_tomorrows_quote():
    market = fixture()
    t = Tape(market, CLASSES)
    ds = t.market.sessions
    assert t.before[ds[0]].confirmed == 1
    assert t.before[ds[8]].confirmed == 1 and t.before[ds[8]].raw == 0
    assert t.before[ds[9]].confirmed == 0
    assert t.before[ds[20]].confirmed == 1
    for ob in t.observations:
        assert ob.evidence["seal"] == digest({k: v for k, v in ob.evidence.items() if k != "seal"})
    market.bars[ds[9]].clear()
    changed = Tape(market, CLASSES)
    assert changed.plans(ds)[ds[9]] == t.plans(ds)[ds[9]]
    assert changed.before[ds[10]].raw is None
    assert changed.before[ds[10]].confirmed == 0
    assert changed.before[ds[11]].raw is None
    with pytest.raises(ValueError):
        changed.plans([ds[0], ds[3]])


def test_dedup_after_liquidity_and_strict_thresholds():
    market = fixture()
    days = sorted(market.bars)[:251]
    indices = {c: c for c in CODES}
    indices[CODES[1]] = BENCH
    for d in days:
        for c in CODES[:5]:
            market.bars[d][c] = Bar(2, 2, 2, 2, 1e7, 1e7)
    sig, rows = observe(days, market.bars, indices, None, set())
    assert rows[1]["status"] == "duplicate_index"
    assert sig.evidence["direction"] is False and sig.raw == 0.5
    for d in days:
        market.bars[d][CODES[-1]] = Bar(2, 2, 2, 2, 1e7, 5e6)
        market.bars[d][CODES[1]] = Bar(2, 2, 2, 2, 1e7, 2e7)
    sig, rows = observe(days, market.bars, indices, None, set())
    assert BENCH not in sig.ranked and rows[-1]["status"] == "eligible" and sig.raw == 0
    for d in days:
        market.bars[d][CODES[-1]] = Bar(2, 2, 2, 2, 1e7, 4999999)
    sig, rows = observe(days, market.bars, indices, None, set())
    assert rows[-1]["status"] == "liquidity" and sig.evidence["up"] == 4 and sig.raw == 0
    del market.bars[days[-1]][CODES[2]]
    sig, rows = observe(days, market.bars, indices, None, set())
    assert sig.raw is None and "too_few" in sig.evidence["reasons"]


def test_accounts_restore_only_after_confirmation_and_retry_a_locked_exit():
    market = fixture()
    ds = market.sessions
    c = CODES[-1]
    market.bars[ds[9]][c] = replace(market.bars[ds[9]][c], locked=True)
    tape = Tape(market, CLASSES)
    plans = tape.plans(ds)
    b = {k: Ledger(tape, plans, k, "standard", track=True) for k in BOOKS}
    for book in b.values():
        for block in list(tape.market.complete_months.values())[:2]:
            book.run_month(block, {})
    t = b["T"].daily
    assert t[9]["ceilings"] == {c: 0} and t[9]["positions"].keys() == {c}
    assert not t[10]["positions"] and t[10]["sells"] > 0
    assert t[19]["invested"] == 0 and t[20]["buys"] > 0
    assert b["M"].daily[0]["positions"] == t[0]["positions"]
    assert b["K"].daily[0]["exposure"] == pytest.approx(0.5, abs=0.01)
    assert len(b["L"].checks) == 2
    late = Ledger(tape, plans, "T", "late", track=True)
    partial = Ledger(tape, plans, "T", "partial", track=True)
    for book in (late, partial):
        book.run_month(ds[:20], {})
    assert late.daily[0]["exposure"] == 0 and late.daily[1]["buys"] > 0
    assert partial.daily[0]["buys"] < t[0]["buys"]
    assert partial.daily[10]["ceilings"] and partial.shortfalls


def test_same_cash_episode_closes_when_full_participation_returns():
    from qp.research.trend.attribution import episodes, timing

    tape = Tape(fixture(), CLASSES)
    ds = tape.market.sessions
    plans = tape.plans(ds)
    books = [Ledger(tape, plans, k, "standard", track=True) for k in ("T", "M")]
    for b in books:
        for block in list(tape.market.complete_months.values())[:2]:
            b.run_month(block, {})
    a, b = books
    spans, records = episodes(a, tape)
    assert len(spans) == 1
    span = spans[0]
    assert span["weak"] == str(ds[7]) and span["confirm"] == str(ds[8]) and span["sold"] == str(ds[9])
    assert span["bought"] == str(ds[20]) and span["entry_lag"] == span["exit_lag"] == 2
    assert span["opening"] == pytest.approx(a.daily[8]["nav"])
    assert span["net"] == pytest.approx(a.daily[20]["nav"] - b.daily[20]["nav"])
    assert span["missed_up"] > 0 and len(records) == 12
    explain, _ = timing(tape, plans, a, b)
    assert explain["net"] == pytest.approx(
        explain["timing"]
        + explain["less_risk"]
        + explain["residual"]
        - explain["commission"]
        - explain["slippage"]
        + explain["rounding"]
    )
    a.daily = a.daily[:19]
    assert not episodes(a, tape)[0][0]["closed"]


def test_fixed_replay_accounting_is_deterministic_and_rejects_overwrites(tmp_path, monkeypatch):
    import gzip
    import json

    from qp.research.trend import economics
    from qp.research.trend.__main__ import verify, write_report
    from qp.research.trend.study import TABLES, build

    monkeypatch.setattr(economics, "DRAWS", 80)
    t = Tape(fixture(), CLASSES)
    study = build(t, {"point_in_time": False})
    assert study.report["forward_trials_added"] == 0
    assert not study.report["promotion_allowed"] and study.report["actual_net"] is None
    assert len(study.tables["daily"]) == len(t.market.sessions) * 5 * 5
    assert all(len(c["windows"]) == 1 for c in study.report["cases"].values())
    assert study.report["cases"]["standard"]["external"]["status"] == "unknown"
    assert study.report["cases"]["double"]["economics"]["dropped_tail"] == 1
    p = tmp_path / "results"
    f = write_report(study, p)
    assert {v.stem for v in p.glob("*.csv")} == set(TABLES)
    assert json.loads(gzip.decompress((p / f).read_bytes()))["format"] == "qp.trend.v1"
    other = tmp_path / "second"
    assert write_report(study, other) == f
    assert (other / "SHA256SUMS").read_bytes() == (p / "SHA256SUMS").read_bytes()
    with pytest.raises(FileExistsError):
        write_report(study, p)
    study.tables["daily"][4]["cash"] += 1
    with pytest.raises(ValueError, match="receipt"):
        verify(study)
    study.tables["decisions"][0]["base"] = 3
    with pytest.raises(ValueError, match="chain"):
        verify(study)


def test_rejects_late_membership_future_changes_unresolved_termination_and_duplicate_snapshot(tmp_path):
    from hashlib import sha256

    from qp.research.personal.report import encoded
    from qp.research.trend.roster import archive, check

    day = Date(2024, 1, 5)
    visible = "2024-01-05T14:00:00+08:00"
    member = {
        "code": BENCH,
        "category": "broad",
        "index": "X",
        "effective": "2024-01-05",
        "visible": visible,
        "status": "active",
        "domestic_equity": True,
        "leveraged": False,
        "source_sha256": "a" * 64,
        "disposition_sha256": None,
    }
    row = {"as_of": str(day), "published": visible, "received": visible, "complete": True, "members": [member]}
    data = encoded(row)
    pin = sha256(data).hexdigest()
    assert check(data, pin, day)["active_indices"] == {BENCH: "X"}
    for changes in (
        {"received": "2024-01-05T15:00:01+08:00"},
        {"complete": False},
        {"published": "2024-01-06"},
        {"members": [member, member]},
        {"members": [{**member, "effective": "2024-01-06"}]},
        {"members": [{**member, "status": "terminated"}]},
        {"members": [{**member, "leveraged": True}]},
    ):
        bad = encoded({**row, **changes})
        with pytest.raises(ValueError):
            check(bad, sha256(bad).hexdigest(), day)
    with pytest.raises(ValueError):
        check(data, "f" * 64, day)
    p = tmp_path / "snapshot"
    p.write_bytes(data)
    archive(p, pin, day, tmp_path / "evidence")
    with pytest.raises(FileExistsError):
        archive(p, pin, day, tmp_path / "evidence")


def test_gap_unknown_suspension_forced_exit_and_no_interim_replacement():
    market = fixture()
    ds = market.sessions
    c = CODES[-1]
    market.bars[ds[2]][c] = replace(market.bars[ds[2]][c], volume=0)
    del market.bars[ds[3]][c]
    tape = Tape(market, CLASSES)
    b = Ledger(tape, tape.plans(ds), "M", "standard", track=True)
    m = b.run_month(ds[:20], {})
    assert any(i["kind"] == "stale_close" for i in m["issues"])
    assert b.daily[3]["ceilings"] == {c: 0} and b.daily[3]["unfilled_value"] > 0
    assert b.daily[4]["decision"] is None and c not in b.daily[4]["positions"]
    assert len(b.daily[6]["basket"]) == 7 and b.daily[6]["target"] == pytest.approx(7 / 8)
    assert all(r["buys"] == 0 for r in b.daily[1:])


def test_invalid_warmup_and_first_confirmation_delay():
    market = fixture()
    previous = sorted(market.bars)[251]
    for c in CODES:
        market.bars[previous][c] = Bar(0.5, 0.5, 0.5, 0.5, 1e7, 1e7)
    tape = Tape(market, CLASSES)
    assert tape.market.sessions[0] == market.sessions[2]
    assert "2024-01" not in tape.market.complete_months
    del market.bars[sorted(market.bars)[0]]
    with pytest.raises(ValueError, match="misaligned"):
        Tape(market, CLASSES)


def test_equal_basket_base_and_cost_date_impact():
    from qp.research.trend.economics import periods, verdict

    dates = [{"day": str(d), "nav": 100 + d} for d in range(1, 42)]
    factors = periods(dates, dates, [{"through": "10", "complete": True}, {"through": "30", "complete": False}])
    assert len(factors) == 2 and factors[0][2] == pytest.approx(120 / 110) and factors[1][2] == 0
    cases: dict[str, Row] = {
        c: {"economics": {"spread": -1}, "stats": {"T": {"drawdown": 0.14}, "M": {"drawdown": 0.15}}}
        for c in ("standard", "double", "adverse")
    }
    assert verdict(cases)["status"] == "stop"
    cases["standard"]["economics"]["spread"] = 1
    cases["double"]["stats"]["T"]["drawdown"] = 0.16
    assert verdict(cases)["status"] == "pause"
    cases["double"]["stats"]["T"]["drawdown"] = 0.1
    assert verdict(cases)["status"] == "insufficient"


def test_expenses_and_price_errors_fail_closed(tmp_path, monkeypatch):
    import sys

    from qp.research.full_cost.expenses import FIELDS
    from qp.research.trend import __main__ as cli
    from qp.research.trend.study import build

    book = Tape(fixture(), CLASSES)
    path = tmp_path / "expenses.csv"
    path.write_text(",".join(FIELDS) + "\n" + "p,2024-01-01,data,active,outside,10,0,\n" * 2)
    with pytest.raises(ValueError, match="duplicate"):
        build(book, {"point_in_time": False}, expenses=path)
    path.write_text(",".join(FIELDS) + "\n" + "p,2024-01-01,commission,active,outside,10,0,\n")
    with pytest.raises(ValueError, match="already charged"):
        build(book, {"point_in_time": False}, expenses=path)
    with pytest.raises(ValueError):
        build(book, {"point_in_time": True})
    monkeypatch.setattr(
        sys,
        "argv",
        ["trend", "--dataset", str(tmp_path), "--manifest-sha256", "f" * 64, "--out", str(tmp_path / "report")],
    )
    assert cli.main() == 2 and not (tmp_path / "report").exists()


@pytest.mark.parametrize("stale_price", [False, True])
def test_delayed_first_buy_on_conversion_day_is_unpriced_even_with_an_old_mark(stale_price):
    from qp.research.personal.market import Action

    market = fixture()
    days = market.sessions
    code = CODES[-1]
    market.actions[days[1]] = [Action(code, "split_or_conversion", 2.0, "estimated")]
    tape = Tape(market, CLASSES)
    book = Ledger(tape, tape.plans(days), "T", "late", track=True)
    if stale_price:
        book.last[code] = 20.0
    month = book.run_month(days[:20], {})
    assert any(i.get("reason") == "conversion" and i["code"] == code for i in month["issues"])
    assert book.daily[1]["unpriced"] == 1 and code not in book.daily[1]["positions"]
    order = next(o for o in book.daily[1]["orders"] if o["code"] == code)
    assert order["requested"] is None and order["filled"] == 0
    assert not any(e["code"] == code for e in month["events"])


@pytest.mark.assets
def test_pinned_trend_protocol():
    import hashlib
    from pathlib import Path

    from qp.research.trend import PROTOCOL

    file = Path(__file__).resolve().parents[3] / "research/TREND.md"
    assert hashlib.sha256(file.read_bytes()).hexdigest() == PROTOCOL
