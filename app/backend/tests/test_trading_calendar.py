"""Unified trading-calendar status semantics and fail-closed consumers."""

from __future__ import annotations

import datetime as dt

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from qp.jobs import signals
from qp.jobs.market import calendar_for_expectation
from qp.jobs.registry import JobContext
from qp.market.trading_calendar import (
    calendar_bounds,
    day_status,
    list_open_days,
    next_open_days,
    previous_open_day,
    weekday_gaps,
)
from qp.models.market import TradingDay
from qp.signals import repair, watchdog
from qp.signals.eod import previous_open_day as eod_previous_open_day
from qp.signals.eod import trading_day_status
from qp.signals.outcome_pending import calendar_coverage

CST = dt.timezone(dt.timedelta(hours=8))


def _seed(engine, origin: str, rows: list[tuple[dt.date, bool]]) -> None:
    with Session(engine) as session:
        session.execute(delete(TradingDay).where(TradingDay.origin == origin))
        session.add_all(
            TradingDay(origin=origin, date=day, is_open=is_open, source="calendar_test") for day, is_open in rows
        )
        session.commit()


def test_day_status_has_single_open_closed_unknown_contract(engine):
    origin = "calendar_test"
    _seed(
        engine,
        origin,
        [
            (dt.date(2026, 3, 2), True),  # Monday
            (dt.date(2026, 3, 3), False),  # explicit closure
            (dt.date(2026, 3, 5), True),  # Thursday; Wednesday 03-04 missing
        ],
    )
    try:
        with Session(engine) as session:
            opened = day_status(session, dt.date(2026, 3, 2), origin=origin)
            assert (opened.state, opened.source, opened.reason, opened.is_open, opened.is_known) == (
                "open",
                "calendar_test_calendar",
                None,
                True,
                True,
            )
            closed = day_status(session, dt.date(2026, 3, 3), origin=origin)
            assert (closed.state, closed.source, closed.is_open) == ("closed", "calendar_test_calendar", False)
            gap = day_status(session, dt.date(2026, 3, 4), origin=origin)
            assert (gap.state, gap.source, gap.reason, gap.is_open, gap.is_known) == (
                "unknown",
                "calendar_unknown",
                "calendar_gap",
                None,
                False,
            )
            weekend = day_status(session, dt.date(2026, 3, 7), origin=origin)
            assert (weekend.state, weekend.source, weekend.reason, weekend.is_open) == (
                "closed",
                "calendar_weekend",
                "weekend",
                False,
            )
            after = day_status(session, dt.date(2026, 3, 9), origin=origin)
            assert (after.state, after.reason, after.is_open) == (
                "unknown",
                "calendar_not_covered",
                None,
            )
            assert calendar_bounds(session, origin=origin) == (dt.date(2026, 3, 2), dt.date(2026, 3, 5))
            assert list_open_days(session, origin=origin) == [dt.date(2026, 3, 2), dt.date(2026, 3, 5)]
            assert previous_open_day(session, dt.date(2026, 3, 5), origin=origin) == dt.date(2026, 3, 2)
            assert next_open_days(session, dt.date(2026, 3, 3), 2, origin=origin) == [dt.date(2026, 3, 5)]
            assert weekday_gaps(session, start=dt.date(2026, 3, 2), as_of=dt.date(2026, 3, 9), origin=origin) == [
                dt.date(2026, 3, 4),
                dt.date(2026, 3, 6),
                dt.date(2026, 3, 9),
            ]

        _seed(engine, origin, [])
        with Session(engine) as session:
            missing = day_status(session, dt.date(2026, 3, 4), origin=origin)
            assert (missing.state, missing.reason, missing.is_open) == ("unknown", "calendar_missing", None)
            missing_weekend = day_status(session, dt.date(2026, 3, 7), origin=origin)
            assert (missing_weekend.state, missing_weekend.reason) == ("unknown", "calendar_missing")
            assert previous_open_day(session, dt.date(2026, 3, 9), origin=origin) is None
    finally:
        _seed(engine, origin, [])


def test_trading_day_status_never_invents_weekday_open(engine):
    origin = "qp"
    with Session(engine) as session:
        saved = [
            {"origin": row.origin, "date": row.date, "is_open": row.is_open, "source": row.source}
            for row in session.scalars(select(TradingDay).where(TradingDay.origin == origin))
        ]
    try:
        _seed(
            engine,
            origin,
            [
                (dt.date(2095, 1, 3), True),  # Monday
                (dt.date(2095, 1, 4), False),  # Tuesday explicit closure
                (dt.date(2095, 1, 6), True),  # Thursday; Wednesday missing
            ],
        )
        with Session(engine) as session:
            assert trading_day_status(session, dt.date(2095, 1, 3)) == (True, "qp_calendar")
            assert trading_day_status(session, dt.date(2095, 1, 4)) == (False, "qp_calendar")
            assert trading_day_status(session, dt.date(2095, 1, 5)) == (None, "calendar_unknown")
            assert trading_day_status(session, dt.date(2095, 1, 8)) == (False, "calendar_weekend")
            assert trading_day_status(session, dt.date(2095, 1, 10)) == (None, "calendar_unknown")
            assert eod_previous_open_day(session, dt.date(2095, 1, 10)) == dt.date(2095, 1, 6)
    finally:
        with Session(engine) as session:
            session.execute(delete(TradingDay).where(TradingDay.origin == origin))
            for row in saved:
                session.merge(TradingDay(**row))
            session.commit()


def test_market_expectation_and_outcome_coverage_agree_on_unknown_gaps(engine):
    with Session(engine) as session:
        saved = [
            {"origin": row.origin, "date": row.date, "is_open": row.is_open, "source": row.source}
            for row in session.scalars(select(TradingDay))
        ]
    try:
        _seed(
            engine,
            "qp",
            [
                (dt.date(2096, 1, 2), True),  # Monday
                (dt.date(2096, 1, 3), False),
                (dt.date(2096, 1, 4), True),
                (dt.date(2096, 1, 6), True),  # Friday; Thursday 01-05 missing
            ],
        )
        _seed(engine, "legacy", [])
        today = dt.date(2096, 1, 5)
        with Session(engine) as session:
            days, meta = calendar_for_expectation(session, today)
            assert days is None
            assert meta["origin"] is None
            assert meta["qp"]["covers_today"] is False
            coverage, sessions, holes = calendar_coverage(session, decision_dates=[dt.date(2096, 1, 2)], as_of=today)
            assert (coverage, sessions, holes) == ("incomplete", [], [today])

            session.add(TradingDay(origin="qp", date=today, is_open=True, source="calendar_test"))
            session.commit()
            days, meta = calendar_for_expectation(session, today)
            assert meta["origin"] == "qp" and meta["qp"]["covers_today"] is True
            assert dt.date(2096, 1, 4) in days and today in days
            coverage, sessions, holes = calendar_coverage(session, decision_dates=[dt.date(2096, 1, 2)], as_of=today)
            assert coverage == "ready" and holes == []
            assert sessions == [dt.date(2096, 1, 4), today]
    finally:
        with Session(engine) as session:
            session.execute(delete(TradingDay))
            for row in saved:
                session.merge(TradingDay(**row))
            session.commit()


def test_unknown_calendar_fails_closed_across_jobs_watchdog_and_repair(monkeypatch, engine):
    monkeypatch.setattr(signals, "trading_day_status", lambda _session, _day: (None, "calendar_unknown"))
    called: list[str] = []
    monkeypatch.setattr(signals, "record_skipped_run", lambda *_a, **_k: called.append("skip") or {"status": "skipped"})
    monkeypatch.setattr(signals, "run_eod", lambda *_a, **_k: called.append("run") or {"status": "success"})
    monkeypatch.setattr(signals, "Session", lambda _engine: _FakeSession())

    ctx = JobContext(engine=object(), run_id=1, name="calendar-unknown")
    out = signals.eod_job(ctx)
    assert out["ok"] is False and out["reason"] == "calendar_unknown"
    retry = signals.eod_retry_job(ctx)
    assert retry["ok"] is False and retry["retried"] is False and retry["reason"] == "calendar_unknown"
    assert called == []

    monkeypatch.setattr(watchdog, "trading_day_status", lambda _session, _day: (None, "calendar_unknown"))
    audit = watchdog.run_watchdog(object())
    assert audit["ok"] is False and audit["reason"] == "calendar_unknown"
    assert audit["notification_plan"] == "none"

    monkeypatch.setattr(repair, "trading_day_status", lambda _session, _day: (None, "calendar_unknown"))
    now = dt.datetime(2026, 11, 11, 15, 50, tzinfo=CST)
    repaired = repair.run_repair(object(), now=now, decision_date=now.date())
    assert repaired["ok"] is True and repaired["action"] == "no_op"
    assert repaired["reason"] == "calendar_unknown"


class _FakeSession:
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def commit(self):
        return None


def test_stale_qp_weekend_does_not_hide_fresh_legacy_or_override_coverage(engine):
    with Session(engine) as session:
        saved = [
            {"origin": row.origin, "date": row.date, "is_open": row.is_open, "source": row.source}
            for row in session.scalars(select(TradingDay))
        ]
    try:
        _seed(
            engine,
            "qp",
            [
                (dt.date(2026, 10, 26), True),
                (dt.date(2026, 10, 27), True),
                (dt.date(2026, 10, 28), True),
                (dt.date(2026, 10, 29), True),
                (dt.date(2026, 10, 30), True),
            ],
        )
        _seed(
            engine,
            "legacy",
            [
                (dt.date(2026, 11, 2), True),
                (dt.date(2026, 11, 3), True),
                (dt.date(2026, 11, 4), True),
                (dt.date(2026, 11, 5), True),
                (dt.date(2026, 11, 6), True),
            ],
        )
        today = dt.date(2026, 11, 7)  # Saturday
        with Session(engine) as session:
            days, meta = calendar_for_expectation(session, today)
            assert meta["origin"] == "legacy"
            assert meta["qp"]["covers_today"] is False
            assert meta["legacy"]["covers_today"] is True
            assert days == [
                dt.date(2026, 11, 2),
                dt.date(2026, 11, 3),
                dt.date(2026, 11, 4),
                dt.date(2026, 11, 5),
                dt.date(2026, 11, 6),
            ]

        _seed(engine, "legacy", [])
        with Session(engine) as session:
            days, meta = calendar_for_expectation(session, today)
            assert days is None
            assert meta["origin"] is None
            assert meta["qp"]["covers_today"] is False
    finally:
        with Session(engine) as session:
            session.execute(delete(TradingDay))
            for row in saved:
                session.merge(TradingDay(**row))
            session.commit()


def test_limited_calendar_query_does_not_use_weekday_fallback(engine):
    from qp.market.trading_calendar import list_open_days

    with Session(engine) as session:
        saved = [
            {"origin": row.origin, "date": row.date, "is_open": row.is_open, "source": row.source}
            for row in session.scalars(select(TradingDay))
        ]
    try:
        _seed(
            engine,
            "qp",
            [
                (dt.date(2096, 2, 2), True),
                (dt.date(2096, 2, 3), True),
            ],
        )
        with Session(engine) as session:
            assert list_open_days(session, start=dt.date(2096, 2, 2), limit=5) == [
                dt.date(2096, 2, 2),
                dt.date(2096, 2, 3),
            ]
    finally:
        with Session(engine) as session:
            session.execute(delete(TradingDay))
            for row in saved:
                session.merge(TradingDay(**row))
            session.commit()
