"""Synthetic joint projection through the real calendar, database and private journal."""

from __future__ import annotations

import json
from decimal import Decimal as D

import pytest
from sqlalchemy import delete, select
from test_ledger_source import _close
from test_signal_data_quality import DAY, ENTRY, EXIT, ONE, _at
from test_signal_data_quality import db as db

from qp.collect.qlib_incremental import checksum
from qp.models.market import TradingDay
from qp.models.signals import RiskSnapshot, RotationShadowBar
from qp.signals import stock_journal, stock_source
from qp.signals.sector_strength import BENCH, NAMES
from qp.signals.valuation import account_inputs, value_account

DAYS = [d for n in range(-110, 29) if (d := DAY + n * ONE).weekday() < 5]
START = DAYS.index(DAY)
SECTOR = "512800"
CODE = "600001"


def _bar(opening, close, previous):
    return dict(
        status="ok",
        open=opening,
        close=close,
        previous=previous,
        factor=1.0,
        previous_factor=1.0,
        adjusted=close / 1000,
        previous_adjusted=previous / 1000,
    )


def _page(i, last):
    day = DAYS[i]
    groups = []
    for sector in NAMES:
        picks = (
            [dict(code=f"60000{j}", name=f"样本{j}", early=0.20 - j / 100, late=0.01) for j in (1, 2, 3)]
            if sector == SECTOR
            else []
        )
        groups.append(
            dict(code=sector, n=10, members=10, above=7, eligible=10 if picks else 0, breadth=0.7, picks=picks)
        )
    panel = dict(
        version=1, day=str(day), revision="a" * 32, published=str(DAYS[i - 6]), snapshot=str(DAYS[i - 5]), groups=groups
    )
    return dict(
        version=1,
        day=str(day),
        previous_day=str(DAYS[i - 1]),
        weight_ceiling=str(DAYS[i - 5]),
        at=_at(day, 23).isoformat(),
        revision=panel["revision"],
        panel=panel if day == DAY else None,
        prior=checksum(last) if last else None,
        bars={CODE: _bar(10_000, 11_000 if day == EXIT else 10_000, 10_000)},
    )


def _write(directory, name, data):
    f = directory / name
    f.write_text(data)
    f.chmod(0o640)


def _tape(directory, through, change=None):
    last = None
    for i in range(START, DAYS.index(through) + 1):
        page = _page(i, last)
        if change:
            change(DAYS[i], page)
        _write(directory, f"stock-{DAYS[i]}.json", json.dumps(page))
        last = page
    _write(directory, stock_journal.HEAD, checksum(last))


@pytest.fixture
def series(db, monkeypatch, tmp_path):
    _write(tmp_path, stock_journal.HEAD, "0" * 64)
    monkeypatch.setattr(stock_source, "read_journal", lambda now: stock_journal.read_journal(now, tmp_path))
    run = _close(db, state="no_trigger")
    risk = db.scalar(select(RiskSnapshot).where(RiskSnapshot.run_id == run.run_id))
    risk.values = dict(vix=15, us_10y=4, crude_oil=60)
    db.execute(delete(RotationShadowBar))
    for d in DAYS[: START + 1]:
        if d < DAY - 10 * ONE:
            db.add(TradingDay(origin="qp", date=d, is_open=True, source="fixture"))
        for code in [*NAMES, BENCH]:
            price = 103 if code == SECTOR and d >= DAY - 4 * ONE else 100
            db.add(
                RotationShadowBar(
                    trade_date=d,
                    code=code,
                    open=price,
                    close=price,
                    high=price,
                    low=price,
                    volume=10,
                    updated_at=_at(d),
                )
            )
    db.flush()
    return risk


def test_prospective_only_first_pick_and_opening_holdback(db, series, tmp_path):
    before, window = account_inputs(db, _at(DAY, 18))
    assert value_account(before, window, now=_at(DAY, 18))["refresh_at"] == _at(DAY, 23).replace(minute=26).isoformat()
    assert before["stock_feed"]["state"] == "waiting" and before["rows"] == []
    assert account_inputs(db, _at(ENTRY, 8))[0]["stock_feed"]["state"] == "unavailable"
    _tape(tmp_path, DAY)
    plan = account_inputs(db, _at(ENTRY, 9))[0]
    assert plan["stock_feed"]["state"] == "ready"
    (row,) = plan["rows"]
    assert (row["code"], row["sector"], row["rank"], row["entry_date"], row["expected_exit"]) == (
        CODE,
        SECTOR,
        1,
        ENTRY,
        EXIT,
    )
    assert row["planned"] == 30_000 and plan["account"]["cash"] == 300_000
    open_ledger, window = account_inputs(db, _at(ENTRY, 10))
    assert open_ledger["account"]["cash"] == 270000 and open_ledger["account"]["reserved"] == 30000
    assert value_account(open_ledger, window, now=_at(ENTRY, 10))["equity"] is None
    _tape(tmp_path, ENTRY)
    now = _at(ENTRY, 23)
    ledger, window = account_inputs(db, now)
    assert ledger["account"]["open_cost"] == D("29037.99")
    assert ledger["account"]["cash"] == D("270962.01")
    mark = value_account(ledger, window, now=now)
    assert mark["equity"] == D("299962.01") and mark["liquidation_pnl"] == D("-90.48")
    assert mark["positions"][0]["remaining"] == 19 and mark["positions"][0]["price"] == 10


def test_day_twenty_settles_once_even_when_new_rankings_unavailable(db, series, tmp_path):
    _tape(tmp_path, EXIT)
    now = _at(EXIT, 23)
    ledger, window = account_inputs(db, now)
    (row,) = ledger["rows"]
    assert row["state"] == "settled" and row["exit_date"] == EXIT and row["sell"]["stamp"] == D("15.95")
    assert ledger["account"]["cash"] == D("302804.27")
    assert ledger["account"]["complete"] and ledger["account"]["stock_used"] == 0
    assert ledger["account"]["excess"] is None
    mark = value_account(ledger, window, now=now)
    assert len(mark["series"]) == 20 and mark["maximum"]["amount"] == D("37.99")
    assert mark["equity"] == D("302804.27") == mark["series"][-1]["equity"]
    assert ledger == account_inputs(db, now)[0]


@pytest.mark.parametrize(
    "failure", ["late_bar", "risk", "macro", "growth", "mismatch", "no_rank", "missing_day", "volume", "no_strength"]
)
def test_only_visible_consistent_inputs_can_nominate(db, series, tmp_path, failure):
    def change(day, page):
        if failure == "growth":
            next(g for g in page["panel"]["groups"] if g["code"] == SECTOR)["picks"][0]["name"] = "样本科技"
        if failure == "mismatch":
            page["previous_day"] = str(DAY - 2 * ONE)
        if failure == "no_rank":
            page.update(panel=None, bars={})

    _tape(tmp_path, DAY, change)
    bar = db.get(RotationShadowBar, (SECTOR, DAY))
    if failure == "late_bar":
        bar.updated_at = _at(ENTRY)
    if failure == "risk":
        series.level = "critical"
    if failure == "macro":
        series.values = {}
    if failure == "growth":
        series.level = "growth_blocked"
    if failure == "missing_day":
        db.execute(delete(TradingDay).where(TradingDay.date == DAY - ONE))
    if failure == "volume":
        bar.volume = 0
    if failure == "no_strength":
        bar.close = 100
    db.flush()
    ledger, _ = account_inputs(db, _at(ENTRY, 10))
    assert not ledger["rows"] and ledger["account"]["cash"] == 300_000
    assert ledger["stock_feed"]["state"] == (
        "blocked" if failure in ("risk", "macro", "growth") else "ready" if failure == "no_strength" else "unavailable"
    )


@pytest.mark.parametrize(
    ("problem", "state"),
    [
        ("up", "unfilled"),
        ("ex_entry", "unfilled"),
        ("ex", "holding"),
        ("down", "holding"),
        ("conflict", "unknown"),
        ("gap", "holding"),
    ],
)
def test_never_invent_a_fill_or_realize_an_unverified_sale(db, series, tmp_path, problem, state):
    def change(day, page):
        bar = page["bars"][CODE]
        if day == ENTRY and problem == "up":
            bar["open"] = 11_000
        if day == ENTRY and problem == "conflict":
            bar.update({k: None for k in bar})
            bar["status"] = "invalid"
        if day == EXIT and problem == "down":
            bar.update(close=9_000, adjusted=9.0)
        if problem in ("ex", "ex_entry"):
            action = ENTRY if problem == "ex_entry" else ENTRY + ONE
            if day >= action:
                bar.update(factor=1.1, adjusted=bar["close"] / 1000 * 1.1)
                if day == action:
                    bar.update(status="action")
                else:
                    bar.update(previous_factor=1.1, previous_adjusted=11.0)
        if day == ENTRY + ONE and problem == "gap":
            bar.update({k: None for k in bar})
            bar["status"] = "missing"

    _tape(tmp_path, EXIT, change)
    now = _at(EXIT, 23)
    ledger, window = account_inputs(db, now)
    (row,) = ledger["rows"]
    assert row["state"] == state and row["sell"] is None and row["net"] is None
    assert ledger["account"]["net"] == 0
    if problem in ("gap", "ex", "conflict"):
        assert value_account(ledger, window, now=now)["equity"] is None
    if problem == "down":
        assert value_account(ledger, window, now=now)["positions"][0]["alert"] == "blocked"


def test_corrupt_history_never_resets_to_an_etf_only_ledger(db, series, tmp_path):
    _tape(tmp_path, ENTRY)
    (tmp_path / f"stock-{ENTRY}.json").unlink()
    with pytest.raises(ValueError, match="head"):
        account_inputs(db, _at(ENTRY, 23))


def test_missing_historical_risk_never_gives_a_complete_equity(db, series, tmp_path):
    _tape(tmp_path, ENTRY)
    _close(db, day=ENTRY, state="no_trigger")
    db.delete(series)
    db.flush()
    now = _at(ENTRY, 23)
    ledger, window = account_inputs(db, now)
    assert not ledger["account"]["complete"] and ledger["coverage"]["invalid_sources"] == 1
    assert "历史" in ledger["stock_feed"]["message"]
    assert value_account(ledger, window, now=now)["equity"] is None


def test_uninitialized_or_reset_journal_is_not_an_empty_portfolio(db, series, tmp_path):
    (tmp_path / stock_journal.HEAD).unlink()
    with pytest.raises(ValueError, match="head"):
        account_inputs(db, _at(ENTRY, 23))


def test_short_calendar_keeps_funded_position_without_claiming_due_date(db, series, tmp_path):
    _tape(tmp_path, ENTRY)
    db.execute(delete(TradingDay).where(TradingDay.date >= EXIT))
    ledger, _ = account_inputs(db, _at(ENTRY, 23))
    (row,) = ledger["rows"]
    assert row["state"] == "holding" and row["expected_exit"] is None
    assert not ledger["account"]["complete"]


@pytest.mark.parametrize("revision", [DAY, DAY + 2 * ONE])
def test_release_tag_revision_is_valid_from_its_day(db, series, tmp_path, revision):
    def release_revision(day, page):
        if day == DAY:
            page["revision"] = str(revision)
            page["panel"]["revision"] = str(revision)

    _tape(tmp_path, DAY, release_revision)
    plan = account_inputs(db, _at(ENTRY, 9))[0]
    assert plan["stock_feed"]["state"] == "ready"
    (row,) = plan["rows"]
    assert (row["code"], row["attempt_id"]) == (CODE, f"stock:{revision}:{CODE}")


def test_release_tag_revision_cannot_precede_its_day(db, series, tmp_path):
    def wrong_day(day, page):
        if day == DAY:
            revision = str(day - ONE)
            page["revision"] = revision
            page["panel"]["revision"] = revision

    _tape(tmp_path, DAY, wrong_day)
    with pytest.raises(ValueError):
        account_inputs(db, _at(ENTRY, 9))
