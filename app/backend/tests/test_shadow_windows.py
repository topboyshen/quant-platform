"""Calendar evidence and collector capacity belong to the affected shadow samples."""

import datetime as dt

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session
from test_m12_shadow import BENCHMARK, CODE, DAY, SESSIONS, FakeFetcher, bar, business_days
from test_shadow_outcome_integrity import record

import qp.api.main  # noqa: F401
from qp.api.signals import shadow_samples
from qp.market.kline import KlineFetcher
from qp.models.market import TradingDay
from qp.models.signals import EodRun, ShadowOutcome, ShadowSignal, TargetDecision
from qp.signals import eod, shadow


@pytest.fixture
def db(engine, monkeypatch):
    with Session(engine) as session:
        # Roll back the synthetic decisions, calendar and outcomes after each test.
        session.execute(delete(ShadowSignal))
        session.execute(delete(EodRun))
        session.execute(delete(TradingDay).where(TradingDay.origin == "qp"))
        for day in [DAY, *SESSIONS]:
            session.add(TradingDay(origin="qp", date=day, is_open=True, source="test"))
        session.flush()
        _close(monkeypatch, SESSIONS[-1])
        yield session


def _close(monkeypatch, day):
    now = dt.datetime.combine(day, dt.time(16, 15), eod.CST)
    monkeypatch.setattr(shadow, "now_cst", lambda: now)
    monkeypatch.setattr(eod, "now_cst", lambda: now)


@pytest.mark.parametrize("previously_settled", [True, False])
def test_calendar_gap_between_disjoint_holding_windows_does_not_fail_collection(db, monkeypatch, previously_settled):
    feed = FakeFetcher()
    record(db)
    if previously_settled:
        assert shadow.collect(db, as_of=SESSIONS[-1], fetcher=feed)["inserted"] == 5

    # One absent weekday after the first sample's 20th session, before the second decision.
    _, recent, due = business_days(SESSIONS[-1] + dt.timedelta(days=1), 3)
    _close(monkeypatch, due)
    for day in (recent, due):
        db.add(TradingDay(origin="qp", date=day, is_open=True, source="test"))
        for code, price in ((CODE, 9.8), (BENCHMARK, 100.0)):
            feed.bars[code].append(bar(day, open_=price, close=price))
    record(db, recent)
    first = shadow.collect(db, as_of=due, fetcher=feed)
    retry = shadow.collect(db, as_of=due, fetcher=feed)
    assert first["inserted"] == (1 if previously_settled else 6)
    assert retry["inserted"] == 0
    for result in (first, retry):
        assert result["ok"] and not result["failed"]
        coverage = result["coverage"]
        assert coverage["calendar"] == "ready"
        assert (coverage["expected"], coverage["recorded"], coverage["missing"]) == (6, 6, 0)


def test_calendar_gap_in_older_window_does_not_change_other_rows_across_pages(db, monkeypatch):
    feed = FakeFetcher()
    old = record(db)
    new = record(db, SESSIONS[4], reference=feed.bars[CODE][5].close)
    db.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.date == SESSIONS[2]))
    _close(monkeypatch, SESSIONS[7])

    def page(limit, offset=0):
        rows = shadow_samples(db=db, limit=limit, offset=offset)["rows"]
        return {row["id"]: row["missing_horizons"] for row in rows}

    assert page(1) == {new: [1, 3]}
    assert page(1, 1) == {old: None}
    assert page(2) == {new: [1, 3], old: None}

    # Overall coverage stays unknown, but the two independently proven exits are still collectible.
    result = shadow.collect(db, as_of=SESSIONS[7], fetcher=feed)
    assert not result["ok"] and result["coverage"]["missing"] is None
    assert result["inserted"] == 2 and page(2) == {new: [], old: None}
    assert set(db.execute(select(ShadowOutcome.shadow_id, ShadowOutcome.horizon_sessions))) == {(new, 1), (new, 3)}


@pytest.mark.parametrize("old_count", [500, 5001])
def test_expired_history_does_not_consume_the_entire_scheduled_budget(db, monkeypatch, old_count):
    # Fill the run budget and also exercise the former 5,000-candidate scan boundary.
    if old_count > 5000:
        # Reproduce stale planner statistics immediately after an empty table is backfilled.
        record(db)
        db.execute(delete(ShadowSignal))
        db.execute(delete(EodRun))
        db.execute(text("ANALYZE signals.shadow_signal, signals.target_decision, signals.eod_run"))
        db.execute(text("SET LOCAL statement_timeout = '20s'"))
    batches = (old_count + 39) // 40
    days = business_days(DAY, batches + 450)
    _close(monkeypatch, days[-1])
    for day in days[len(SESSIONS) + 1 :]:
        db.add(TradingDay(origin="qp", date=day, is_open=True, source="test"))
    for i, day in enumerate(days[:batches]):
        count = min(40, old_count - i * 40)
        started = dt.datetime.combine(day, dt.time(15, 30), eod.CST)
        run = EodRun(
            decision_date=day,
            status="success",
            decision_outcome="blocked",
            target_count=count,
            evaluated_count=count,
            signal_count=count,
            blocked_signal_count=count,
            started_at=started,
            finished_at=started + dt.timedelta(seconds=30),
        )
        db.add(run)
        db.flush()
        db.add_all(
            TargetDecision(
                run_id=run.run_id,
                decision_date=day,
                code=str(600000 + index),
                data_status="ok",
                decision_state="blocked",
                risk_action="blocked",
                reason_code="macro_risk_blocked",
                raw_trigger_count=1,
                reference_close=9.8,
            )
            for index in range(count)
        )
    db.flush()
    assert shadow.record(db)["inserted"] == old_count
    recent = record(db, days[-2])
    quotes = [bar(day, open_=9.8, close=9.8) for day in days[-420:]]
    feed = KlineFetcher(sources=[("synthetic", lambda code, days: quotes)], wait_seconds=0)
    first = shadow.collect(db, as_of=days[-1], fetcher=feed)
    retry = shadow.collect(db, as_of=days[-1], fetcher=feed)
    for result in (first, retry):
        assert 0 < result["checked"] <= 500
        assert not result["ok"]  # Old evidence must remain visible as missing.
    assert (first["inserted"], retry["inserted"]) == (1, 0)
    assert retry["coverage"]["missing"] == old_count * len(shadow.HORIZONS)
    row = db.scalars(select(ShadowOutcome)).one()
    assert (row.shadow_id, row.horizon_sessions, row.fill_status) == (recent, 1, "filled")


def test_unresolved_backlog_rotates_across_trading_sessions(db):
    old = {record(db, day) for day in (DAY, *SESSIONS[:2])}
    more = business_days(SESSIONS[-1] + dt.timedelta(days=1), 6)
    for day in more:
        db.add(TradingDay(origin="qp", date=day, is_open=True, source="test"))
    db.flush()

    # Simulate three persistent failures after every holding period has matured.
    # An unchanged oldest-first queue would retry one ID forever.
    seen = set()
    for day in more[-3:]:
        _, (row,) = shadow._pending(db, as_of=day, limit=1)
        seen.add(row.id)
    assert seen == old
