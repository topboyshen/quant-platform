"""M13 rule shadow: v2 signal generation, cooldown, outcomes and API."""

from __future__ import annotations

import datetime as dt
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from qp.jobs.registry import JOBS
from qp.market.kline import DailyBar, KlineResult
from qp.models.market import TradingDay
from qp.models.signals import RuleShadowOutcome, RuleShadowSignal, TargetDecision
from qp.signals import rule_shadow
from qp.signals.outcome_explain import explain_rule_shadow_outcome
from qp.signals.universe import TARGETS, Target

DAY = dt.date(2027, 7, 5)  # Monday, outside the fixture calendar
CODE = "159915"
BENCHMARK = "510300"


def business_days(start: dt.date, count: int) -> list[dt.date]:
    days: list[dt.date] = []
    cursor = start
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor += dt.timedelta(days=1)
    return days


BEFORE = business_days(DAY - dt.timedelta(weeks=16), 80)
AFTER = business_days(DAY + dt.timedelta(days=1), 25)


def flat_bars(days: list[dt.date], close: float = 10.0, volume: float = 1000.0) -> list[DailyBar]:
    return [DailyBar(d, open=close, high=close, low=close, close=close, volume=volume) for d in days]


def cross_bars(volume: float = 3000.0) -> list[DailyBar]:
    bars = flat_bars(BEFORE)
    bars.append(DailyBar(DAY, open=10.0, high=11.0, low=10.0, close=11.0, volume=volume))
    return bars


class FakeFetcher:
    def __init__(self, bars: dict[str, list[DailyBar]]) -> None:
        self.bars = bars

    def get(self, code: str) -> KlineResult:
        return KlineResult(bars=list(self.bars.get(code, [])), source="test")


def cleanup(engine) -> None:
    with Session(engine) as session:
        session.execute(delete(RuleShadowOutcome))
        session.execute(delete(RuleShadowSignal))
        session.execute(delete(TargetDecision).where(TargetDecision.decision_date == DAY))
        session.execute(
            delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.date.in_([DAY, *BEFORE, *AFTER]))
        )
        session.commit()


def calendar(engine, days: list[dt.date]) -> None:
    with Session(engine) as session:
        for day in days:
            session.merge(TradingDay(origin="qp", date=day, is_open=True, source="test"))
        session.commit()


def target() -> Target:
    return Target(CODE, "沪深300ETF", "宽基")


def test_tables_exist(engine):
    with engine.connect() as c:
        names = {
            row[0]
            for row in c.execute(text("select table_name from information_schema.tables where table_schema='signals'"))
        }
    assert {"rule_shadow_signal", "rule_shadow_outcome"} <= names


def test_generate_records_only_two_x_volume(engine):
    cleanup(engine)
    try:
        calendar(engine, [DAY])
        with Session(engine) as session:
            quiet = rule_shadow.generate(
                session, day=DAY, fetcher=FakeFetcher({CODE: cross_bars(1600.0)}), targets=[target()]
            )
            session.commit()
        assert quiet["inserted"] == 0
        with Session(engine) as session:
            out = rule_shadow.generate(
                session, day=DAY, fetcher=FakeFetcher({CODE: cross_bars(3000.0)}), targets=[target()]
            )
            session.commit()
            rows = list(session.scalars(select(RuleShadowSignal)))
        assert out["inserted"] == 1
        assert len(rows) == 1
        row = rows[0]
        assert (row.code, row.rule_version, row.signal_type) == (CODE, rule_shadow.V2_RULE, rule_shadow.V2_SIGNAL_TYPE)
        assert float(row.reference_close) == 11.0
        assert float(row.volume_ratio) > 2.0
    finally:
        cleanup(engine)


def test_generate_is_idempotent(engine):
    cleanup(engine)
    try:
        calendar(engine, [DAY])
        fetcher = FakeFetcher({CODE: cross_bars(3000.0)})
        with Session(engine) as session:
            first = rule_shadow.generate(session, day=DAY, fetcher=fetcher, targets=[target()])
            session.commit()
        with Session(engine) as session:
            second = rule_shadow.generate(session, day=DAY, fetcher=fetcher, targets=[target()])
            session.commit()
        assert (first["inserted"], second["inserted"]) == (1, 0)
    finally:
        cleanup(engine)


def test_backfill_replays_open_days(engine):
    cleanup(engine)
    try:
        calendar(engine, [*BEFORE, DAY, AFTER[0]])
        with Session(engine) as session:
            out = rule_shadow.backfill(
                session,
                since=DAY,
                until=AFTER[0],
                fetcher=FakeFetcher({CODE: cross_bars() + flat_bars(AFTER[:1])}),
                targets=[target()],
            )
            session.commit()
            assert rule_shadow.generation_ok(out)
            assert session.scalar(select(RuleShadowSignal.rule_version)) == rule_shadow.V2_REPLAY_RULE
            assert rule_shadow._cooldown_ok(session, rule_version=rule_shadow.V2_RULE, code=CODE, day=AFTER[0])
            assert not rule_shadow._cooldown_ok(
                session, rule_version=rule_shadow.V2_REPLAY_RULE, code=CODE, day=AFTER[0]
            )
            # The scheduled scan can still claim the same day's unique key.
            fresh = rule_shadow.generate(
                session, day=DAY, fetcher=FakeFetcher({CODE: cross_bars()}), targets=[target()]
            )
            assert fresh["inserted"] == 1
        assert out["days"] == 2
        assert out["inserted"] == 1
        assert out["no_bar"] == 0
        assert out["details"] == [{"day": DAY.isoformat(), "inserted": 1}]
    finally:
        cleanup(engine)


def test_incomplete_cli_backfill_does_not_start_cooldown(engine, monkeypatch, capsys):
    from qp import cli
    from qp.signals import eod

    cleanup(engine)
    try:
        calendar(engine, [*BEFORE, DAY, AFTER[0]])
        fetcher = FakeFetcher({CODE: cross_bars()})
        monkeypatch.setattr(rule_shadow, "KlineFetcher", lambda **_: fetcher)
        monkeypatch.setattr(eod, "now_cst", lambda: dt.datetime.combine(DAY, dt.time(17), tzinfo=eod.CST))
        args = SimpleNamespace(outcomes=False, since=DAY.isoformat(), until=DAY.isoformat())
        assert cli.cmd_signals_rule_shadow(args) == 1
        result = json.loads(capsys.readouterr().out)
        assert result["checked"] == 1 and result["no_bar"] > 0
        assert result["inserted"] == 0 and result["details"] == []
        with Session(engine) as session:
            assert session.scalar(select(RuleShadowSignal.id)) is None
            assert rule_shadow._cooldown_ok(session, rule_version=rule_shadow.V2_RULE, code=CODE, day=AFTER[0])
    finally:
        cleanup(engine)


def test_cooldown_counts_trading_sessions(engine):
    cleanup(engine)
    try:
        later = business_days(DAY + dt.timedelta(days=1), 6)
        calendar(engine, [DAY, *later])
        with Session(engine) as session:
            session.add(
                RuleShadowSignal(
                    rule_version=rule_shadow.V2_RULE,
                    signal_type=rule_shadow.V2_SIGNAL_TYPE,
                    decision_date=DAY,
                    code=CODE,
                    name="x",
                    sector="宽基",
                )
            )
            session.commit()
            assert rule_shadow._cooldown_ok(session, rule_version=rule_shadow.V2_RULE, code=CODE, day=later[0]) is False
            assert rule_shadow._cooldown_ok(session, rule_version=rule_shadow.V2_RULE, code=CODE, day=later[4]) is True
    finally:
        cleanup(engine)


def test_collect_outcomes_and_idempotent(engine):
    cleanup(engine)
    try:
        calendar(engine, [DAY, *AFTER])
        code_bars = cross_bars(3000.0) + flat_bars(AFTER, close=11.0, volume=1000.0)
        bench_bars = (
            flat_bars(BEFORE)
            + [DailyBar(DAY, open=10.0, high=10.2, low=10.0, close=10.1, volume=1000.0)]
            + flat_bars(AFTER, close=10.2, volume=1000.0)
        )
        fetcher = FakeFetcher({CODE: code_bars, BENCHMARK: bench_bars})
        with Session(engine) as session:
            rule_shadow.generate(session, day=DAY, fetcher=fetcher, targets=[target()])
            session.commit()
            first = rule_shadow.collect(session, as_of=AFTER[-1], fetcher=fetcher)
            session.commit()
            second = rule_shadow.collect(session, as_of=AFTER[-1], fetcher=fetcher)
            session.commit()
            rows = list(session.scalars(select(RuleShadowOutcome)))
        assert first["inserted"] == 5 and second["inserted"] == 0
        assert sorted(row.horizon_sessions for row in rows) == [1, 3, 5, 10, 20]
    finally:
        cleanup(engine)


def test_collect_price_basis_conflict_persists_without_return(engine):
    cleanup(engine)
    try:
        calendar(engine, [DAY, *AFTER])
        code_bars = cross_bars(3000.0) + flat_bars(AFTER, close=11.0, volume=1000.0)
        bench_bars = (
            flat_bars(BEFORE)
            + [DailyBar(DAY, open=10.0, high=10.2, low=10.0, close=10.1, volume=1000.0)]
            + flat_bars(AFTER, close=10.2, volume=1000.0)
        )
        fetcher = FakeFetcher({CODE: code_bars, BENCHMARK: bench_bars})
        with Session(engine) as session:
            rule_shadow.generate(session, day=DAY, fetcher=fetcher, targets=[target()])
            signal = session.scalar(select(RuleShadowSignal).where(RuleShadowSignal.code == CODE))
            signal.reference_close = 10.0
            session.commit()
            out = rule_shadow.collect(session, as_of=AFTER[-1], fetcher=fetcher)
            session.commit()
            rows = list(session.scalars(select(RuleShadowOutcome).where(RuleShadowOutcome.signal_id == signal.id)))
            explanation = explain_rule_shadow_outcome(rows[0], signal)
        assert out["inserted"] == 5
        assert out["failed"] == 0
        assert all(row.fill_status == "uncertain" for row in rows)
        assert all(row.fill_reason == "price_basis_conflict" for row in rows)
        assert all(row.net_return is None for row in rows)
        assert explanation["computed"] is False
        assert explanation["reason_class"] == "price_basis_conflict"
        assert explanation["returns"]["net_return"] is None
    finally:
        cleanup(engine)


def test_api_returns_rule_samples(engine):
    from fastapi.testclient import TestClient

    from qp.api.main import app
    from qp.auth.sessions import create_service_token

    cleanup(engine)
    try:
        calendar(engine, [DAY, *AFTER])
        code_bars = cross_bars(3000.0) + flat_bars(AFTER, close=11.0, volume=1000.0)
        bench_bars = (
            flat_bars(BEFORE)
            + [DailyBar(DAY, open=10.0, high=10.2, low=10.0, close=10.1, volume=1000.0)]
            + flat_bars(AFTER, close=10.2, volume=1000.0)
        )
        fetcher = FakeFetcher({CODE: code_bars, BENCHMARK: bench_bars})
        with Session(engine) as session:
            rule_shadow.generate(session, day=DAY, fetcher=fetcher, targets=[target()])
            rule_shadow.collect(session, as_of=AFTER[-1], fetcher=fetcher)
            token = create_service_token(session, f"m13-rule-{dt.datetime.now().timestamp()}", ["signals:read"])
            session.commit()
        client = TestClient(app, base_url="https://testserver")
        response = client.get("/api/signals/rule-shadow", headers={"authorization": f"Bearer {token}"})
        assert response.status_code == 200
        body = response.json()
        assert body["total"] == 1 and body["summary"]["outcomes"] == 5
        row = body["rows"][0]
        assert row["code"] == CODE and row["rule_version"] == rule_shadow.V2_RULE
        assert set(row["outcomes"]) == {"1", "3", "5", "10", "20"}
    finally:
        cleanup(engine)


def _span(days: list[dt.date]) -> list[dt.date]:
    cursor = min(days)
    end = max(days)
    out: list[dt.date] = []
    while cursor <= end:
        out.append(cursor)
        cursor += dt.timedelta(days=1)
    return out


def test_collect_does_not_write_a_shifted_sample_without_calendar_coverage(engine):
    """Rule-shadow collection must not persist a benchmark-shifted research return."""
    cleanup(engine)
    span = _span([DAY, *AFTER])
    code_bars = cross_bars(3000.0) + flat_bars(AFTER, close=11.0, volume=1000.0)
    bench_bars = (
        flat_bars(BEFORE)
        + [DailyBar(DAY, open=10.0, high=10.2, low=10.0, close=10.1, volume=1000.0)]
        + flat_bars(AFTER, close=10.2, volume=1000.0)
    )
    fetcher = FakeFetcher({CODE: code_bars, BENCHMARK: bench_bars})
    with Session(engine) as session:
        saved = [
            {"origin": row.origin, "date": row.date, "is_open": row.is_open, "source": row.source}
            for row in session.scalars(select(TradingDay).where(TradingDay.origin == "qp"))
        ]
    try:
        calendar(engine, [DAY])
        with Session(engine) as session:
            rule_shadow.generate(session, day=DAY, fetcher=fetcher, targets=[target()])
            session.execute(delete(TradingDay).where(TradingDay.origin == "qp"))
            for day in AFTER[5:]:
                session.merge(TradingDay(origin="qp", date=day, is_open=True, source="rule-late"))
            session.commit()
            late = rule_shadow.collect(session, as_of=AFTER[-1], fetcher=fetcher)
            session.commit()
            late_row = session.scalar(select(RuleShadowOutcome).where(RuleShadowOutcome.horizon_sessions == 3))
        assert late.get("skipped") == "trading_calendar_missing", {
            "window_basis": late.get("window_basis"),
            "inserted": late.get("inserted"),
            "exit_date": None if late_row is None else late_row.exit_date.isoformat(),
            "fill_status": None if late_row is None else late_row.fill_status,
        }
        assert late["inserted"] == 0
        assert late.get("window_basis") != "benchmark_bars"
        assert late_row is None

        with Session(engine) as session:
            session.execute(delete(TradingDay).where(TradingDay.origin == "qp"))
            session.commit()
            missing = rule_shadow.collect(session, as_of=AFTER[-1], fetcher=fetcher)
            session.commit()
            written = list(session.scalars(select(RuleShadowOutcome)))
        assert missing.get("skipped") == "trading_calendar_missing"
        assert missing["inserted"] == 0
        assert missing.get("window_basis") != "benchmark_bars"
        assert written == []

        with Session(engine) as session:
            session.execute(delete(TradingDay).where(TradingDay.origin == "qp"))
            for day in span:
                session.merge(TradingDay(origin="qp", date=day, is_open=day.weekday() < 5, source="rule-coverage"))
            session.commit()
            full = rule_shadow.collect(session, as_of=AFTER[-1], fetcher=fetcher)
            session.commit()
            full_row = session.scalar(select(RuleShadowOutcome).where(RuleShadowOutcome.horizon_sessions == 3))
        assert full["inserted"] > 0 and full.get("window_basis") == "calendar"
        assert full_row is not None and full_row.fill_status == "filled"
        assert full_row.exit_date == AFTER[2]

        with Session(engine) as session:
            session.execute(delete(RuleShadowOutcome))
            session.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.date == AFTER[1]))
            session.commit()
            holed = rule_shadow.collect(session, as_of=AFTER[-1], fetcher=fetcher)
            session.commit()
            shifted = session.scalar(select(RuleShadowOutcome).where(RuleShadowOutcome.horizon_sessions == 3))
        assert holed.get("skipped") == "trading_calendar_incomplete", {
            "window_basis": holed.get("window_basis"),
            "inserted": holed.get("inserted"),
            "exit_date": None if shifted is None else shifted.exit_date.isoformat(),
            "fill_status": None if shifted is None else shifted.fill_status,
            "unshifted": AFTER[2].isoformat(),
            "shifted_exit": AFTER[3].isoformat(),
        }
        assert holed["inserted"] == 0
        assert shifted is None

        with Session(engine) as session:
            session.merge(TradingDay(origin="qp", date=AFTER[1], is_open=False, source="rule-coverage"))
            session.commit()
            holiday = rule_shadow.collect(session, as_of=AFTER[-1], fetcher=fetcher)
            session.commit()
            holiday_row = session.scalar(select(RuleShadowOutcome).where(RuleShadowOutcome.horizon_sessions == 3))
        assert holiday.get("skipped") != "trading_calendar_incomplete"
        assert holiday_row is not None and holiday_row.fill_status == "filled"
        assert holiday_row.exit_date == AFTER[3]
    finally:
        cleanup(engine)
        with Session(engine) as session:
            session.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.date.in_(span)))
            for row in saved:
                session.merge(TradingDay(**row))
            session.commit()


def test_collect_complete_calendar_before_next_open_is_not_missing(engine):
    cleanup(engine)
    span = _span([DAY, DAY + dt.timedelta(days=3)])
    code_bars = cross_bars(3000.0) + flat_bars(AFTER, close=11.0, volume=1000.0)
    bench_bars = flat_bars(BEFORE + [DAY, *AFTER], close=10.2)
    fetcher = FakeFetcher({CODE: code_bars, BENCHMARK: bench_bars})
    with Session(engine) as session:
        saved = [
            {"origin": row.origin, "date": row.date, "is_open": row.is_open, "source": row.source}
            for row in session.scalars(select(TradingDay).where(TradingDay.origin == "qp"))
        ]
    try:
        calendar(engine, [DAY])
        with Session(engine) as session:
            rule_shadow.generate(session, day=DAY, fetcher=fetcher, targets=[target()])
            session.execute(delete(TradingDay).where(TradingDay.origin == "qp"))
            for item in span:
                closed = item.weekday() >= 5 or item == DAY + dt.timedelta(days=1)
                session.merge(TradingDay(origin="qp", date=item, is_open=not closed, source="rule-not-mature"))
            session.commit()
            out = rule_shadow.collect(session, as_of=DAY + dt.timedelta(days=1), fetcher=fetcher)
            session.commit()
            rows = list(session.scalars(select(RuleShadowOutcome)))
        assert out.get("skipped") not in {"trading_calendar_missing", "trading_calendar_incomplete"}
        assert out["inserted"] == 0
        assert out.get("window_basis") != "benchmark_bars"
        assert rows == []
    finally:
        cleanup(engine)
        with Session(engine) as session:
            session.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.date.in_(span)))
            for row in saved:
                session.merge(TradingDay(**row))
            session.commit()


def test_jobs_registered():
    assert JOBS["signals.rule_shadow"].schedule_hint.startswith("Mon-Fri 15:37, 16:00 CST")
    assert JOBS["signals.rule_shadow_outcomes"].schedule_hint.startswith("Mon-Fri 16:17 CST")


def test_cli_only_uses_closed_sessions_and_reports_gaps(monkeypatch, capsys):
    import json
    from contextlib import nullcontext

    from qp import cli, db
    from qp.signals import eod

    calls = []

    def collect(_session, *, as_of, rule_version=rule_shadow.V2_RULE):
        calls.append((as_of, rule_version))
        return {"benchmark_ok": True, "remaining": 1, "as_of": as_of.isoformat()}

    monkeypatch.setattr(db, "session_scope", nullcontext)
    monkeypatch.setattr(eod, "now_cst", lambda: dt.datetime.combine(DAY, dt.time(14, 59)))
    monkeypatch.setattr(rule_shadow, "collect", collect)
    assert cli.main(["signals", "rule-shadow", "--date", DAY.isoformat()]) == 1
    assert json.loads(capsys.readouterr().out)["blocked"] == "session_not_closed"
    assert cli.main(["signals", "rule-shadow", "--outcomes", "--until", DAY.isoformat()]) == 1
    assert calls == [(DAY - dt.timedelta(days=1), rule_shadow.V2_RULE)]
    out = json.loads(capsys.readouterr().out)
    assert out["requested_as_of"] == DAY.isoformat() and out["ok"] is False
    assert cli.main(["signals", "rule-shadow", "--outcomes", "--replay"]) == 1
    assert calls[-1] == (DAY - dt.timedelta(days=1), rule_shadow.V2_REPLAY_RULE)


@pytest.mark.parametrize("mode", ["--date", "--since"])
def test_manual_scan_rejects_interior_quote_gap(engine, monkeypatch, capsys, mode):
    from qp import cli
    from qp.signals import eod

    cleanup(engine)
    try:
        calendar(engine, [*BEFORE, DAY, AFTER[0]])
        bars = cross_bars()
        bars.pop(-4)
        fetcher = FakeFetcher({t.code: bars for t in TARGETS})
        monkeypatch.setattr(rule_shadow, "KlineFetcher", lambda **_: fetcher)
        monkeypatch.setattr(eod, "now_cst", lambda: dt.datetime.combine(DAY, dt.time(17), tzinfo=eod.CST))
        assert cli.main(["signals", "rule-shadow", mode, DAY.isoformat()]) == 1
        result = json.loads(capsys.readouterr().out)
        assert result["blocked"] == "rule_shadow_incomplete_coverage"
        assert result["insufficient_history"] == len(TARGETS)
        assert result["inserted"] == 0 and result["checked"] == 0
        with Session(engine) as session:
            assert session.scalar(select(RuleShadowSignal.id)) is None
    finally:
        cleanup(engine)


@pytest.mark.parametrize("missing", ["calendar", "quote"])
def test_multiday_replay_rolls_back_on_missing_last_session(engine, missing):
    cleanup(engine)
    try:
        calendar(engine, [*BEFORE, DAY] if missing == "calendar" else [*BEFORE, DAY, AFTER[0]])
        with Session(engine) as session:
            out = rule_shadow.backfill(
                session, since=DAY, until=AFTER[0], fetcher=FakeFetcher({CODE: cross_bars()}), targets=[target()]
            )
            session.commit()
            assert not rule_shadow.generation_ok(out)
            assert out["inserted"] == 0 and not out["details"]
            assert session.scalar(select(RuleShadowSignal.id)) is None
            if missing == "calendar":
                assert out["calendar_holes"] == [AFTER[0].isoformat()]
            else:
                assert out["no_bar"] == 1 and out["failed_day"] == AFTER[0].isoformat()
    finally:
        cleanup(engine)
