"""Rule shadow (M13): forward-test an experimental rule beside the live one.

``qp-swing.v2`` is the daily volume breakout above MA60 with 2x volume (R4b in
the offline backtest). Its signals and outcomes live in dedicated tables —
never in ``target_decision``, the record chain or notifications. The live risk
level is copied into ``detail``/``risk_level`` so gated and ungated variants can
be compared later.
"""

from __future__ import annotations

import datetime as dt
import math
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from decimal import ROUND_HALF_UP, Decimal
from itertools import groupby
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from qp.market.kline import DailyBar, KlineFetcher, KlineResult
from qp.market.trading_calendar import list_open_days, weekday_gaps
from qp.models.market import TradingDay
from qp.models.signals import RuleShadowOutcome, RuleShadowSignal, TargetDecision
from qp.signals.chain_base import lock_scheduled_day, scheduled_run
from qp.signals.entry_basis import entry_conflict, entry_gaps
from qp.signals.eod import now_cst
from qp.signals.indicators import MA_LONG, VOLUME_WINDOW, Bar, volume_breakout
from qp.signals.outcomes import (
    DEFAULT_HISTORY_DAYS,
    DETAIL_LIMIT,
    HORIZONS,
    WINDOW_CALENDAR,
    OutcomeSettings,
    calendar_coverage,
    evaluate_decision,
    normalise_bars,
)
from qp.signals.return_roles import COUNTERFACTUAL_UNGATED, stamp
from qp.signals.shadow_quotes import Series, SettlementWindow, fetch_series, select_series, settlement_window
from qp.signals.universe import TARGETS, Target

V2_RULE = "qp-swing.v2"
# Rule version is part of both the unique signal key and the cooldown lookup.
# Replays must never claim a future timer's key, even on the same decision day.
V2_REPLAY_RULE = f"{V2_RULE}.replay"
V2_SIGNAL_TYPE = "volume_breakout_ma60_2x"
V2_VOLUME_RATIO = 2.0
COOLDOWN_SESSIONS = 5


def generation_ok(result: dict[str, Any]) -> bool:
    """Coverage is independent of whether the breakout fired."""
    return (
        result.get("ok") is not False
        and not result.get("blocked")
        and not result.get("skipped")
        and bool(result.get("expected"))
        and result.get("checked") == result["expected"]
        and not any(result.get(k) for k in ("failed", "no_bar", "insufficient_history", "invalid_volume", "issues"))
    )


def _scan_target(
    fetcher: Any,
    code: str,
    day: dt.date,
    frames: Mapping[str, KlineResult | list[DailyBar]] | None,
    window: list[dt.date],
) -> tuple[bool, dict[str, Any], dict[str, Any]]:
    """Try whole series in source order. A stale or unusable series is not a negative signal."""
    if frames is not None:
        # Older offline callers supply bare bars. Preserve their scan path
        # without inventing a price basis for later settlement.
        frame = frames.get(code)
        results = [KlineResult(bars=frame, source="frame") if isinstance(frame, list) else frame or KlineResult()]
    elif hasattr(fetcher, "iter_series"):
        results = fetcher.iter_series(code)
    else:
        results = [fetcher.get(code)]
    issue: dict[str, Any] = {"code": code, "reason": "no_bar"}
    for result in results:
        bars = normalise_bars(result.bars, as_of=day)
        if not bars:
            continue
        source = getattr(result, "source", "")
        if bars[-1].date != day:
            if issue["reason"] == "no_bar":
                issue.update(source=source, latest=bars[-1].date.isoformat())
            continue
        # volume_breakout requires five warm-up rows beyond MA60. Only the
        # current and previous 20 volumes enter its ratio.
        if len(bars) < MA_LONG + 5:
            issue = {"code": code, "reason": "insufficient_history", "rows": len(bars), "source": source}
            continue
        if window and [bar.date for bar in bars[-len(window) :]] != window:
            issue = {"code": code, "reason": "insufficient_history", "source": source, "error": "session_mismatch"}
            continue
        volumes = (bar.volume for bar in bars[-(VOLUME_WINDOW + 1) :])
        if any(v is None or not math.isfinite(v) or v <= 0 for v in volumes):
            issue = {"code": code, "reason": "invalid_volume", "source": source}
            continue
        triggered, diag = volume_breakout(_to_bars(bars), ratio=V2_VOLUME_RATIO)
        if diag["close"] is None or diag["volume_ratio"] is None or not math.isfinite(diag["volume_ratio"]):
            issue = {"code": code, "reason": "failed", "source": source}
            continue
        detail: dict[str, Any] = dict(diag)
        if getattr(result, "price_basis", None):
            detail["price_basis"] = result.price_basis
        if source:
            detail["quote_source"] = source
        return triggered, detail, {}
    return False, {}, issue


def _to_bars(rows: Sequence[Any]) -> list[Bar]:
    return [
        Bar(
            row.date,
            close=float(row.close),
            open=float(row.open),
            high=float(row.high),
            low=float(row.low),
            volume=float(row.volume) if row.volume is not None else None,
        )
        for row in rows
    ]


def _cooldown_ok(session: Session, *, rule_version: str, code: str, day: dt.date) -> bool:
    last = session.scalar(
        select(func.max(RuleShadowSignal.decision_date)).where(
            RuleShadowSignal.rule_version == rule_version,
            RuleShadowSignal.code == code,
            RuleShadowSignal.decision_date < day,
        )
    )
    if last is None:
        return True
    sessions = (
        session.scalar(
            select(func.count())
            .select_from(TradingDay)
            .where(
                TradingDay.origin == "qp", TradingDay.is_open.is_(True), TradingDay.date > last, TradingDay.date <= day
            )
        )
        or 0
    )
    return int(sessions) >= COOLDOWN_SESSIONS


def _stored_price(close: float) -> Decimal:
    """PostgreSQL NUMERIC(18, 4) rounds halfway values away from zero."""
    return Decimal(str(close)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def generate(
    session: Session,
    *,
    day: dt.date,
    eod_run_id: int | None = None,
    generation_job_id: int | None = None,
    fetcher: Any | None = None,
    frames: Mapping[str, KlineResult | list[DailyBar]] | None = None,
    targets: Sequence[Target] = TARGETS,
    rule_version: str = V2_RULE,
    manual_replay: bool = False,
) -> dict[str, Any]:
    """Insert one day's v2 signals (idempotent, 5-session cooldown per code)."""
    if manual_replay and rule_version == V2_RULE:
        rule_version = V2_REPLAY_RULE
    fetcher = fetcher or KlineFetcher(days=DEFAULT_HISTORY_DAYS)
    gated = eod_run_id is not None
    if eod_run_id is None:  # Offline backfills and jobs with gates disabled.
        run = scheduled_run(session, day)
        eod_run_id = run.run_id if run else None
    risk = dict(
        session.execute(
            select(TargetDecision.code, TargetDecision.risk_level).where(
                TargetDecision.decision_date == day, TargetDecision.run_id == eod_run_id
            )
        )
        .tuples()
        .all()
    )
    summary: dict[str, Any] = {
        "day": day.isoformat(),
        "rule_version": rule_version,
        "expected": len(targets),
        "checked": 0,
        "triggered": 0,
        "inserted": 0,
        "skipped_cooldown": 0,
        "no_bar": 0,
        "insufficient_history": 0,
        "invalid_volume": 0,
        "failed": 0,
        "issues": [],
    }
    evidence: dict[str, dict[str, Any]] = {}
    # Both MA60 values must use consecutive sessions, even if a source dropped
    # a malformed interior quote and still returned hundreds of older rows.
    window = []
    if gated or manual_replay:
        window = list_open_days(
            session, start=day - dt.timedelta(days=120), end=day, limit=MA_LONG + 1, descending=True
        )[::-1]
        if len(window) != MA_LONG + 1 or window[-1] != day or weekday_gaps(session, start=window[0], as_of=day):
            # A shorter calendar would silently shorten the date comparison in _scan_target.
            summary["blocked"] = "rule_shadow_incomplete_calendar"
            summary["calendar_sessions"] = len(window)
            return summary
    # A replay shares a cooldown history across batches. Prevent two writers
    # from accepting conflicting dates before either can see the other.
    scheduled: list[tuple[Target, dict[str, Any]]] = []
    if manual_replay:
        session.execute(select(func.pg_advisory_xact_lock(20819, func.hashtext(rule_version))))
    for target in targets:
        try:
            triggered, diag, issue = _scan_target(fetcher, target.code, day, frames, window)
        except Exception as exc:
            issue = {"code": target.code, "reason": "failed", "error": type(exc).__name__}
        if issue:
            summary[issue["reason"]] += 1
            summary["issues"].append(issue)
            continue
        summary["checked"] += 1
        if not triggered:
            continue
        summary["triggered"] += 1
        if not _cooldown_ok(session, rule_version=rule_version, code=target.code, day=day):
            summary["skipped_cooldown"] += 1
            continue
        if manual_replay:
            # A repeat of an existing key is harmless. Inserting a new
            # earlier key can invalidate later cooldown decisions.
            following = session.scalar(
                select(func.min(RuleShadowSignal.decision_date)).where(
                    RuleShadowSignal.rule_version == rule_version,
                    RuleShadowSignal.code == target.code,
                    RuleShadowSignal.decision_date >= day,
                )
            )
            if following is not None and following > day:
                summary.update(
                    blocked="rule_shadow_replay_out_of_order", code=target.code, later_day=following.isoformat()
                )
                return summary
        scheduled.append((target, diag))
    if manual_replay and not generation_ok(summary):
        summary["blocked"] = "rule_shadow_incomplete_coverage"
        return summary
    for target, diag in scheduled:
        detail: dict[str, Any] = dict(diag)
        if manual_replay:
            detail["manual_replay"] = True
        else:
            detail.pop("quote_source", None)
        detail.update({"rule": rule_version, "volume_threshold": V2_VOLUME_RATIO, "risk_level": risk.get(target.code)})
        if gated:
            detail["eod_run_id"] = eod_run_id
            evidence[target.code] = detail.copy()
            # Only a fresh insert can claim this timer as its original producer.
            if generation_job_id is not None:
                detail["generation_job_id"] = generation_job_id
        stmt = (
            pg_insert(RuleShadowSignal)
            .values(
                rule_version=rule_version,
                signal_type=V2_SIGNAL_TYPE,
                decision_date=day,
                code=target.code,
                name=target.name,
                sector=target.sector,
                reference_close=_stored_price(diag["close"]),
                volume_ratio=diag.get("volume_ratio"),
                risk_level=risk.get(target.code),
                detail=detail,
            )
            .on_conflict_do_nothing(index_elements=["rule_version", "decision_date", "code", "signal_type"])
            .returning(RuleShadowSignal.id)
        )
        if session.execute(stmt).first() is not None:
            summary["inserted"] += 1
    if (gated or manual_replay) and not generation_ok(summary):
        summary["blocked"] = "rule_shadow_incomplete_coverage"
        return summary
    if gated:
        # A backfill can predate today's EOD. Only enrich matching evidence,
        # never retarget measurements or outcomes from a different signal.
        lock_scheduled_day(session, day, shared=True)
        run = scheduled_run(session, day)
        if run is None or run.run_id != eod_run_id or run.status != "success":
            summary["blocked"] = "superseded_eod"
            return summary
        samples = session.scalars(
            select(RuleShadowSignal)
            .where(
                RuleShadowSignal.rule_version == rule_version,
                RuleShadowSignal.decision_date == day,
                RuleShadowSignal.signal_type == V2_SIGNAL_TYPE,
                RuleShadowSignal.code.in_([target.code for target in targets]),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        for sample in samples:
            expected = evidence.get(sample.code)
            if (
                not expected
                or expected["risk_level"] is None
                or sample.reference_close is None
                or sample.volume_ratio is None
                or Decimal(str(sample.reference_close)) != _stored_price(expected["close"])
                or float(sample.volume_ratio) != expected["volume_ratio"]
                or sample.risk_level not in (None, expected["risk_level"])
                or any(
                    sample.detail.get(key) != value
                    for key, value in expected.items()
                    if key not in ("risk_level", "eod_run_id", "price_basis") or sample.detail.get(key) is not None
                )
            ):
                summary["blocked"] = "rule_shadow_evidence_conflict"
                summary.setdefault("conflicts", []).append(sample.code)
                continue
            if sample.risk_level is None or sample.detail.get("eod_run_id") is None:
                sample.risk_level = expected["risk_level"]
                sample.detail = {**sample.detail, **expected}
                summary["bound"] = summary.get("bound", 0) + 1
    return summary


def backfill(
    session: Session,
    *,
    since: dt.date,
    until: dt.date | None = None,
    fetcher: Any | None = None,
    targets: Sequence[Target] = TARGETS,
    rule_version: str = V2_REPLAY_RULE,
) -> dict[str, Any]:
    """Replay complete sessions in an isolated namespace, atomically across days."""
    until = until or now_cst().date()
    if rule_version == V2_RULE:
        rule_version = V2_REPLAY_RULE
    days = list_open_days(session, start=since, end=until)
    totals: dict[str, Any] = {
        "rule_version": rule_version,
        "days": len(days),
        "checked": 0,
        "expected": len(days) * len(targets),
        "inserted": 0,
        "skipped_cooldown": 0,
        "no_bar": 0,
        "insufficient_history": 0,
        "invalid_volume": 0,
        "failed": 0,
        "details": [],
    }
    # A missing final weekday would be invisible to per-session checks.
    if not days:
        return {**totals, "blocked": "no_open_sessions"}
    holes = weekday_gaps(session, start=since - dt.timedelta(days=1), as_of=until)
    if holes:
        return {
            **totals,
            "blocked": "rule_shadow_incomplete_calendar",
            "calendar_holes": [day.isoformat() for day in holes[:DETAIL_LIMIT]],
        }
    fetcher = fetcher or KlineFetcher(days=DEFAULT_HISTORY_DAYS)
    frames: dict[str, KlineResult] = {}
    for target in targets:
        try:
            frames[target.code] = fetcher.get(target.code)
        except Exception:
            continue
    with session.begin_nested() as replay:
        for day in days:
            out = generate(
                session, day=day, frames=frames, targets=targets, rule_version=rule_version, manual_replay=True
            )
            for key in (
                "checked",
                "inserted",
                "skipped_cooldown",
                "no_bar",
                "insufficient_history",
                "invalid_volume",
                "failed",
            ):
                totals[key] += out[key]
            if not generation_ok(out):
                replay.rollback()
                totals.update(
                    inserted=0, details=[], blocked=out["blocked"], failed_day=out["day"], issues=out["issues"]
                )
                break
            if out["inserted"]:
                totals["details"].append({"day": out["day"], "inserted": out["inserted"]})
    return totals


def _incomplete_samples(session: Session, *, as_of: dt.date, rule_version: str) -> dict[int, tuple[dt.date, set[int]]]:
    """Check only supported horizons. A sample cannot mature on its decision day."""
    rows = session.execute(
        select(
            RuleShadowSignal.id,
            RuleShadowSignal.decision_date,
            func.array_agg(RuleShadowOutcome.horizon_sessions),
        )
        .outerjoin(
            RuleShadowOutcome,
            and_(
                RuleShadowOutcome.signal_id == RuleShadowSignal.id,
                RuleShadowOutcome.horizon_sessions.in_(HORIZONS),
            ),
        )
        .where(RuleShadowSignal.rule_version == rule_version, RuleShadowSignal.decision_date < as_of)
        .group_by(RuleShadowSignal.id)
        .having(func.count(RuleShadowOutcome.id) < len(HORIZONS))
        .order_by(RuleShadowSignal.decision_date, RuleShadowSignal.code)
    )
    return {sid: (day, set(HORIZONS).difference(completed)) for sid, day, completed in rows}


def collection_ok(result: dict[str, Any]) -> bool:
    """A quote from the benchmark alone does not prove the due windows settled."""
    return (
        result.get("ok") is not False
        and result.get("benchmark_ok") is True
        and not any(
            result.get(key) for key in ("failed", "waiting_data", "data_gap_count", "remaining", "entry_conflicts")
        )
    )


def _persist(session: Session, rows: list[dict[str, Any]]) -> dict[int, str]:
    inserted: dict[int, str] = {}
    for row in rows:
        payload = {
            "signal_id": row["decision_id"],
            "horizon_sessions": row["horizon_sessions"],
            "entry_date": row["entry_date"],
            "exit_date": row["exit_date"],
            "entry_price": row["entry_price"],
            "exit_price": row["exit_price"],
            "gross_return": row["gross_return"],
            "net_return": row["net_return"],
            "benchmark_return": row["benchmark_return"],
            "excess_return": row["excess_return"],
            "fill_status": row["fill_status"],
            "fill_reason": row["fill_reason"],
            "return_convention": row.get("return_convention") or row["details"].get("return_convention"),
            "details": row["details"],
        }
        stmt = (
            pg_insert(RuleShadowOutcome)
            .values(**payload)
            .on_conflict_do_nothing(index_elements=["signal_id", "horizon_sessions"])
            .returning(RuleShadowOutcome.horizon_sessions)
        )
        if session.execute(stmt).first() is not None:
            inserted[int(row["horizon_sessions"])] = str(row["fill_status"])
    return inserted


def collect(
    session: Session,
    *,
    as_of: dt.date | None = None,
    limit: int = 500,
    fetcher: Any | None = None,
    settings: OutcomeSettings | None = None,
    rule_version: str = V2_RULE,
) -> dict[str, Any]:
    """Record matured forward returns for rule-shadow signals; idempotent."""
    settings = settings or OutcomeSettings()
    as_of = as_of or now_cst().date()
    fetcher = fetcher or KlineFetcher(days=DEFAULT_HISTORY_DAYS)
    candidates = _incomplete_samples(session, as_of=as_of, rule_version=rule_version)
    settled = session.execute(
        select(
            RuleShadowOutcome.signal_id,
            RuleShadowOutcome.entry_date,
            RuleShadowOutcome.entry_price,
            RuleShadowOutcome.fill_status,
            RuleShadowOutcome.fill_reason,
        )
        .join(RuleShadowSignal, RuleShadowSignal.id == RuleShadowOutcome.signal_id)
        .where(
            RuleShadowSignal.rule_version == rule_version,
            RuleShadowSignal.decision_date < as_of,
            RuleShadowOutcome.horizon_sessions.in_(HORIZONS),
        )
        .order_by(RuleShadowOutcome.signal_id)
    ).mappings()
    conflicts = [sid for sid, rows in groupby(settled, key=lambda row: row["signal_id"]) if entry_conflict(rows)]
    summary: dict[str, Any] = {
        "entry_conflicts": len(conflicts),
        "entry_conflict_ids": conflicts[:DETAIL_LIMIT],
        "rule_version": rule_version,
        "checked": 0,
        "inserted": 0,
        "due": 0,
        "remaining": 0,
        "not_mature": 0,
        "waiting_data": 0,
        "unfilled": 0,
        "uncertain": 0,
        "failed": 0,
        "failures": [],
        "benchmark_ok": False,
        "benchmark_code": settings.benchmark_code,
        "benchmark_source": None,
        "benchmark_attempts": [],
        "benchmark_error": None,
        "as_of": as_of.isoformat(),
        "window_basis": None,
        "invalid_bars": [],
        "invalid_bar_count": 0,
        "data_gaps": [],
        "data_gap_count": 0,
    }
    coverage, sessions, holes = calendar_coverage(
        session, decision_dates=(day for day, _ in candidates.values()), as_of=as_of
    )
    if coverage in ("missing", "incomplete"):
        summary["ok"] = False
        summary["skipped"] = f"trading_calendar_{coverage}"
        if holes:
            summary["calendar_holes"] = [day.isoformat() for day in holes[:DETAIL_LIMIT]]
        return summary

    # Count every missing maturity before applying the per-run sample budget.
    windows: dict[int, SettlementWindow] = {}
    for sid, (day, outstanding) in candidates.items():
        start = bisect_right(sessions, day)
        window = settlement_window(day, sessions[start : start + max(HORIZONS)], outstanding)
        if window is None:
            summary["not_mature"] += 1
            continue
        summary["due"] += len(window.exits)
        if len(windows) < max(1, int(limit)):
            windows[sid] = window
    if not windows:
        summary["benchmark_ok"] = True
        summary["ok"] = collection_ok(summary)
        return summary
    summary["remaining"] = summary["due"]
    summary["window_basis"] = WINDOW_CALENDAR
    pending = list(
        session.scalars(
            select(RuleShadowSignal)
            .where(RuleShadowSignal.id.in_(list(windows)))
            .order_by(RuleShadowSignal.decision_date, RuleShadowSignal.code)
        )
    )

    # A retry must use the same entry as the horizons already recorded for this signal.
    prior: dict[int, set[tuple[dt.date, Decimal]]] = {}
    for sid, entry_date, price in session.execute(
        select(RuleShadowOutcome.signal_id, RuleShadowOutcome.entry_date, RuleShadowOutcome.entry_price).where(
            RuleShadowOutcome.signal_id.in_(list(windows)), RuleShadowOutcome.horizon_sessions.in_(HORIZONS)
        )
    ):
        if entry_date is not None and price is not None:
            prior.setdefault(sid, set()).add((entry_date, Decimal(str(price))))

    needed: dict[str, set[dt.date]] = {settings.benchmark_code: set()}
    known: dict[str, dict[dt.date, Decimal | None]] = {}
    for signal in pending:
        window = windows[signal.id]
        needed[settings.benchmark_code].update(window.benchmark_dates)
        needed.setdefault(signal.code, set()).update(window.target_dates)
        prices = known.setdefault(signal.code, {})
        prices.setdefault(window.entry, None)
        prices.update(prior.get(signal.id, set()))

    invalid: list[dict[str, Any]] = []
    frames: dict[str, tuple[list[Series], list[dict]]] = {}

    def quotes(code: str) -> tuple[list[Series], list[dict]]:
        if code not in frames:
            frames[code] = fetch_series(fetcher, code, needed[code], as_of, invalid, known.get(code))
        return frames[code]

    try:
        benchmarks, summary["benchmark_attempts"] = quotes(settings.benchmark_code)
    except Exception as exc:
        benchmarks = []
        summary["benchmark_error"] = type(exc).__name__
    if not benchmarks:
        summary["ok"] = False
        summary["failed"] = len(pending)
        summary["invalid_bars"] = invalid[:DETAIL_LIMIT]
        summary["invalid_bar_count"] = len(invalid)
        return summary
    summary["benchmark_ok"] = True
    benchmark_sources: set[str] = set()
    all_gaps: list[dict[str, Any]] = []
    for signal in pending:
        summary["checked"] += 1
        stage = "fetch"
        try:
            series, attempts = quotes(signal.code)
            if not series:
                summary["failed"] += 1
                if len(summary["failures"]) < DETAIL_LIMIT:
                    summary["failures"].append(
                        {
                            "signal_id": signal.id,
                            "code": signal.code,
                            "stage": stage,
                            "error": "no_target_bars",
                            "attempts": attempts,
                        }
                    )
                continue
            stage = "evaluate"
            window = windows[signal.id]
            entry, due = window.entry, window.exits
            gaps: list[dict[str, Any]] = []
            frame = select_series(series, window, prior.get(signal.id, set()), gaps)
            # Keep each trade on one series, including when the ETF is itself the benchmark.
            benchmark = (
                frame
                if signal.code == settings.benchmark_code
                else max(benchmarks, key=lambda item: (entry in item.opens, len(set(due.values()) & item.opens.keys())))
            )
            benchmark_sources.add(benchmark.source)
            deferred = {gap["horizon"] for gap in gaps}
            payload = {
                "decision_id": signal.id,
                "decision_date": signal.decision_date,
                "reference_close": (float(signal.reference_close) if signal.reference_close is not None else None),
                "price_basis": (signal.detail or {}).get("price_basis"),
                "require_price_basis": rule_version == V2_REPLAY_RULE
                or (signal.detail or {}).get("manual_replay") is True,
                "completed_horizons": set(HORIZONS).difference(due) | deferred,
            }
            outcomes = evaluate_decision(
                payload,
                code_bars=frame.bars,
                code_price_basis=frame.price_basis,
                benchmark_bars=benchmark.bars,
                as_of=as_of,
                settings=settings,
                sessions=sessions,
                code_rejections=frame.rejections,
                benchmark_rejections=benchmark.rejections,
                data_gaps=gaps,
            )
            if outcomes:
                # A concurrent retry can have settled another horizon while quotes
                # were in flight. Serialize writers before checking the final facts.
                session.execute(select(RuleShadowSignal.id).where(RuleShadowSignal.id == signal.id).with_for_update())
                recorded = session.scalars(
                    select(RuleShadowOutcome).where(
                        RuleShadowOutcome.signal_id == signal.id, RuleShadowOutcome.horizon_sessions.in_(HORIZONS)
                    )
                )
                if entry_conflict([*recorded, *outcomes]):
                    gaps.extend(entry_gaps(outcomes))
                    outcomes = []
            for gap in gaps:
                gap.update({"decision_id": signal.id, "code": signal.code})
            all_gaps.extend(gaps)
            if gaps:
                summary["waiting_data"] += 1
            if not outcomes:
                continue
            for row in outcomes:
                row["details"] = stamp(row.get("details"), COUNTERFACTUAL_UNGATED)
            stage = "persist"
            with session.begin_nested():
                inserted = _persist(session, outcomes)
            # A conflict on the unique key also proves that horizon was already recorded.
            summary["remaining"] -= len(outcomes)
            summary["inserted"] += len(inserted)
            summary["unfilled"] += sum(status == "unfilled" for status in inserted.values())
            summary["uncertain"] += sum(status == "uncertain" for status in inserted.values())
        except Exception as exc:
            summary["failed"] += 1
            if len(summary["failures"]) < DETAIL_LIMIT:
                summary["failures"].append(
                    {"signal_id": signal.id, "code": signal.code, "stage": stage, "error": type(exc).__name__}
                )
    summary["benchmark_source"] = ",".join(sorted(benchmark_sources)) or None
    summary["invalid_bars"] = invalid[:DETAIL_LIMIT]
    summary["invalid_bar_count"] = len(invalid)
    summary["data_gaps"] = all_gaps[:DETAIL_LIMIT]
    summary["data_gap_count"] = len(all_gaps)
    summary["ok"] = collection_ok(summary)
    return summary


def summary(session: Session, rule_version: str = V2_RULE) -> dict[str, Any]:
    samples = (
        session.scalar(
            select(func.count()).select_from(RuleShadowSignal).where(RuleShadowSignal.rule_version == rule_version)
        )
        or 0
    )
    outcomes = (
        session.scalar(
            select(func.count())
            .select_from(RuleShadowOutcome)
            .join(RuleShadowSignal, RuleShadowSignal.id == RuleShadowOutcome.signal_id)
            .where(RuleShadowSignal.rule_version == rule_version)
        )
        or 0
    )
    last = session.scalar(
        select(func.max(RuleShadowSignal.decision_date)).where(RuleShadowSignal.rule_version == rule_version)
    )
    return {
        "rule_version": rule_version,
        "samples": int(samples),
        "outcomes": int(outcomes),
        "last_sample_date": last.isoformat() if last else None,
        "return_role": "counterfactual_ungated",
        "executable": False,
    }
