"""Contract regression for the 2026-11-25 correctness review.

These tests record the approved contract against current behavior. A failure is
the evidence; do not edit production logic in this change to make them pass.

Rule-shadow contract (module docstring and CHAIN-SHADOW-RUNBOOK §6): v2 may
record an ungated counterfactual return and must copy the live risk level so a
gated variant can be compared later. That return is research, not an executable
strategy fill, and it must stay out of target_decision, the record chain and
notifications.

Risk contract: blocking new exposure and forced liquidation are separate.
Critical risk must not open new shares. It must not, by itself, flatten an
existing book. A floating loss stays on the book.

Unsellable exit: a sealed limit-down does not realize a sale. The sample, the
position and the floating loss remain, and a later exit is still possible.

Queue: a one-tick daily range cannot prove a limit order was unfilled. Mark it
uncertain. A one-price sealed limit-up remains unfilled.
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from qp.market.kline import DailyBar, KlineResult
from qp.models.market import TradingDay
from qp.models.signals import (
    DecisionOutcome,
    EodRun,
    RiskState,
    RotationShadowAccount,
    RotationShadowBar,
    RotationShadowDay,
    RotationShadowRun,
    RuleShadowOutcome,
    RuleShadowSignal,
    TargetDecision,
)
from qp.signals import rotation_shadow as rot
from qp.signals.outcome_core import decision_close_matches_reference
from qp.signals.outcomes import PRICE_BASIS_CONFLICT_REASON, evaluate_decision, evaluate_pending
from qp.signals.risk import is_growth_risk_target
from qp.signals.universe import TARGETS

CST = ZoneInfo("Asia/Shanghai")
RULE_DAY = dt.date(2027, 11, 2)
OUTCOME_DAY = dt.date(2027, 9, 7)
ROTATION_START = dt.date(2028, 3, 6)
GROWTH_CODES = {t.code for t in TARGETS if is_growth_risk_target(t.sector, t.name)}


def _fail(case: str, expected: dict, actual: dict) -> None:
    lines = [f"{case}: contract expected != current actual"]
    keys = list(dict.fromkeys([*expected, *actual]))
    for key in keys:
        exp = expected.get(key, "<missing>")
        got = actual.get(key, "<missing>")
        mark = "OK" if exp == got else "DIFF"
        lines.append(f"  {mark} {key}: expected={exp!r} actual={got!r}")
    pytest.fail("\n".join(lines))


def _same(case: str, expected: dict, actual: dict) -> None:
    if expected != actual:
        _fail(case, expected, actual)


def _business_days(start: dt.date, count: int) -> list[dt.date]:
    days: list[dt.date] = []
    cursor = start
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor += dt.timedelta(days=1)
    return days


def _bar(day: dt.date, open_: float, close: float, high: float | None = None, low: float | None = None) -> DailyBar:
    return DailyBar(
        day,
        open=open_,
        high=high if high is not None else max(open_, close),
        low=low if low is not None else min(open_, close),
        close=close,
        volume=1_000_000.0,
    )


def _flat(days: list[dt.date], close: float, volume: float = 1000.0) -> list[DailyBar]:
    return [DailyBar(day, open=close, high=close, low=close, close=close, volume=volume) for day in days]


class _Fetcher:
    def __init__(self, bars: dict[str, list[DailyBar]]) -> None:
        self.bars = bars

    def get(self, code: str) -> KlineResult:
        return KlineResult(bars=list(self.bars.get(code, [])), source="contract-test")


def _seed_run(session: Session, day: dt.date, code: str, state: str, risk_level: str, reference: float | None) -> int:
    run = EodRun(
        decision_date=day,
        attempt_no=1,
        status="success",
        decision_outcome="blocked" if state == "blocked" else "no_signal",
        target_count=1,
        evaluated_count=1,
        failed_count=0 if state != "data_failed" else 1,
        signal_count=0,
        allowed_signal_count=0,
        blocked_signal_count=1 if state == "blocked" else 0,
        reason_codes=[],
    )
    session.add(run)
    session.flush()
    row = TargetDecision(
        run_id=run.run_id,
        decision_date=day,
        code=code,
        name="创业板ETF",
        sector="成长",
        data_status="failed" if state == "data_failed" else "ok",
        decision_state=state,
        risk_action="blocked" if state == "blocked" else "not_applicable",
        risk_level=risk_level,
        reason_code="macro_risk_blocked" if state == "blocked" else "trend_data_unavailable",
        reference_close=reference,
        raw_trigger_count=0,
        raw_signals=[],
        validation_split="live_oos",
    )
    session.add(row)
    session.flush()
    return int(row.id)


def _cleanup_rule(session: Session) -> None:
    signal_ids = select(RuleShadowSignal.id).where(RuleShadowSignal.decision_date == RULE_DAY)
    session.execute(delete(RuleShadowOutcome).where(RuleShadowOutcome.signal_id.in_(signal_ids)))
    session.execute(delete(RuleShadowSignal).where(RuleShadowSignal.decision_date == RULE_DAY))
    session.execute(delete(EodRun).where(EodRun.decision_date == RULE_DAY))
    session.execute(delete(TradingDay).where(TradingDay.source == "contract-rule", TradingDay.date == RULE_DAY))


def _executable_view(fill_status: str | None, net_return: float | None, details: dict | None) -> dict:
    """How a consumer must read a row. An unlabeled filled return is executable."""
    details = details or {}
    role = details.get("return_role")
    marked = details.get("executable")
    research = role in {"counterfactual_ungated", "research_counterfactual"} or marked is False
    return {
        "return_role": role,
        "executable_net_return": None if research else (float(net_return) if fill_status == "filled" else None),
        "counterfactual_net_return": float(net_return) if research and net_return is not None else None,
        "sample_retained": fill_status is not None,
    }


def test_rule_shadow_keeps_ungated_research_return_out_of_live_tables(engine):
    """Design contract already met: isolation and a copied risk level."""
    from qp.signals import rule_shadow

    before = _business_days(RULE_DAY - dt.timedelta(days=130), 80)
    bars = _flat(before, 10.0) + [DailyBar(RULE_DAY, open=10.0, high=11.0, low=10.0, close=11.0, volume=3000.0)]
    with Session(engine) as session:
        _cleanup_rule(session)
        session.merge(TradingDay(origin="qp", date=RULE_DAY, is_open=True, source="contract-rule"))
        _seed_run(session, RULE_DAY, "159915", "blocked", "critical", 11.0)
        decisions_before = session.scalar(select(func.count()).select_from(TargetDecision))
        outcomes_before = session.scalar(select(func.count()).select_from(DecisionOutcome))
        rule_shadow.generate(
            session,
            day=RULE_DAY,
            fetcher=_Fetcher({"159915": bars}),
            targets=[next(t for t in TARGETS if t.code == "159915")],
        )
        session.commit()
        signal = session.scalar(select(RuleShadowSignal).where(RuleShadowSignal.decision_date == RULE_DAY))
        actual = {
            "signal_recorded": signal is not None,
            "risk_level_copied": None if signal is None else signal.risk_level,
            "live_decision_rows_added": session.scalar(select(func.count()).select_from(TargetDecision))
            - decisions_before,
            "live_outcome_rows_added": session.scalar(select(func.count()).select_from(DecisionOutcome))
            - outcomes_before,
        }
        _cleanup_rule(session)
        session.commit()
    _same(
        "rule shadow isolation",
        {
            "signal_recorded": True,
            "risk_level_copied": "critical",
            "live_decision_rows_added": 0,
            "live_outcome_rows_added": 0,
        },
        actual,
    )


def test_rule_shadow_counterfactual_is_not_presented_as_executable(engine):
    """Ungated return may exist. It must not be the executable strategy return."""
    from qp.signals import rule_shadow

    before = _business_days(RULE_DAY - dt.timedelta(days=130), 80)
    after = _business_days(RULE_DAY + dt.timedelta(days=1), 25)
    code_bars = _flat(before, 10.0) + [DailyBar(RULE_DAY, open=10.0, high=11.0, low=10.0, close=11.0, volume=3000.0)]
    code_bars += [
        DailyBar(day, open=11.05, high=11.3, low=11.0, close=11.1 + index * 0.01, volume=1000.0)
        for index, day in enumerate(after)
    ]
    bench = _flat(before, 10.0) + [DailyBar(RULE_DAY, open=10.0, high=10.2, low=10.0, close=10.1, volume=1000.0)]
    bench += _flat(after, 10.2, volume=1000.0)
    fetcher = _Fetcher({"159915": code_bars, "510300": bench})
    with Session(engine) as session:
        _cleanup_rule(session)
        for day in [RULE_DAY, *after]:
            session.merge(TradingDay(origin="qp", date=day, is_open=True, source="contract-rule"))
        _seed_run(session, RULE_DAY, "159915", "blocked", "critical", 11.0)
        rule_shadow.generate(
            session,
            day=RULE_DAY,
            fetcher=fetcher,
            targets=[next(t for t in TARGETS if t.code == "159915")],
        )
        rule_shadow.collect(session, as_of=after[-1], fetcher=fetcher)
        session.commit()
        outcome = session.scalar(
            select(RuleShadowOutcome)
            .join(RuleShadowSignal, RuleShadowSignal.id == RuleShadowOutcome.signal_id)
            .where(RuleShadowSignal.decision_date == RULE_DAY, RuleShadowOutcome.horizon_sessions == 1)
        )
        signal = session.get(RuleShadowSignal, outcome.signal_id) if outcome is not None else None
        view = _executable_view(
            None if outcome is None else outcome.fill_status,
            None if outcome is None or outcome.net_return is None else float(outcome.net_return),
            None if outcome is None else outcome.details,
        )
        actual = {
            "risk_level": None if signal is None else signal.risk_level,
            "return_role": view["return_role"],
            "executable_net_return": view["executable_net_return"],
            "counterfactual_retained": view["counterfactual_net_return"] is not None,
            "sample_retained": view["sample_retained"],
        }
        _cleanup_rule(session)
        session.commit()
    expected = {
        "risk_level": "critical",
        "return_role": "counterfactual_ungated",
        "executable_net_return": None,
        "counterfactual_retained": True,
        "sample_retained": True,
    }
    _same("rule shadow executable boundary", expected, actual)


def _weekdays(start: dt.date, count: int) -> list[dt.date]:
    days: list[dt.date] = []
    cursor = start
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor += dt.timedelta(days=1)
    return days


ROTATION_CODES = tuple(rot.CODES[:10])
ROTATION_HISTORY = [d for d in _weekdays(ROTATION_START - dt.timedelta(days=470), 340) if d < ROTATION_START][-330:]
ROTATION_DAYS = _weekdays(ROTATION_START, 3)
ROTATION_BASE = ROTATION_HISTORY[-1]


def _cleanup_rotation(session: Session) -> None:
    session.execute(delete(RotationShadowRun).where(RotationShadowRun.rule_version == "qp-rotation.contract"))
    session.execute(delete(RotationShadowDay).where(RotationShadowDay.rule_version == "qp-rotation.contract"))
    session.execute(delete(RotationShadowAccount).where(RotationShadowAccount.rule_version == "qp-rotation.contract"))
    session.execute(
        delete(RotationShadowBar).where(
            RotationShadowBar.code.in_(ROTATION_CODES),
            RotationShadowBar.trade_date >= ROTATION_HISTORY[0],
            RotationShadowBar.trade_date <= ROTATION_DAYS[-1],
        )
    )
    session.execute(
        delete(TradingDay).where(
            TradingDay.source == "contract-rotation",
            TradingDay.date >= ROTATION_HISTORY[0],
            TradingDay.date <= ROTATION_DAYS[-1],
        )
    )
    session.execute(delete(RiskState).where(RiskState.message == "contract-rotation"))


def _seed_rotation(session: Session) -> None:
    payload = {
        code: [
            [
                str(day),
                2 + k * 0.1 + i * (0.001 + k * 0.0002),
                2.001 + k * 0.1 + i * (0.001 + k * 0.0002),
                2.01 + k * 0.1 + i * (0.001 + k * 0.0002),
                1.99 + k * 0.1 + i * (0.001 + k * 0.0002),
                100_000.0,
            ]
            for i, day in enumerate([*ROTATION_HISTORY, *ROTATION_DAYS])
        ]
        for k, code in enumerate(ROTATION_CODES)
    }
    cursor = ROTATION_HISTORY[0]
    while cursor <= ROTATION_DAYS[-1]:
        session.merge(TradingDay(origin="qp", date=cursor, is_open=cursor.weekday() < 5, source="contract-rotation"))
        cursor += dt.timedelta(days=1)
    rot.seed_bars(session, payload)


def _init_rotation(session: Session) -> dict:
    from unittest.mock import patch

    stamp = dt.datetime.combine(ROTATION_BASE, dt.time(16), CST)
    with patch.object(rot, "now_cst", return_value=stamp):
        return rot.initialize(
            session,
            start_date=ROTATION_START,
            phase="forward",
            rule_version="qp-rotation.contract",
            codes=ROTATION_CODES,
        )


def _risk(session: Session, day: dt.date, level: str, *, before_close: bool = False) -> None:
    stamp = dt.datetime.combine(day, dt.time(14, 0) if before_close else dt.time(15, 0), CST)
    session.add(
        RiskState(
            observed_at=stamp,
            created_at=stamp,
            level=level,
            values={},
            sources={},
            override=False,
            message="contract-rotation",
            raw={"level": level},
        )
    )


def _positions(session: Session, day: dt.date) -> dict[str, int]:
    row = session.scalar(
        select(RotationShadowDay).where(
            RotationShadowDay.rule_version == "qp-rotation.contract",
            RotationShadowDay.trade_date == day,
        )
    )
    if row is None:
        return {}
    return {code: int(qty) for code, qty in row.positions.items()}


def test_critical_risk_does_not_open_new_exposure(engine, monkeypatch):
    monkeypatch.setattr(rot, "now_cst", lambda: dt.datetime(2028, 12, 1, 16, tzinfo=CST))
    with Session(engine) as session:
        _cleanup_rotation(session)
        _seed_rotation(session)
        _risk(session, ROTATION_BASE, "critical", before_close=True)
        session.commit()
        init = _init_rotation(session)
        assert init.get("ok") is True, init
        replay = rot.replay(session, until=ROTATION_START, phase="forward", rule_version="qp-rotation.contract")
        session.commit()
        positions = _positions(session, ROTATION_START)
        actual = {
            "replay_ok": replay.get("ok"),
            "new_share_codes": sorted(positions),
            "opened_new_exposure": bool(positions),
        }
        _cleanup_rotation(session)
        session.commit()
    _same(
        "critical risk blocks new exposure",
        {"replay_ok": True, "new_share_codes": [], "opened_new_exposure": False},
        actual,
    )


def test_growth_block_does_not_open_growth_names(engine, monkeypatch):
    monkeypatch.setattr(rot, "now_cst", lambda: dt.datetime(2028, 12, 1, 16, tzinfo=CST))
    with Session(engine) as session:
        _cleanup_rotation(session)
        _seed_rotation(session)
        _risk(session, ROTATION_BASE, "growth_blocked", before_close=True)
        session.commit()
        init = _init_rotation(session)
        assert init.get("ok") is True, init
        rot.replay(session, until=ROTATION_START, phase="forward", rule_version="qp-rotation.contract")
        session.commit()
        positions = _positions(session, ROTATION_START)
        opened_growth = sorted(code for code in positions if code in GROWTH_CODES)
        actual = {"opened_growth_codes": opened_growth, "non_growth_may_remain": True}
        _cleanup_rotation(session)
        session.commit()
    _same(
        "growth_blocked does not add growth exposure",
        {"opened_growth_codes": [], "non_growth_may_remain": True},
        actual,
    )


def test_critical_risk_does_not_force_liquidate_existing_book(engine, monkeypatch):
    """Separate from the new-exposure rule. Passing does not prove the gate ran."""
    monkeypatch.setattr(rot, "now_cst", lambda: dt.datetime(2028, 12, 1, 16, tzinfo=CST))
    second = ROTATION_DAYS[1]
    with Session(engine) as session:
        _cleanup_rotation(session)
        _seed_rotation(session)
        _risk(session, ROTATION_BASE, "ok", before_close=True)
        session.commit()
        init = _init_rotation(session)
        assert init.get("ok") is True, init
        first = rot.replay(session, until=ROTATION_START, phase="forward", rule_version="qp-rotation.contract")
        session.commit()
        held = _positions(session, ROTATION_START)
        assert first.get("ok") is True and held, first
        for code in held:
            bar = session.get(RotationShadowBar, (code, second))
            assert bar is not None
            bar.close = round(float(bar.open) * 0.98, 4)
        _risk(session, second, "critical")
        session.commit()
        rot.replay(session, until=second, phase="forward", rule_version="qp-rotation.contract")
        session.commit()
        after = session.scalar(
            select(RotationShadowDay).where(
                RotationShadowDay.rule_version == "qp-rotation.contract",
                RotationShadowDay.trade_date == second,
            )
        )
        before = session.scalar(
            select(RotationShadowDay).where(
                RotationShadowDay.rule_version == "qp-rotation.contract",
                RotationShadowDay.trade_date == ROTATION_START,
            )
        )
        actual = {
            "sample_retained": after is not None,
            "positions_unchanged": _positions(session, second) == held,
            "flattened": _positions(session, second) == {},
            "floating_loss_retained": after is not None and before is not None and float(after.nav) < float(before.nav),
        }
        _cleanup_rotation(session)
        session.commit()
    _same(
        "critical risk does not force liquidation",
        {
            "sample_retained": True,
            "positions_unchanged": True,
            "flattened": False,
            "floating_loss_retained": True,
        },
        actual,
    )


def _exit_view(row: dict | None) -> dict:
    if row is None:
        return {
            "sample_retained": False,
            "realized_exit": False,
            "position_retained": False,
            "floating_loss_negative": False,
            "later_exit_open": False,
        }
    details = row.get("details") or {}
    floating = details.get("unrealized_return")
    retained = details.get("position_retained") is True or details.get("exit_state") in {"open", "pending"}
    return {
        "sample_retained": True,
        "realized_exit": row.get("fill_status") == "filled" and row.get("exit_price") is not None,
        "position_retained": retained,
        "floating_loss_negative": isinstance(floating, (int, float)) and float(floating) < 0,
        "later_exit_open": details.get("exit_state") in {"open", "pending"},
    }


def test_sealed_limit_down_keeps_position_and_floating_loss():
    decision = {"decision_id": 1, "decision_date": "2026-11-02", "reference_close": 1.0, "completed_horizons": set()}
    code = [
        _bar(dt.date(2026, 11, 2), 1.0, 1.0),
        _bar(dt.date(2026, 11, 3), 1.0, 1.02),
        _bar(dt.date(2026, 11, 4), 1.01, 1.01),
        _bar(dt.date(2026, 11, 5), 0.90, 0.90, 0.90, 0.90),
        _bar(dt.date(2026, 11, 6), 0.80, 0.80),
    ]
    bench = [_bar(row.date, 1.0, 1.0) for row in code]
    rows = {
        row["horizon_sessions"]: row
        for row in evaluate_decision(decision, code_bars=code, benchmark_bars=bench, as_of=dt.date(2026, 11, 6))
    }
    actual = _exit_view(rows.get(3))
    _same(
        "sealed limit-down exit",
        {
            "sample_retained": True,
            "realized_exit": False,
            "position_retained": True,
            "floating_loss_negative": True,
            "later_exit_open": True,
        },
        actual,
    )


def _queue_view(row: dict) -> dict:
    status = row.get("fill_status")
    reason = row.get("fill_reason")
    if status == "uncertain" or reason in {"queue_uncertain", "daily_bar_cannot_confirm_fill"}:
        verdict = "uncertain"
    elif status == "unfilled":
        verdict = "rejected"
    elif status == "filled":
        verdict = "filled"
    else:
        verdict = status
    return {"queue_verdict": verdict}


def test_one_tick_limit_queue_is_uncertain_not_rejected():
    decision = {"decision_id": 1, "decision_date": "2026-11-02", "reference_close": 1.0, "completed_horizons": set()}
    code = [
        _bar(dt.date(2026, 11, 2), 1.0, 1.0),
        _bar(dt.date(2026, 11, 3), 1.10, 1.10, 1.10, 1.098),
    ]
    bench = [_bar(row.date, 1.0, 1.0) for row in code]
    rows = {
        row["horizon_sessions"]: row
        for row in evaluate_decision(decision, code_bars=code, benchmark_bars=bench, as_of=dt.date(2026, 11, 3))
    }
    actual = _queue_view(rows[1])
    assert actual["queue_verdict"] != "rejected"
    _same("one-tick limit queue", {"queue_verdict": "uncertain"}, actual)


def test_sealed_limit_up_stays_unfilled():
    decision = {"decision_id": 1, "decision_date": "2026-11-02", "reference_close": 1.0, "completed_horizons": set()}
    code = [
        _bar(dt.date(2026, 11, 2), 1.0, 1.0),
        _bar(dt.date(2026, 11, 3), 1.10, 1.10, 1.10, 1.10),
    ]
    bench = [_bar(row.date, 1.0, 1.0) for row in code]
    rows = {
        row["horizon_sessions"]: row
        for row in evaluate_decision(decision, code_bars=code, benchmark_bars=bench, as_of=dt.date(2026, 11, 3))
    }
    _same(
        "sealed limit-up control",
        {"fill_status": "unfilled", "fill_reason": "limit_up_no_executable_liquidity"},
        {"fill_status": rows[1]["fill_status"], "fill_reason": rows[1]["fill_reason"]},
    )


def test_adjusted_entry_conflict_is_not_a_confirmed_fill():
    decision = {"decision_id": 1, "decision_date": "2026-11-02", "reference_close": 1.0, "completed_horizons": set()}
    code = [
        _bar(dt.date(2026, 11, 2), 1.0, 1.0),
        _bar(dt.date(2026, 11, 3), 1.045, 1.10, 1.10, 1.045),
    ]
    bench = [_bar(row.date, 1.0, 1.0) for row in code]
    rows = {
        row["horizon_sessions"]: row
        for row in evaluate_decision(decision, code_bars=code, benchmark_bars=bench, as_of=dt.date(2026, 11, 3))
    }
    row = rows[1]
    details = row.get("details") or {}
    conflict = details.get("price_basis") in {"conflict", "uncertain"} or row.get("fill_status") == "uncertain"
    actual = {
        "confirmed_executable_fill": row.get("fill_status") == "filled" and not conflict,
        "price_basis": details.get("price_basis"),
    }
    _same(
        "adjustment basis conflict",
        {"confirmed_executable_fill": False, "price_basis": "uncertain"},
        actual,
    )


def _shared_basis_quotes() -> tuple[list[DailyBar], list[DailyBar]]:
    """Entry and exit OHLC shared by the conflict case and the overnight-gap control.

    The only intended difference between those cases is the stored reference close.
    Decision-day close is 1.08. The next open is 1.04: a normal gap versus 1.08, and
    not a limit move versus a stored reference of 1.0 either. Ranges stay wide enough
    to avoid the one-tick queue rule, and no bar is missing or sealed.
    """
    code = [
        _bar(dt.date(2026, 11, 2), 1.05, 1.08, 1.10, 1.02),
        _bar(dt.date(2026, 11, 3), 1.04, 1.07, 1.09, 1.03),
        _bar(dt.date(2026, 11, 4), 1.06, 1.08, 1.11, 1.05),
        _bar(dt.date(2026, 11, 5), 1.07, 1.09, 1.12, 1.06),
    ]
    bench = [_bar(row.date, 1.0, 1.0) for row in code]
    return code, bench


def _basis_rows(reference_close: float) -> dict[int, dict]:
    code, bench = _shared_basis_quotes()
    decision = {
        "decision_id": 1,
        "decision_date": "2026-11-02",
        "reference_close": reference_close,
        "completed_horizons": set(),
    }
    return {
        row["horizon_sessions"]: row
        for row in evaluate_decision(decision, code_bars=code, benchmark_bars=bench, as_of=dt.date(2026, 11, 5))
    }


def test_reference_close_mismatch_blocks_fill():
    """A stored reference that disagrees with the decision-day close is not a fill.

    Default ``price_basis='uncertain'`` on a filled row must not satisfy this test.
    """
    rows = _basis_rows(1.0)
    assert 1 in rows and 3 in rows
    for horizon in (1, 3):
        row = rows[horizon]
        details = row.get("details") or {}
        assert row["fill_status"] != "filled"
        assert row["fill_status"] == "uncertain"
        assert row["net_return"] is None
        assert row["gross_return"] is None
        assert row["fill_reason"] == "price_basis_conflict"
        assert row["fill_reason"] != "queue_uncertain"
        assert "reference_close_mismatch" in (details.get("conflict_kinds") or [])
        assert details.get("price_basis") == "conflict"
        assert details.get("compared_bar_rule") == "decision_date_close"
        assert details.get("compared_close") == 1.08
        assert details.get("queue_state") != "uncertain"
        assert not (row["fill_status"] == "filled" and row["net_return"] is not None)


def test_overnight_gap_with_matching_reference_close_stays_filled():
    """Same entry and exit bars as the conflict case; only the reference close matches."""
    rows = _basis_rows(1.08)
    assert 1 in rows and 3 in rows
    for horizon in (1, 3):
        row = rows[horizon]
        details = row.get("details") or {}
        assert row["fill_status"] == "filled"
        assert row["fill_reason"] == "next_session_open"
        assert row["net_return"] is not None
        assert details.get("price_basis") != "conflict"
        assert "reference_close_mismatch" not in (details.get("conflict_kinds") or [])
    # Later closes differ from 1.08. A future bar or the entry open must not be the comparison object.
    assert rows[1]["entry_price"] == 1.04
    assert rows[1]["exit_price"] == 1.07


def test_reference_close_rounding_boundary():
    """Half-up to Numeric(18, 4): 0.00004 matches the lower unit, 0.00005 does not.

    Same entry and exit bars as the conflict case. Only the stored reference changes.
    """
    inside = _basis_rows(1.08004)
    outside = _basis_rows(1.08005)
    assert inside[1]["fill_status"] == "filled" and inside[1]["net_return"] is not None
    assert outside[1]["fill_status"] == "uncertain"
    assert outside[1]["fill_reason"] == PRICE_BASIS_CONFLICT_REASON
    assert outside[1]["net_return"] is None
    assert "reference_close_mismatch" in outside[1]["details"]["conflict_kinds"]
    assert outside[1]["details"]["compared_close"] == 1.08
    assert outside[1]["details"]["compared_bar_rule"] == "decision_date_close"


def _cent_quoted_rows(reference_close: float, decision_close: float) -> dict[int, dict]:
    """Evaluate against a decision-day close that a feed republished at 0.001."""
    code = [
        _bar(dt.date(2026, 12, 4), 2.906, decision_close, 2.909, 2.877),
        _bar(dt.date(2026, 12, 7), 2.890, 2.884, 2.896, 2.877),
        _bar(dt.date(2026, 12, 8), 2.884, 2.887, 2.898, 2.870),
    ]
    bench = [_bar(row.date, 1.0, 1.0) for row in code]
    decision = {
        "decision_id": 1,
        "decision_date": "2026-12-04",
        "reference_close": reference_close,
        "completed_horizons": set(),
    }
    return {
        row["horizon_sessions"]: row
        for row in evaluate_decision(decision, code_bars=code, benchmark_bars=bench, as_of=dt.date(2026, 12, 8))
    }


def test_cent_quantized_reference_close_matches_republished_three_decimal_close():
    """A cent-quantized reference accepts the 0.001 republish of the same session.

    Tencent's qfq feed and Eastmoney's fqt=1 feed publish the latest adjusted
    session at 0.01 and republish it at 0.001 once a newer session exists.
    Stored 2.8900 must match 2.891, 2.887 and 2.892: all quantize to 2.89.
    """
    for decision_close in (2.891, 2.887, 2.892):
        rows = _cent_quoted_rows(2.89, decision_close)
        row = rows[1]
        details = row.get("details") or {}
        assert row["fill_status"] == "filled", decision_close
        assert row["fill_reason"] == "next_session_open"
        assert row["net_return"] is not None
        assert "reference_close_mismatch" not in (details.get("conflict_kinds") or [])
        assert details.get("price_basis") != "conflict"


def test_cent_quantized_reference_close_keeps_the_half_up_boundary():
    """At 0.01 half-up: 2.894 matches 2.89, 2.895 rounds to 2.90 and conflicts."""
    inside = _cent_quoted_rows(2.89, 2.894)
    outside = _cent_quoted_rows(2.89, 2.895)
    assert inside[1]["fill_status"] == "filled"
    assert outside[1]["fill_status"] == "uncertain"
    assert outside[1]["fill_reason"] == PRICE_BASIS_CONFLICT_REASON
    assert outside[1]["net_return"] is None
    assert "reference_close_mismatch" in outside[1]["details"]["conflict_kinds"]


def test_decision_close_matches_reference_uses_the_stored_precision():
    """The reconcile helper accepts a cent-quantized reference and a 0.001 close."""
    day = dt.date(2026, 12, 4)
    bars = [DailyBar(day, open=2.906, high=2.909, low=2.877, close=2.890, volume=1_000_000.0)]
    assert decision_close_matches_reference(bars, day, 2.89)
    assert not decision_close_matches_reference(bars, day, 2.88)
    assert decision_close_matches_reference(bars, day, 2.89004)
    assert not decision_close_matches_reference(bars, day, 2.89005)


def test_missing_decision_day_bar_does_not_compare_an_earlier_close():
    """No same-day bar: skip the close check. An earlier move is not a conflict.

    ``evaluate_target`` stores ``last.close`` only as the decision-day reference
    when ``last.date == decision_date``. Comparing 2026-10-30 close 1.50 with
    stored 1.08 would invent a conflict from a normal cross-day move.
    """
    prior = _bar(dt.date(2026, 10, 30), 1.40, 1.50, 1.55, 1.35)
    entry = _bar(dt.date(2026, 11, 3), 1.04, 1.07, 1.09, 1.03)
    later = _bar(dt.date(2026, 11, 4), 1.06, 1.08, 1.11, 1.05)
    code = [prior, entry, later]
    bench = [_bar(entry.date, 1.0, 1.0), _bar(later.date, 1.0, 1.0)]
    decision = {
        "decision_id": 1,
        "decision_date": "2026-11-02",
        "reference_close": 1.08,
        "completed_horizons": set(),
    }
    row = {
        item["horizon_sessions"]: item
        for item in evaluate_decision(decision, code_bars=code, benchmark_bars=bench, as_of=dt.date(2026, 11, 4))
    }[1]
    assert row["fill_status"] == "filled"
    assert row["fill_reason"] == "next_session_open"
    assert row["net_return"] is not None
    assert row["fill_reason"] != PRICE_BASIS_CONFLICT_REASON
    assert (row.get("details") or {}).get("price_basis_conflict") is not True
    assert (row.get("details") or {}).get("compared_close") != 1.50


def test_invalid_decision_day_bar_is_not_the_comparison_close():
    """Direct evaluate_decision input: incoherent OHLC does not count as the reference close."""
    invalid = DailyBar(dt.date(2026, 11, 2), open=1.0, high=0.5, low=1.5, close=9.0, volume=1_000_000.0)
    entry = _bar(dt.date(2026, 11, 3), 1.04, 1.07, 1.09, 1.03)
    later = _bar(dt.date(2026, 11, 4), 1.06, 1.08, 1.11, 1.05)
    code = [invalid, entry, later]
    bench = [_bar(entry.date, 1.0, 1.0), _bar(later.date, 1.0, 1.0)]
    decision = {
        "decision_id": 1,
        "decision_date": "2026-11-02",
        "reference_close": 1.08,
        "completed_horizons": set(),
    }
    row = {
        item["horizon_sessions"]: item
        for item in evaluate_decision(decision, code_bars=code, benchmark_bars=bench, as_of=dt.date(2026, 11, 4))
    }[1]
    assert row["fill_status"] == "filled"
    assert row["net_return"] is not None
    assert row["fill_reason"] != PRICE_BASIS_CONFLICT_REASON
    assert (row.get("details") or {}).get("compared_close") != 9.0


def test_reference_mismatch_is_not_hidden_by_prior_close_limit_or_queue():
    """A bad reference must not be turned into a limit-up or queue reason."""
    decision_day = _bar(dt.date(2026, 11, 2), 1.15, 1.20, 1.22, 1.12)
    later = _bar(dt.date(2026, 11, 4), 1.10, 1.11, 1.12, 1.09)
    bench_days = [dt.date(2026, 11, 2), dt.date(2026, 11, 3), dt.date(2026, 11, 4)]
    bench = [_bar(day, 1.0, 1.0) for day in bench_days]
    decision = {
        "decision_id": 1,
        "decision_date": "2026-11-02",
        "reference_close": 1.0,
        "completed_horizons": set(),
    }
    sealed = [
        decision_day,
        _bar(dt.date(2026, 11, 3), 1.10, 1.10, 1.10, 1.10),
        later,
    ]
    sealed_row = {
        item["horizon_sessions"]: item
        for item in evaluate_decision(decision, code_bars=sealed, benchmark_bars=bench, as_of=dt.date(2026, 11, 4))
    }[1]
    assert sealed_row["fill_status"] == "uncertain"
    assert sealed_row["fill_reason"] == PRICE_BASIS_CONFLICT_REASON
    assert sealed_row["fill_reason"] != "limit_up_no_executable_liquidity"
    assert sealed_row["net_return"] is None
    assert sealed_row["details"]["compared_close"] == 1.20

    queue = [
        decision_day,
        _bar(dt.date(2026, 11, 3), 1.10, 1.10, 1.1002, 1.098),
        later,
    ]
    queue_row = {
        item["horizon_sessions"]: item
        for item in evaluate_decision(decision, code_bars=queue, benchmark_bars=bench, as_of=dt.date(2026, 11, 4))
    }[1]
    assert queue_row["fill_status"] == "uncertain"
    assert queue_row["fill_reason"] == PRICE_BASIS_CONFLICT_REASON
    assert queue_row["fill_reason"] != "queue_uncertain"
    assert queue_row["details"].get("queue_state") != "uncertain"
    assert queue_row["net_return"] is None


def test_basis_conflict_preserves_missing_bars_and_benchmark_gaps():
    decision = {
        "decision_id": 1,
        "decision_date": "2026-11-02",
        "reference_close": 1.0,
        "completed_horizons": set(),
    }
    code, bench = _shared_basis_quotes()
    missing_entry = [bar for bar in code if bar.date != dt.date(2026, 11, 3)]
    entry_rows = {
        item["horizon_sessions"]: item
        for item in evaluate_decision(
            decision, code_bars=missing_entry, benchmark_bars=bench, as_of=dt.date(2026, 11, 5)
        )
    }
    assert entry_rows[1]["fill_status"] == "unfilled"
    assert entry_rows[1]["fill_reason"] == "suspended_or_no_next_session_bar"
    assert entry_rows[1]["net_return"] is None

    missing_exit = [bar for bar in code if bar.date != dt.date(2026, 11, 5)]
    exit_rows = {
        item["horizon_sessions"]: item
        for item in evaluate_decision(
            decision, code_bars=missing_exit, benchmark_bars=bench, as_of=dt.date(2026, 11, 5)
        )
    }
    assert exit_rows[1]["fill_reason"] == PRICE_BASIS_CONFLICT_REASON
    assert exit_rows[3]["fill_status"] == "unfilled"
    assert exit_rows[3]["fill_reason"] == "exit_bar_missing_or_suspended"
    assert exit_rows[3]["net_return"] is None

    gaps: list[dict] = []
    sessions = [dt.date(2026, 11, 3), dt.date(2026, 11, 4), dt.date(2026, 11, 5)]
    gapped = {
        item["horizon_sessions"]: item
        for item in evaluate_decision(
            decision,
            code_bars=code,
            benchmark_bars=[bar for bar in bench if bar.date != dt.date(2026, 11, 3)],
            as_of=dt.date(2026, 11, 5),
            sessions=sessions,
            data_gaps=gaps,
        )
    }
    assert 1 not in gapped and 3 not in gapped
    assert gaps and {item["reason"] for item in gaps} == {"benchmark_bar_missing"}


def test_explicit_price_basis_contradiction_blocks_fill():
    """Both sides must state a basis. A missing label does not invent a conflict."""
    code, bench = _shared_basis_quotes()
    decision = {
        "decision_id": 1,
        "decision_date": "2026-11-02",
        "reference_close": 1.08,
        "price_basis": "raw",
        "completed_horizons": set(),
    }
    contradicted = {
        row["horizon_sessions"]: row
        for row in evaluate_decision(
            decision,
            code_bars=code,
            benchmark_bars=bench,
            as_of=dt.date(2026, 11, 5),
            code_price_basis="qfq",
        )
    }[1]
    assert contradicted["fill_status"] == "uncertain"
    assert contradicted["fill_reason"] == PRICE_BASIS_CONFLICT_REASON
    assert contradicted["net_return"] is None
    assert "explicit_price_basis_mismatch" in contradicted["details"]["conflict_kinds"]
    assert "reference_close_mismatch" not in contradicted["details"]["conflict_kinds"]
    assert contradicted["details"]["queue_state"] != "uncertain"

    raw_only = {
        row["horizon_sessions"]: row
        for row in evaluate_decision(decision, code_bars=code, benchmark_bars=bench, as_of=dt.date(2026, 11, 5))
    }[1]
    assert raw_only["fill_status"] == "filled"
    assert raw_only["net_return"] is not None
    assert raw_only["details"]["price_basis"] == "raw"

    series_only = {
        "decision_id": 1,
        "decision_date": "2026-11-02",
        "reference_close": 1.08,
        "completed_horizons": set(),
    }
    unlabeled = {
        row["horizon_sessions"]: row
        for row in evaluate_decision(
            series_only,
            code_bars=code,
            benchmark_bars=bench,
            as_of=dt.date(2026, 11, 5),
            code_price_basis="qfq",
        )
    }[1]
    assert unlabeled["fill_status"] == "filled"
    assert unlabeled["details"]["price_basis"] == "uncertain"
    assert unlabeled["details"].get("price_basis_conflict") is not True


def test_unknown_price_basis_labels_are_not_an_explicit_contradiction():
    code, bench = _shared_basis_quotes()
    for label in ("unknown", "uncertain", "not_provided", " Unknown ", "NOT_PROVIDED"):
        decision = {
            "decision_id": 1,
            "decision_date": "2026-11-02",
            "reference_close": 1.08,
            "price_basis": label,
            "completed_horizons": set(),
        }
        row = {
            item["horizon_sessions"]: item
            for item in evaluate_decision(
                decision,
                code_bars=code,
                benchmark_bars=bench,
                as_of=dt.date(2026, 11, 3),
                code_price_basis="raw",
            )
        }[1]
        assert row["fill_status"] == "filled", label
        assert row["net_return"] is not None
        assert row["fill_reason"] != PRICE_BASIS_CONFLICT_REASON
    series_unknown = {
        "decision_id": 1,
        "decision_date": "2026-11-02",
        "reference_close": 1.08,
        "price_basis": "raw",
        "completed_horizons": set(),
    }
    row = {
        item["horizon_sessions"]: item
        for item in evaluate_decision(
            series_unknown,
            code_bars=code,
            benchmark_bars=bench,
            as_of=dt.date(2026, 11, 3),
            code_price_basis="not_provided",
        )
    }[1]
    assert row["fill_status"] == "filled"
    assert row["details"]["price_basis"] == "raw"


def test_reference_conflict_is_not_recorded_as_a_retained_limit_down_position():
    """Entry basis conflict must win over a sealed limit-down exit on that horizon.

    Same exit shape as the sealed-limit-down contract, but the decision-day close
    disagrees with the stored reference. That contract remains the matching control.
    """
    decision = {"decision_id": 1, "decision_date": "2026-11-02", "reference_close": 1.0, "completed_horizons": set()}
    code = [
        _bar(dt.date(2026, 11, 2), 1.15, 1.20, 1.22, 1.12),
        _bar(dt.date(2026, 11, 3), 1.0, 1.02),
        _bar(dt.date(2026, 11, 4), 1.01, 1.01),
        _bar(dt.date(2026, 11, 5), 0.90, 0.90, 0.90, 0.90),
        _bar(dt.date(2026, 11, 6), 0.80, 0.80),
    ]
    bench = [_bar(row.date, 1.0, 1.0) for row in code]
    row = {
        item["horizon_sessions"]: item
        for item in evaluate_decision(decision, code_bars=code, benchmark_bars=bench, as_of=dt.date(2026, 11, 6))
    }[3]
    details = row.get("details") or {}
    assert row["fill_status"] == "uncertain"
    assert row["fill_status"] != "filled"
    assert row["fill_reason"] == PRICE_BASIS_CONFLICT_REASON
    assert row["fill_reason"] != "limit_down_no_executable_liquidity"
    assert row["net_return"] is None
    assert details.get("position_retained") is not True
    assert details.get("unrealized_return") is None
    assert "reference_close_mismatch" in (details.get("conflict_kinds") or [])
    assert details.get("compared_close") == 1.20
    assert details.get("compared_bar_rule") == "decision_date_close"


BASIS_DAY = dt.date(2026, 11, 2)


def test_evaluate_pending_uses_stored_reference_close_against_code_bars(engine):
    """Production path: no price_basis column, but the stored close still blocks a fill."""
    code, bench = _shared_basis_quotes()
    fetcher = _Fetcher({"159915": code, "510300": bench})
    with Session(engine) as session:
        session.execute(delete(EodRun).where(EodRun.decision_date == BASIS_DAY))
        decision_id = _seed_run(session, BASIS_DAY, "159915", "allowed", "ok", 1.0)
        stored = session.get(TargetDecision, decision_id)
        assert stored is not None
        stored.risk_action = "allowed"
        for day in (BASIS_DAY, dt.date(2026, 11, 3), dt.date(2026, 11, 4), dt.date(2026, 11, 5)):
            session.merge(TradingDay(origin="qp", date=day, is_open=True, source="contract-basis"))
        session.commit()
        summary = evaluate_pending(session, as_of=dt.date(2026, 11, 5), fetcher=fetcher, decision_date=BASIS_DAY)
        session.commit()
        rows = list(
            session.scalars(
                select(DecisionOutcome)
                .where(DecisionOutcome.decision_id == decision_id)
                .order_by(DecisionOutcome.horizon_sessions)
            )
        )
        persisted = [
            {
                "horizon": row.horizon_sessions,
                "fill_status": row.fill_status,
                "net_return": None if row.net_return is None else float(row.net_return),
                "fill_reason": row.fill_reason,
                "conflict_kinds": list((row.details or {}).get("conflict_kinds") or []),
                "compared_bar_rule": (row.details or {}).get("compared_bar_rule"),
            }
            for row in rows
        ]
        session.execute(delete(EodRun).where(EodRun.decision_date == BASIS_DAY))
        session.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.source == "contract-basis"))
        session.commit()
    assert summary["failed"] == 0 and summary["inserted"] >= 1
    assert persisted
    assert {item["horizon"] for item in persisted} >= {1, 3}
    assert all(item["fill_status"] == "uncertain" for item in persisted)
    assert all(item["fill_status"] != "filled" for item in persisted)
    assert all(item["net_return"] is None for item in persisted)
    assert {item["fill_reason"] for item in persisted} == {PRICE_BASIS_CONFLICT_REASON}
    assert all("reference_close_mismatch" in item["conflict_kinds"] for item in persisted)
    assert all(item["compared_bar_rule"] == "decision_date_close" for item in persisted)


def _cleanup_outcomes(session: Session) -> None:
    session.execute(delete(EodRun).where(EodRun.decision_date == OUTCOME_DAY))


@pytest.mark.parametrize("state", ["data_failed", "no_trigger"])
def test_non_signal_prior_bar_is_not_an_executable_fill(engine, state: str):
    sessions = _business_days(OUTCOME_DAY + dt.timedelta(days=1), 4)
    code = [_bar(OUTCOME_DAY, 1.0, 1.0)]
    code.append(_bar(sessions[0], 1.0, 1.02))
    code.append(_bar(sessions[1], 1.02, 1.05))
    code.append(_bar(sessions[2], 1.05, 1.08))
    bench = [_bar(day, 1.0, 1.0) for day in [OUTCOME_DAY, *sessions]]
    fetcher = _Fetcher({"512690": code, "510300": bench})
    with Session(engine) as session:
        _cleanup_outcomes(session)
        decision_id = _seed_run(session, OUTCOME_DAY, "512690", state, "ok", None)
        for day in (OUTCOME_DAY, *sessions):
            session.merge(TradingDay(origin="qp", date=day, is_open=True, source="contract-outcome"))
        session.commit()
        evaluate_pending(session, as_of=sessions[2], fetcher=fetcher, decision_date=OUTCOME_DAY)
        session.commit()
        outcome = session.scalar(
            select(DecisionOutcome).where(
                DecisionOutcome.decision_id == decision_id,
                DecisionOutcome.horizon_sessions == 1,
            )
        )
        view = _executable_view(
            None if outcome is None else outcome.fill_status,
            None if outcome is None or outcome.net_return is None else float(outcome.net_return),
            None if outcome is None else outcome.details,
        )
        actual = {
            "sample_retained": outcome is not None,
            "return_role": view["return_role"],
            "executable_net_return": view["executable_net_return"],
        }
        _cleanup_outcomes(session)
        session.execute(
            delete(TradingDay).where(
                TradingDay.origin == "qp",
                TradingDay.source == "contract-outcome",
                TradingDay.date.in_([OUTCOME_DAY, *sessions]),
            )
        )
        session.commit()
    _same(
        f"{state} is not an executable fill",
        {"sample_retained": True, "return_role": "research_counterfactual", "executable_net_return": None},
        actual,
    )
