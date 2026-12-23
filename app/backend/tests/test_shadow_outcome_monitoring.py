"""The scheduled collector and the CLI must not report a partial shadow batch as healthy."""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import replace

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from test_m12_shadow import BENCHMARK, CODE, DAY, SESSIONS, FakeFetcher, bar, cleanup, seed

import qp.api.main  # noqa: F401
from qp.api import overview
from qp.cli import main
from qp.jobs import run_job, signals
from qp.jobs.alert_rules import evaluate_alerts
from qp.market.kline import KlineFetcher
from qp.models.market import TradingDay
from qp.models.notify import Outbox
from qp.models.ops import JobRun
from qp.models.signals import EodRun, ShadowOutcome, ShadowSignal
from qp.signals import shadow
from qp.signals.outcomes import OutcomeSettings

JOB = "signals.shadow_outcomes"
NOW = dt.datetime.combine(SESSIONS[4], dt.time(16, 15), tzinfo=overview.CST)


@pytest.fixture
def sample(engine, monkeypatch):
    cleanup(engine)
    run_id = seed(engine)
    feed = FakeFetcher()
    monkeypatch.setattr(shadow, "KlineFetcher", lambda **_: feed)
    monkeypatch.setattr(signals, "now_cst", lambda: NOW)
    monkeypatch.setattr(shadow, "now_cst", lambda: NOW)
    with Session(engine) as session:
        previous = session.scalar(select(func.max(JobRun.id))) or 0
        assert shadow.record(session, decision_date=DAY)["inserted"] == 1
        session.commit()
    try:
        yield feed, run_id
    finally:
        with Session(engine) as session:
            session.execute(delete(JobRun).where(JobRun.job_name == JOB, JobRun.id > previous))
            session.commit()
        cleanup(engine)


def test_timer_symbol_failure_is_visible_with_healthy_benchmark(engine, sample):
    feed, _ = sample
    del feed.bars[CODE]  # The benchmark still works, but the target fetch raises.
    run = run_job(engine, JOB, trigger="timer")
    assert run.result["benchmark_ok"] and run.result["checked"] == run.result["failed"] == 1
    assert run.status == "failed" and run.result["ok"] is False
    assert run.result["coverage"]["missing"] == 3
    with Session(engine) as session:
        day = run.started_at.astimezone(overview.CST).date()
        assert f"failed:{JOB}" in overview._ops_module(session, day, run.started_at)["gaps"]


@pytest.mark.parametrize(
    ("failure", "first_horizons"),
    [("timeout", []), ("empty", []), ("stale_entry", []), ("stale_exit", [1, 3]), ("short_history", [])],
)
def test_real_adapter_defers_unproven_horizons_and_retry_fills_only_those(
    engine, sample, monkeypatch, failure, first_horizons
):
    feed, _ = sample
    now = NOW
    calls = []

    def source(code, days):
        rows = feed.bars[code][:6]
        if code == CODE:
            calls.append(now.minute)
            if now == NOW:
                if failure == "timeout":
                    raise TimeoutError("synthetic outage")
                if failure == "empty":
                    return []
                if failure == "short_history":
                    return rows[2:]
                return rows[:1] if failure == "stale_entry" else rows[:-1]
        return rows

    # The real adapter catches source exceptions. A raising get() mock misses this path.
    fetcher = KlineFetcher(sources=[("primary", source), ("backup", source)], wait_seconds=0)
    monkeypatch.setattr(shadow, "KlineFetcher", lambda **_: fetcher)
    monkeypatch.setattr(signals, "now_cst", lambda: now)
    monkeypatch.setattr(shadow, "now_cst", lambda: now)

    def stored():
        with Session(engine) as session:
            return {row.horizon_sessions: (row.id, row.fill_status) for row in session.scalars(select(ShadowOutcome))}

    first = run_job(engine, JOB, trigger="timer")
    before = stored()
    now = NOW.replace(minute=45)
    retry = run_job(engine, JOB, trigger="timer")
    after = stored()
    assert first.status == "failed" and first.result["benchmark_ok"]
    assert first.result["coverage"]["missing"] == 3 - len(first_horizons)
    assert first.result["unfilled"] == 0 and sorted(before) == first_horizons
    if failure in ("timeout", "empty"):
        assert first.result["failed"] == 1 and first.result["failures"][0]["stage"] == "fetch"
    assert 45 in calls and retry.status == "succeeded" and retry.result["coverage"]["missing"] == 0
    assert retry.result["inserted"] == 3 - len(before)
    assert before.items() <= after.items() and sorted(after) == [1, 3, 5]
    assert all(status == "filled" for _, status in after.values())


@pytest.mark.parametrize("gap", ["entry", "exit", "interior", "short_history"])
def test_target_uses_complete_backup_when_primary_does_not_cover_due_dates(engine, sample, monkeypatch, gap):
    feed, _ = sample
    backup_calls = []

    def primary(code, days):
        rows = feed.bars[code][:6]
        if code == BENCHMARK:
            return rows
        if gap == "interior":
            return [row for row in rows if row.date != SESSIONS[2]]
        if gap == "short_history":
            return rows[2:]
        return rows[:1] if gap == "entry" else rows[:-1]

    def backup(code, days):
        backup_calls.append(code)
        return feed.bars[code][:6]

    fetcher = KlineFetcher(sources=[("primary", primary), ("backup", backup)], wait_seconds=0)
    monkeypatch.setattr(shadow, "KlineFetcher", lambda **_: fetcher)
    run = run_job(engine, JOB, trigger="timer")
    assert backup_calls == [CODE]
    assert run.status == "succeeded" and run.result["inserted"] == 3 and run.result["unfilled"] == 0
    with Session(engine) as session:
        assert set(session.scalars(select(ShadowOutcome.fill_status))) == {"filled"}


def test_confirmed_interior_suspension_is_still_unfilled(engine, sample, monkeypatch):
    feed, _ = sample

    def source(code, days):
        return [row for row in feed.bars[code][:6] if code != CODE or row.date != SESSIONS[2]]

    fetcher = KlineFetcher(sources=[("first", source), ("second", source)], wait_seconds=0)
    monkeypatch.setattr(shadow, "KlineFetcher", lambda **_: fetcher)
    run = run_job(engine, JOB, trigger="timer")
    assert run.status == "succeeded" and run.result["unfilled"] == 1
    with Session(engine) as session:
        row = session.scalars(select(ShadowOutcome).where(ShadowOutcome.horizon_sessions == 3)).one()
        assert row.fill_status == "unfilled" and row.fill_reason == "exit_bar_missing_or_suspended"


@pytest.mark.parametrize("backup_ok", [False, True])
@pytest.mark.parametrize("benchmark", [BENCHMARK, CODE])
def test_shadow_uses_friday_close_for_monday_exit_or_waits_for_repair(engine, sample, backup_ok, benchmark):
    feed, _ = sample
    friday, monday = SESSIONS[3:5]
    assert friday.weekday() == 4 and monday.weekday() == 0
    feed.bars[CODE][4] = bar(friday, open_=11, close=11)
    feed.bars[CODE][5] = bar(monday, open_=9.9, close=9.9)
    calls = []

    def primary(code, days):
        return [row for row in feed.bars[code] if code != CODE or row.date != friday]

    def backup(code, days):
        calls.append(code)
        rows = feed.bars[code].copy()
        if not backup_ok:
            rows[4] = replace(rows[4], high=0)
        return rows

    fetcher = KlineFetcher(sources=[("primary", primary), ("backup", backup)], wait_seconds=0)
    with Session(engine) as db:
        settings = OutcomeSettings(benchmark_code=benchmark)
        result = shadow.collect(db, as_of=monday, fetcher=fetcher, settings=settings)
        assert calls == [CODE]
        assert result["benchmark_source"] == ("backup" if benchmark == CODE and backup_ok else "primary")
        assert result["ok"] is backup_ok and result["failed"] == 0
        rows = {row.horizon_sessions: row for row in db.scalars(select(ShadowOutcome))}
        assert rows[1].fill_status == rows[3].fill_status == "filled"
        if backup_ok:
            assert rows[5].fill_reason == "limit_down_no_executable_liquidity" and rows[5].net_return is None
        else:
            assert 5 not in rows and result["coverage"]["missing"] == 1
            assert result["waiting_data"] == result["data_gap_count"] == 1
            gap = result["data_gaps"][0]
            assert (gap["horizon"], gap["date"], gap["sides"]) == (5, friday.isoformat(), ["previous_close"])


@pytest.mark.parametrize("omitted", [3, 5])
def test_stale_or_partial_benchmark_uses_complete_backup(engine, sample, monkeypatch, omitted):
    feed, _ = sample

    def primary(code, days):
        return [row for row in feed.bars[code][:6] if code != BENCHMARK or row.date != SESSIONS[omitted - 1]]

    def backup(code, days):
        assert code == BENCHMARK
        return feed.bars[code][:6]

    fetcher = KlineFetcher(sources=[("primary", primary), ("backup", backup)], wait_seconds=0)
    monkeypatch.setattr(shadow, "KlineFetcher", lambda **_: fetcher)
    run = run_job(engine, JOB, trigger="timer")
    assert run.status == "succeeded" and run.result["benchmark_source"] == "backup"
    assert run.result["inserted"] == 3 and run.result["coverage"]["missing"] == 0
    assert [a["source"] for a in run.result["benchmark_attempts"]] == ["primary", "backup"]


@pytest.mark.parametrize("bad_bar", [True, False], ids=["invalid", "uncorroborated"])
def test_interior_gap_with_unavailable_backup_is_retryable(engine, sample, monkeypatch, bad_bar):
    feed, _ = sample
    recovered = False

    def primary(code, days):
        rows = feed.bars[code][:6]
        if code == CODE and not recovered:
            if bad_bar:
                rows[3] = replace(rows[3], high=0.0)
            else:
                rows.pop(3)
        return rows

    def backup(code, days):
        raise TimeoutError("no second observation")

    fetcher = KlineFetcher(sources=[("first", primary), ("backup", backup)], wait_seconds=0)
    monkeypatch.setattr(shadow, "KlineFetcher", lambda **_: fetcher)
    first = run_job(engine, JOB, trigger="timer")
    recovered = True
    retry = run_job(engine, JOB, trigger="timer")
    assert first.status == "failed" and first.result["coverage"]["missing"] == 1
    assert first.result["unfilled"] == 0 and first.result["inserted"] == 2
    assert first.result["data_gaps"][0]["horizon"] == 3
    assert retry.status == "succeeded" and retry.result["inserted"] == 1
    with Session(engine) as session:
        assert set(session.scalars(select(ShadowOutcome.fill_status))) == {"filled"}


@pytest.mark.parametrize("conflicting_primary", [True, False])
def test_retries_cannot_change_one_trades_entry_across_horizons(engine, sample, monkeypatch, conflicting_primary):
    feed, _ = sample
    attempt = 0

    def source(code, primary):
        rows = feed.bars[code][:6]
        if code == BENCHMARK:
            return rows
        if not attempt:
            return rows[:-1]
        if primary == conflicting_primary:
            rows[1] = bar(SESSIONS[0], open_=10.8, close=10.8)
            return rows
        return rows[:-1] if attempt == 1 else rows

    fetcher = KlineFetcher(
        sources=[("primary", lambda c, n: source(c, True)), ("backup", lambda c, n: source(c, False))],
        wait_seconds=0,
    )
    monkeypatch.setattr(shadow, "KlineFetcher", lambda **_: fetcher)
    first = run_job(engine, JOB, trigger="timer")
    assert first.status == "failed" and first.result["inserted"] == 2
    attempt = 1
    conflict = run_job(engine, JOB, trigger="timer")
    assert conflict.status == "failed" and conflict.result["inserted"] == 0
    assert conflict.result["coverage"]["missing"] == 1
    attempt = 2
    final = run_job(engine, JOB, trigger="timer")
    assert final.status == "succeeded" and final.result["inserted"] == 1
    with Session(engine) as session:
        rows = list(session.scalars(select(ShadowOutcome)))
        assert len(rows) == 3 and {row.entry_price for row in rows} == {10}


@pytest.mark.parametrize("matching_third", [False, True])
def test_a_more_complete_backup_cannot_silently_replace_the_observed_entry(engine, sample, monkeypatch, matching_third):
    feed, _ = sample

    def backup(code, days):
        rows = feed.bars[code][:6]
        rows[1] = bar(SESSIONS[0], open_=11, close=11)
        return rows

    sources = [("primary", lambda c, n: feed.bars[c][: 6 if c == BENCHMARK else 5]), ("backup", backup)]
    if matching_third:
        sources.append(("third", lambda c, n: feed.bars[c][:6]))
    fetcher = KlineFetcher(sources=sources, wait_seconds=0)
    monkeypatch.setattr(shadow, "KlineFetcher", lambda **_: fetcher)
    run = run_job(engine, JOB, trigger="timer")
    assert run.status == ("succeeded" if matching_third else "failed")
    assert run.result["coverage"]["missing"] == (0 if matching_third else 1)
    with Session(engine) as session:
        horizons = [1, 3, 5] if matching_third else [1, 3]
        assert set(session.execute(select(ShadowOutcome.horizon_sessions, ShadowOutcome.entry_price))) == {
            (h, 10) for h in horizons
        }


def test_timer_partial_benchmark_gap_pages_once_and_recovers_without_duplicates(engine, sample):
    feed, _ = sample
    original = list(feed.bars[BENCHMARK])
    feed.bars[BENCHMARK] = [bar for bar in original if bar.date != SESSIONS[2]]
    first = run_job(engine, JOB, trigger="timer")
    retry = run_job(engine, JOB, trigger="timer")
    assert first.result["benchmark_ok"] and first.result["failed"] == 0
    assert first.result["inserted"] == 2 and retry.result["inserted"] == 0
    assert first.status == retry.status == "failed"
    for run in (first, retry):
        coverage = run.result["coverage"]
        assert (coverage["expected"], coverage["recorded"], coverage["missing"]) == (3, 2, 1)
        assert coverage["oldest_missing_date"] == SESSIONS[2].isoformat()
    key = f"job_consecutive:{JOB}"
    with Session(engine) as session:
        assert key in evaluate_alerts(session, 0, now=NOW)["enqueued"]
        assert key not in evaluate_alerts(session, 0, now=NOW)["enqueued"]
        assert key not in evaluate_alerts(session, 0, now=NOW + dt.timedelta(days=2))["enqueued"]
        rows = list(session.scalars(select(Outbox).where(Outbox.dedup_key.like(f"ops.rule:{key}:%"))))
        assert len(rows) == 1 and rows[0].mode == "shadow"
        assert "missing=1" in rows[0].body
    feed.bars[BENCHMARK] = original
    recovered = run_job(engine, JOB, trigger="timer")
    assert recovered.status == "succeeded" and recovered.result["inserted"] == 1
    assert recovered.result["coverage"]["missing"] == 0
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(ShadowOutcome)) == 3
        assert key not in evaluate_alerts(session, 0, now=NOW + dt.timedelta(days=3))["enqueued"]


def test_shadow_alert_recognizes_legacy_hourly_delivery_and_pages_for_new_pair(engine, sample, monkeypatch):
    key = f"job_consecutive:{JOB}"
    monkeypatch.setenv("QP_NOTIFY_MODE", "live")
    with Session(engine) as session:
        first, second, manual = [
            JobRun(
                job_name=JOB,
                trigger=trigger,
                status="succeeded",
                result={"ok": True, "benchmark_ok": True, "failed": failed},
            )
            for trigger, failed in (("timer", 4), ("timer", 4), ("manual", 0))
        ]
        session.add_all([first, second, manual])
        session.flush()
        legacy = Outbox(
            channel="telegram",
            recipient="ops",
            mode="live",
            status="sent",
            dedup_key=f"ops.rule:{key}:{NOW:%Y%m%dT%H}",
            body=(
                f"{JOB} failed twice consecutively: {first.id}/succeeded then {second.id}/succeeded"
                " failed=4 missing=None oldest_missing_date=None calendar=None"
            ),
        )
        session.add(legacy)
        later = NOW + dt.timedelta(days=2)
        assert key not in evaluate_alerts(session, 0, now=later)["enqueued"]
        third = JobRun(job_name=JOB, trigger="timer", status="failed", result={"failed": 4})
        session.add(third)
        assert key in evaluate_alerts(session, 0, now=later)["enqueued"]
        fourth = JobRun(job_name=JOB, trigger="timer", status="blocked")
        session.add(fourth)
        assert key in evaluate_alerts(session, 0, now=later)["enqueued"]
        assert key not in evaluate_alerts(session, 0, now=later + dt.timedelta(hours=1))["enqueued"]
        keys = session.scalars(
            select(Outbox.dedup_key).where(Outbox.dedup_key.startswith(f"ops.rule:{key}:")).order_by(Outbox.id)
        )
        assert list(keys) == [
            legacy.dedup_key,
            f"ops.rule:{key}:runs-{second.id}-{third.id}-live",
            f"ops.rule:{key}:runs-{third.id}-{fourth.id}-live",
        ]


@pytest.mark.parametrize("failure", ["target", "partial", "calendar"])
def test_shadow_cli_returns_failure_and_reports_coverage(engine, sample, capsys, failure):
    feed, _ = sample
    if failure == "target":
        del feed.bars[CODE]
    elif failure == "partial":
        feed.bars[BENCHMARK] = [bar for bar in feed.bars[BENCHMARK] if bar.date != SESSIONS[2]]
    else:
        with Session(engine) as session:
            session.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.date == SESSIONS[2]))
            session.commit()
    rc = main(["signals", "shadow-outcomes", "--as-of", NOW.date().isoformat()])
    result = json.loads(capsys.readouterr().out)
    assert rc != 0 and result["ok"] is False
    if failure == "calendar":
        assert result["skipped"] == "trading_calendar_incomplete"
        assert result["coverage"]["missing"] is None
    else:
        assert result["coverage"]["missing"] == (3 if failure == "target" else 1)


def test_no_due_horizons_or_manual_sample_is_not_backlog(engine, sample, monkeypatch):
    feed, run_id = sample
    feed.bars.clear()
    monkeypatch.setattr(signals, "now_cst", lambda: dt.datetime.combine(DAY, dt.time(16, 15), tzinfo=overview.CST))
    today = run_job(engine, JOB, trigger="timer")
    assert today.status == "succeeded"
    assert today.result["coverage"]["expected"] == today.result["coverage"]["missing"] == 0
    with Session(engine) as session:
        session.get(EodRun, run_id).details = {"batch_source": "manual"}
        session.commit()
    monkeypatch.setattr(signals, "now_cst", lambda: NOW)
    monkeypatch.setattr(shadow, "now_cst", lambda: NOW)
    manual = run_job(engine, JOB, trigger="timer")
    assert manual.status == "succeeded" and manual.result["coverage"]["expected"] == 0


def test_recorded_uncertainty_is_not_a_missing_horizon(engine, sample):
    with Session(engine) as session:
        session.scalar(select(ShadowSignal)).reference_close = 9.0
        session.commit()
    for _ in range(2):
        run = run_job(engine, JOB, trigger="timer")
        assert run.status == "succeeded"
        coverage = run.result["coverage"]
        assert coverage["recorded"] == coverage["uncertain"] == 3
        assert coverage["missing"] == 0


def test_historical_succeeded_job_with_row_failures_is_not_green(engine, sample):
    with Session(engine) as session:
        run = JobRun(
            job_name=JOB,
            trigger="timer",
            started_at=NOW,
            finished_at=NOW,
            status="succeeded",
            result={"ok": True, "benchmark_ok": True, "checked": 4, "failed": 4, "inserted": 0},
        )
        session.add(run)
        session.flush()
        ops = overview._ops_module(session, NOW.date(), NOW)
        assert f"failed:{JOB}" in ops["gaps"]
        assert run.status == "succeeded"  # Read-side detection must not rewrite history.


def test_as_of_coverage_ignores_future_horizons_and_future_samples(engine, sample, monkeypatch):
    feed, _ = sample
    monkeypatch.setattr(shadow, "now_cst", lambda: dt.datetime.combine(SESSIONS[-1], NOW.timetz()))
    with Session(engine) as session:
        assert shadow.collect(session, as_of=SESSIONS[-1], fetcher=feed)["inserted"] == 5
        historical = shadow.collect(session, as_of=SESSIONS[2], fetcher=feed)
        assert historical["coverage"]["expected"] == historical["coverage"]["recorded"] == 2
        before = shadow.collect(session, as_of=DAY - dt.timedelta(days=1), fetcher=feed)
        assert before["coverage"]["expected"] == 0 and before["ok"] is True


def test_manual_success_cannot_hide_consecutive_timer_failures(engine, sample, monkeypatch):
    with Session(engine) as session:
        for trigger, failed in (("timer", 4), ("timer", 4), ("manual", 0)):
            session.add(
                JobRun(
                    job_name=JOB,
                    trigger=trigger,
                    started_at=NOW,
                    finished_at=NOW,
                    status="succeeded",
                    result={"benchmark_ok": True, "failed": failed, "ok": True},
                )
            )
        session.flush()
        assert f"job_consecutive:{JOB}" in evaluate_alerts(session, 0, now=NOW)["enqueued"]
        monkeypatch.setenv("QP_NOTIFY_MODE", "live")
        assert f"job_consecutive:{JOB}" in evaluate_alerts(session, 0, now=NOW)["enqueued"]
        assert f"job_consecutive:{JOB}" not in evaluate_alerts(session, 0, now=NOW + dt.timedelta(hours=1))["enqueued"]
        assert not any(item["job_name"] == JOB for item in overview._same_day_failures(session, NOW.date()))


@pytest.mark.parametrize("mode", ["default", "today", "future", "manual", "collector"])
def test_intraday_observation_never_preempts_the_scheduled_close(engine, sample, monkeypatch, capsys, mode):
    feed, _ = sample
    now = dt.datetime.combine(SESSIONS[0], dt.time(14, 59), tzinfo=overview.CST)
    monkeypatch.setattr(shadow, "now_cst", lambda: now)
    monkeypatch.setattr(signals, "now_cst", lambda: now)
    if mode == "manual":
        run = run_job(engine, JOB, trigger="manual")
        assert run.status == "succeeded"
        early = run.result
    elif mode == "collector":
        with Session(engine) as session:
            early = shadow.collect(session, fetcher=feed)
            session.commit()
    else:
        args = ["signals", "shadow-outcomes"]
        if mode != "default":
            day = SESSIONS[0] if mode == "today" else SESSIONS[1]
            args.extend(["--as-of", day.isoformat()])
        assert main(args) == 0
        early = json.loads(capsys.readouterr().out)
    with Session(engine) as session:
        assert not list(session.scalars(select(ShadowOutcome)))
    assert early["as_of"] == DAY.isoformat() and early["coverage"]["expected"] == 0
    now = now.replace(hour=16, minute=15)
    feed.bars[CODE][1] = bar(SESSIONS[0], open_=10.0, close=10.24)
    late = run_job(engine, JOB, trigger="timer")
    assert late.status == "succeeded" and late.result["inserted"] == 1
    with Session(engine) as session:
        row = session.scalars(select(ShadowOutcome)).one()
        assert float(row.exit_price) == 10.24
