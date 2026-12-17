"""Rule shadow (M13): forward-test an experimental rule beside the live one.

``qp-swing.v2`` is the daily volume breakout above MA60 with 2x volume (R4b in
the offline backtest). Its signals and outcomes live in dedicated tables —
never in ``target_decision``, the record chain or notifications. The live risk
level is copied into ``detail``/``risk_level`` so gated and ungated variants can
be compared later.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from qp.market.kline import KlineFetcher
from qp.models.market import TradingDay
from qp.models.signals import RuleShadowOutcome, RuleShadowSignal, TargetDecision
from qp.signals.chain_base import lock_scheduled_day, scheduled_run
from qp.signals.eod import now_cst
from qp.signals.indicators import Bar, volume_breakout
from qp.signals.outcomes import (
    DEFAULT_HISTORY_DAYS,
    DETAIL_LIMIT,
    HORIZONS,
    WINDOW_CALENDAR,
    OutcomeSettings,
    calendar_coverage,
    evaluate_decision,
    frame_for,
    normalise_bars,
    rejection_map,
)
from qp.signals.return_roles import COUNTERFACTUAL_UNGATED, stamp
from qp.signals.universe import TARGETS, Target

V2_RULE = "qp-swing.v2"
V2_SIGNAL_TYPE = "volume_breakout_ma60_2x"
V2_VOLUME_RATIO = 2.0
COOLDOWN_SESSIONS = 5


def _bars_for(fetcher: Any, code: str, as_of: dt.date) -> list[Any]:
    return normalise_bars(fetcher.get(code).bars, as_of=as_of)


def _to_bars(rows: Sequence[Any]) -> list[Bar]:
    return [
        Bar(
            row.date,
            close=float(row.close),
            open=float(row.open),
            high=float(row.high),
            low=float(row.low),
            volume=float(row.volume),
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
    fetcher: Any | None = None,
    frames: dict[str, list[Any]] | None = None,
    targets: Sequence[Target] = TARGETS,
    rule_version: str = V2_RULE,
) -> dict[str, Any]:
    """Insert one day's v2 signals (idempotent, 5-session cooldown per code)."""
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
        "checked": 0,
        "inserted": 0,
        "skipped_cooldown": 0,
        "no_bar": 0,
        "failed": 0,
    }
    evidence: dict[str, dict[str, Any]] = {}
    for target in targets:
        try:
            bars = frames.get(target.code) if frames is not None else None
            bars = [b for b in bars if b.date <= day] if bars is not None else _bars_for(fetcher, target.code, day)
        except Exception:
            summary["failed"] += 1
            continue
        if not bars or bars[-1].date != day:
            summary["no_bar"] += 1
            continue
        summary["checked"] += 1
        triggered, diag = volume_breakout(_to_bars(bars), ratio=V2_VOLUME_RATIO)
        if not triggered or diag["close"] is None:
            continue
        if not _cooldown_ok(session, rule_version=rule_version, code=target.code, day=day):
            summary["skipped_cooldown"] += 1
            continue
        detail: dict[str, Any] = dict(diag)
        detail.update({"rule": rule_version, "volume_threshold": V2_VOLUME_RATIO, "risk_level": risk.get(target.code)})
        if gated:
            detail["eod_run_id"] = eod_run_id
            evidence[target.code] = detail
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
                    if key not in ("risk_level", "eod_run_id") or sample.detail.get(key) is not None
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
    rule_version: str = V2_RULE,
) -> dict[str, Any]:
    """Fetch bars once and replay every open day in the range."""
    until = until or now_cst().date()
    fetcher = fetcher or KlineFetcher(days=DEFAULT_HISTORY_DAYS)
    frames: dict[str, list[Any]] = {}
    for target in targets:
        try:
            frames[target.code] = normalise_bars(fetcher.get(target.code).bars, as_of=until)
        except Exception:
            continue
    days = list(
        session.scalars(
            select(TradingDay.date)
            .where(
                TradingDay.origin == "qp",
                TradingDay.is_open.is_(True),
                TradingDay.date >= since,
                TradingDay.date <= until,
            )
            .order_by(TradingDay.date)
        )
    )
    totals: dict[str, Any] = {
        "days": len(days),
        "inserted": 0,
        "skipped_cooldown": 0,
        "no_bar": 0,
        "failed": 0,
        "details": [],
    }
    for day in days:
        out = generate(session, day=day, frames=frames, targets=targets, rule_version=rule_version)
        totals["inserted"] += out["inserted"]
        totals["skipped_cooldown"] += out["skipped_cooldown"]
        totals["no_bar"] += out["no_bar"]
        totals["failed"] += out["failed"]
        if out["inserted"]:
            totals["details"].append({"day": out["day"], "inserted": out["inserted"]})
    return totals


def _pending(session: Session, *, as_of: dt.date, limit: int, rule_version: str) -> list[RuleShadowSignal]:
    counts = (
        select(RuleShadowOutcome.signal_id.label("signal_id"), func.count().label("n"))
        .group_by(RuleShadowOutcome.signal_id)
        .subquery()
    )
    rows = list(
        session.execute(
            select(RuleShadowSignal)
            .outerjoin(counts, counts.c.signal_id == RuleShadowSignal.id)
            .where(func.coalesce(counts.c.n, 0) < len(HORIZONS), RuleShadowSignal.rule_version == rule_version)
            .order_by(RuleShadowSignal.decision_date, RuleShadowSignal.code)
            .limit(5000)
        ).scalars()
    )
    if not rows:
        return []
    completed: dict[int, set[int]] = {}
    for signal_id, horizon in session.execute(
        select(RuleShadowOutcome.signal_id, RuleShadowOutcome.horizon_sessions).where(
            RuleShadowOutcome.signal_id.in_([row.id for row in rows])
        )
    ):
        completed.setdefault(int(signal_id), set()).add(int(horizon))
    start = min(row.decision_date for row in rows)
    days = list(
        session.scalars(
            select(TradingDay.date)
            .where(
                TradingDay.origin == "qp",
                TradingDay.is_open.is_(True),
                TradingDay.date > start,
                TradingDay.date <= as_of,
            )
            .order_by(TradingDay.date)
        )
    )
    due: list[RuleShadowSignal] = []
    for row in rows:
        sessions = sum(1 for day in days if day > row.decision_date)
        if any(horizon <= sessions and horizon not in completed.get(row.id, set()) for horizon in HORIZONS):
            due.append(row)
    return due[: max(1, int(limit))]


def _incomplete_sample_dates(session: Session, *, rule_version: str) -> list[dt.date]:
    counts = (
        select(RuleShadowOutcome.signal_id.label("signal_id"), func.count().label("n"))
        .group_by(RuleShadowOutcome.signal_id)
        .subquery()
    )
    return list(
        session.scalars(
            select(RuleShadowSignal.decision_date)
            .outerjoin(counts, counts.c.signal_id == RuleShadowSignal.id)
            .where(RuleShadowSignal.rule_version == rule_version, func.coalesce(counts.c.n, 0) < len(HORIZONS))
        ).all()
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
    pending = _pending(session, as_of=as_of, limit=limit, rule_version=rule_version)
    sample_dates = _incomplete_sample_dates(session, rule_version=rule_version)
    summary: dict[str, Any] = {
        "checked": 0,
        "inserted": 0,
        "not_mature": 0,
        "waiting_data": 0,
        "unfilled": 0,
        "failed": 0,
        "benchmark_ok": False,
        "as_of": as_of.isoformat(),
        "window_basis": None,
        "invalid_bars": [],
        "invalid_bar_count": 0,
        "data_gaps": [],
        "data_gap_count": 0,
    }
    if not pending and not sample_dates:
        summary["benchmark_ok"] = True
        return summary
    coverage, sessions_for_eval, holes = calendar_coverage(
        session, decision_dates=sample_dates or [row.decision_date for row in pending], as_of=as_of
    )
    if coverage == "missing":
        summary["skipped"] = "trading_calendar_missing"
        return summary
    if coverage == "incomplete":
        summary["skipped"] = "trading_calendar_incomplete"
        summary["calendar_holes"] = [day.isoformat() for day in holes[:DETAIL_LIMIT]]
        return summary
    if coverage == "not_mature" or not pending:
        summary["benchmark_ok"] = True
        return summary
    summary["window_basis"] = WINDOW_CALENDAR
    invalid_bars: list[dict[str, Any]] = []
    all_gaps: list[dict[str, Any]] = []
    try:
        result = fetcher.get(settings.benchmark_code)
        local: list[dict] = []
        benchmark = normalise_bars(result.bars, as_of=as_of, rejected=local)
        source = getattr(result, "source", "") or ""
        benchmark_rejected = list(getattr(result, "rejected", []) or []) + [
            {"code": settings.benchmark_code, "source": source, **item} for item in local
        ]
        invalid_bars.extend(benchmark_rejected)
        benchmark_rejections = rejection_map(benchmark_rejected)
    except Exception:
        benchmark = []
        benchmark_rejections = {}
    if not benchmark:
        summary["failed"] = len(pending)
        return summary
    summary["benchmark_ok"] = True
    frames: dict[str, tuple[list[Any], dict[dt.date, str]]] = {}
    completed: dict[int, set[int]] = {}
    for signal_id, horizon in session.execute(
        select(RuleShadowOutcome.signal_id, RuleShadowOutcome.horizon_sessions).where(
            RuleShadowOutcome.signal_id.in_([row.id for row in pending])
        )
    ):
        completed.setdefault(int(signal_id), set()).add(int(horizon))
    for signal in pending:
        summary["checked"] += 1
        try:
            if signal.code not in frames:
                frames[signal.code] = frame_for(fetcher, signal.code, as_of=as_of, invalid=invalid_bars)
            code_bars, code_rejections = frames[signal.code]
            payload = {
                "decision_id": signal.id,
                "decision_date": signal.decision_date,
                "reference_close": (float(signal.reference_close) if signal.reference_close is not None else None),
                "completed_horizons": completed.get(signal.id, set()),
            }
            gaps: list[dict[str, Any]] = []
            outcomes = evaluate_decision(
                payload,
                code_bars=code_bars,
                benchmark_bars=benchmark,
                as_of=as_of,
                settings=settings,
                sessions=sessions_for_eval,
                code_rejections=code_rejections,
                benchmark_rejections=benchmark_rejections,
                data_gaps=gaps,
            )
            for gap in gaps:
                gap["code"] = signal.code
            all_gaps.extend(gaps)
            if not outcomes:
                summary["not_mature"] += 1
                if gaps:
                    summary["waiting_data"] += 1
                continue
            for row in outcomes:
                row["details"] = stamp(row.get("details"), COUNTERFACTUAL_UNGATED)
            # Isolate one sample's write failure so it cannot abort the rest
            # of the collection batch.
            with session.begin_nested():
                inserted = _persist(session, outcomes)
            summary["inserted"] += len(inserted)
            summary["unfilled"] += sum(1 for status in inserted.values() if status == "unfilled")
        except Exception:
            summary["failed"] += 1
    summary["invalid_bars"] = invalid_bars[:DETAIL_LIMIT]
    summary["invalid_bar_count"] = len(invalid_bars)
    summary["data_gaps"] = all_gaps[:DETAIL_LIMIT]
    summary["data_gap_count"] = len(all_gaps)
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
