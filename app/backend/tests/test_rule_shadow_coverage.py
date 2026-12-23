"""Rule-shadow coverage and the second scheduled scan on the same day."""

import datetime as dt
from dataclasses import replace

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from test_eod_retry_gate_p1 import CODE, DAY, NOW, _job
from test_eod_retry_gate_p1 import ctx as ctx
from test_m4_eod import FakeFetcher, breakout_bars, flat_bars, result
from test_timer_isolation import _conflicting_runs

from qp.jobs import signals
from qp.market.kline import KlineFetcher
from qp.models.market import TradingDay
from qp.models.signals import RuleShadowSignal
from qp.signals import rule_shadow
from qp.signals.universe import TARGETS


def test_only_observable_evaluable_series_count_as_checked(ctx):
    bars = breakout_bars(DAY)
    future = replace(bars[-1], date=DAY + dt.timedelta(days=3), volume=0)
    invalid_price = [replace(bars[0], high=0), *bars[1:]]
    outside_window = [*bars[:-22], replace(bars[-22], volume=0), *bars[-21:], future]
    targets = TARGETS[:9]
    inputs = [
        result(flat_bars(DAY)),
        result(outside_window),
        result(bars[:-1]),
        result([*bars[1:], future]),
        result(invalid_price),
        result([*bars[:-1], replace(bars[-1], volume=0)]),
        result([*bars[:-21], replace(bars[-21], volume=float("nan")), *bars[-20:]]),
        result([*bars[:-2], replace(bars[-2], volume=-1), bars[-1]]),
        RuntimeError("offline"),
    ]
    fetcher = FakeFetcher({t.code: value for t, value in zip(targets, inputs, strict=True)})
    with Session(ctx.engine) as session:
        out = rule_shadow.generate(session, day=DAY, targets=targets, fetcher=fetcher)
        assert (out["expected"], out["checked"], out["triggered"], out["inserted"]) == (9, 2, 1, 1)
        assert (out["no_bar"], out["insufficient_history"], out["invalid_volume"], out["failed"]) == (1, 2, 3, 1)
        reasons = {item["code"]: item["reason"] for item in out["issues"]}
        assert [reasons[t.code] for t in targets[2:]] == (
            ["no_bar"] + ["insufficient_history"] * 2 + ["invalid_volume"] * 3 + ["failed"]
        )


@pytest.mark.parametrize("complete", [False, True])
def test_fallback_requires_one_whole_series(ctx, complete):
    bars = breakout_bars(DAY, last_volume=300)
    # The stale and short sources together cover 65 dates, but neither is usable.
    sources = [
        ("stale", lambda *_: bars[:-1]),
        ("short", lambda *_: bars[1:]),
        ("bad_volume", lambda *_: [*bars[:-1], replace(bars[-1], volume=float("inf"))]),
    ]
    if complete:
        sources.append(("complete", lambda *_: result(bars, price_basis="qfq")))
    with Session(ctx.engine) as session:
        out = rule_shadow.generate(session, day=DAY, targets=TARGETS[:1], fetcher=KlineFetcher(sources=sources))
        assert out["expected"] == 1
        assert out["checked"] == out["triggered"] == out["inserted"] == int(complete)
        if complete:
            assert not out["issues"]
            detail = session.scalar(select(RuleShadowSignal.detail).where(RuleShadowSignal.decision_date == DAY))
            assert detail["price_basis"] == "qfq" and detail["volume_ratio"] == 3
        else:
            assert out["issues"][0]["code"] == TARGETS[0].code


def _scheduled_scan(ctx, monkeypatch):
    timer = _conflicting_runs(ctx, monkeypatch)
    ctx.name = "signals.rule_shadow"
    fetcher = FakeFetcher({t.code: result(flat_bars(DAY)) for t in TARGETS})
    monkeypatch.setattr(rule_shadow, "KlineFetcher", lambda **_: fetcher)
    return timer["run_id"], fetcher


def test_gated_scan_checks_both_ma60_windows_against_open_days(ctx, monkeypatch):
    run_id, fetcher = _scheduled_scan(ctx, monkeypatch)
    bars = flat_bars(DAY, count=66)
    with Session(ctx.engine) as session:
        for offset in range((DAY - bars[0].date).days + 1):
            day = DAY - dt.timedelta(days=offset)
            session.merge(TradingDay(origin="qp", date=day, is_open=day.weekday() < 5, source="test"))
        # Both retain 65 rows. Only the first gap affects yesterday's MA60.
        fetcher.mapping[CODE] = result(bars[:-61] + bars[-60:])
        fetcher.mapping[TARGETS[0].code] = result(bars[:-62] + bars[-61:])
        out = rule_shadow.generate(session, day=DAY, eod_run_id=run_id, fetcher=fetcher)
        assert (out["checked"], out["insufficient_history"], out["inserted"]) == (39, 1, 0)
        assert [(i["code"], i["error"]) for i in out["issues"]] == [(CODE, "session_mismatch")]


@pytest.mark.parametrize("short", [True, False])
def test_scan_requires_a_complete_calendar_even_when_prices_match(ctx, monkeypatch, short):
    run_id, fetcher = _scheduled_scan(ctx, monkeypatch)
    bars = flat_bars(DAY, count=66)
    with Session(ctx.engine) as session:
        # In the interior-gap case every source agrees with the bad calendar.
        dates = [bar.date for bar in bars[:-1]] if short else [bars[-30].date]
        session.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.date.in_(dates)))
        fetcher.mapping = {t.code: result(bars[:-30] + bars[-29:]) for t in TARGETS}
        out = rule_shadow.generate(session, day=DAY, eod_run_id=run_id, fetcher=fetcher)
        assert not rule_shadow.generation_ok(out)
        assert out["blocked"] == "rule_shadow_incomplete_calendar"
        assert out["checked"] == out["inserted"] == 0
        assert not fetcher.calls


def test_incomplete_scan_rolls_back_then_retries_the_whole_universe(ctx, monkeypatch):
    run_id, fetcher = _scheduled_scan(ctx, monkeypatch)
    fetcher.mapping[CODE] = result(breakout_bars(DAY))
    missing = TARGETS[-1].code
    fetcher.mapping[missing] = result(flat_bars(DAY)[:-1])
    first = signals.rule_shadow_job(ctx)
    assert first["ok"] is False and first["blocked"] == "rule_shadow_incomplete_coverage"
    assert (first["checked"], first["no_bar"], first["triggered"], first["inserted"]) == (39, 1, 1, 0)
    with Session(ctx.engine) as session:
        assert session.scalar(select(RuleShadowSignal.id).where(RuleShadowSignal.decision_date == DAY)) is None

    ctx.run_id = _job(ctx, ctx.name, first, 37) + 1
    monkeypatch.setattr(signals, "now_cst", lambda: NOW.replace(hour=16, minute=0))
    fetcher.mapping[missing] = result(flat_bars(DAY))
    retry = signals.rule_shadow_job(ctx)
    assert retry["ok"] and retry["checked"] == retry["expected"] == 40
    assert retry["inserted"] == 1
    with Session(ctx.engine) as session:
        detail = session.scalar(select(RuleShadowSignal.detail).where(RuleShadowSignal.decision_date == DAY))
        assert detail["generation_job_id"] == ctx.run_id and detail["eod_run_id"] == run_id


@pytest.mark.parametrize("prior", ["complete", "manual", "partial", "different_eod"])
def test_retry_skips_only_a_complete_timer_for_the_same_eod(ctx, monkeypatch, prior):
    _, fetcher = _scheduled_scan(ctx, monkeypatch)
    first = signals.rule_shadow_job(ctx)
    assert first["ok"] and first["expected"] == first["checked"] == 40 and first["triggered"] == 0
    if prior == "manual":
        ctx.trigger = "manual"
    elif prior == "partial":
        first.update(checked=39, no_bar=1)
    elif prior == "different_eod":
        first["upstream_gate"]["eod_run_id"] += 1
    job_id = _job(ctx, ctx.name, first, 37)
    ctx.trigger, ctx.run_id = "timer", job_id + 1
    monkeypatch.setattr(signals, "now_cst", lambda: NOW.replace(hour=16, minute=0))
    fetcher.calls.clear()
    retry = signals.rule_shadow_job(ctx)
    assert retry["ok"]
    if prior == "complete":
        assert retry["skipped"] == "already_covered" and retry["covered_by_job_id"] == job_id
        assert not fetcher.calls
    else:
        assert not retry.get("skipped") and retry["checked"] == len(fetcher.calls) == 40
