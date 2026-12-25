"""Read-only historical impact scan of 17:40 payloads and settled entry evidence.

Use QP_REVIEW_DATABASE_URL for an isolated or authorized PostgreSQL database.
Dates are inclusive report-key/decision dates. This inspects live sent outbox
payloads, not client rendering. Counts for issues and missing evidence may
overlap. Only affected or unverifiable records are listed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import sys
from collections import Counter
from itertools import groupby

from sqlalchemy import create_engine, func, or_, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from qp.market.trading_calendar import day_status, previous_open_day, weekday_gaps
from qp.models.notify import Outbox
from qp.models.research import EtfScore, EtfScoreRun
from qp.models.signals import (
    DecisionOutcome,
    RotationShadowDay,
    RuleShadowOutcome,
    RuleShadowSignal,
    ShadowOutcome,
    ShadowSignal,
    TargetDecision,
)
from qp.signals.entry_basis import entry_conflict, entry_state


def _summary(records):
    issues, unknown = Counter(), Counter()
    result = dict(total=0, checked=0, affected=0, unverifiable=0, issues=issues, reasons=unknown, records=[])
    for row in records:
        result["total"] += 1
        result["checked"] += not row["reasons"]
        result["unverifiable"] += bool(row["reasons"])
        result["affected"] += bool(row["issues"])
        issues.update(row["issues"])
        unknown.update(row["reasons"])
        if row["issues"] or row["reasons"]:
            result["records"].append(row)
    return result


def _object(value):
    return value if isinstance(value, dict) else {}


def _rotation(session, day, rotation, row):
    if not rotation:
        row["reasons"].append("no_rotation")
        return
    if rotation.get("trade_date") != day.isoformat():
        row["issues"].append("rotation_date_mismatch")
        row["reasons"].append("no_current_mark_in_payload")
        return
    stmt = select(RotationShadowDay).where(
        RotationShadowDay.rule_version == "qp-rotation.v1", RotationShadowDay.phase == "forward"
    )
    first = session.scalar(stmt.order_by(RotationShadowDay.trade_date).limit(1))
    current = session.scalar(stmt.where(RotationShadowDay.trade_date == day))
    if not current or not first or rotation.get("rule_version") != current.rule_version:
        row["reasons"].append("rotation_series_unavailable")
        return
    prior = previous_open_day(session, day)
    previous = None
    if prior and day_status(session, day).is_open and not weekday_gaps(session, start=prior, as_of=day):
        previous = session.scalar(stmt.where(RotationShadowDay.trade_date == prior))
    if not previous:
        row["reasons"].append("previous_session_unavailable")
    row["mark_id"] = current.id
    row["previous_date"] = str(prior) if previous else None
    for attr, key in (("nav", "nav_return"), ("benchmark_nav", "benchmark_return"), ("ew_nav", "ew_return")):
        legacy = "daily_" + key not in rotation
        payload = rotation.get(key if legacy else "daily_" + key)
        value, base = getattr(current, attr), getattr(first, attr)
        if (
            type(payload) not in (float, int)
            or not -sys.float_info.max <= payload <= sys.float_info.max
            or not value
            or not base
        ):
            row["reasons"].append(key + "_unavailable")
            continue
        if legacy:
            if not math.isclose(payload, float(value) / float(base) - 1, abs_tol=1e-10):
                row["reasons"].append(key + "_cumulative_unconfirmed")
                continue
            row["issues"].append(key + "_legacy_cumulative_only")
        if previous:
            denominator = getattr(previous, attr)
            if not denominator:
                row["reasons"].append(key + "_previous_mark_unavailable")
                continue
            daily = float(value) / float(denominator) - 1
            if not math.isclose(payload, daily, abs_tol=1e-10):
                row["issues"].append(key + "_daily_mismatch")
                if payload * daily < 0:
                    row["issues"].append(key + "_opposite_direction")


def _scores(session, day, report, row):
    note = _object(report.get("data_quality")).get("note")
    for horizon in (5, 20):
        key = f"score_{horizon}"
        score = _object(_object(report.get("scores")).get(str(horizon)))
        run_id = score.get("run_id")
        if type(run_id) is not int or not 0 < run_id < 2**63:
            row["reasons"].append(key + "_snapshot_missing")
            continue
        snapshot = session.execute(
            select(
                EtfScoreRun.label_horizon,
                EtfScoreRun.data_cutoff,
                func.count(EtfScore.id),
                func.count(EtfScore.id).filter(EtfScore.eligible),
            )
            .join(EtfScore, EtfScore.run_id == EtfScoreRun.id)
            .where(EtfScoreRun.id == run_id)
            .group_by(EtfScoreRun.id)
        ).first()
        if not snapshot:
            row["reasons"].append(key + "_rows_missing")
            continue
        actual, cutoff, total, eligible = snapshot
        row[key] = dict(run_id=run_id, cutoff=str(cutoff), total=total, eligible=eligible)
        if actual != horizon or score.get("data_cutoff") != str(cutoff) or cutoff != day:
            row["issues"].append(key + "_snapshot_mismatch")
        claims_full = note == "5d/20d 均为当日快照，40/40 可评分"
        if (
            score.get("eligible") != eligible
            or score.get("total", total) != total
            or (claims_full and (total != 40 or eligible != 40))
        ):
            row["issues"].append(key + "_coverage_mismatch")


def _reports(session, start, end):
    prefixes = ("daily-combined:", "etf-shadow:")
    reports = (
        select(Outbox.id, Outbox.dedup_key, Outbox.body)
        .where(
            Outbox.mode == "live",
            Outbox.status == "sent",
            or_(*(Outbox.dedup_key.between(f"{prefix}{start}", f"{prefix}{end}") for prefix in prefixes)),
        )
        .order_by(Outbox.id)
    )
    for ident, key, body in session.execute(reports):
        row = dict(outbox_id=ident, issues=[], reasons=[])
        try:
            day = dt.date.fromisoformat(key.partition(":")[2])
            row["date"] = str(day)
            payload = _object(json.loads(body))
        except (TypeError, ValueError, RecursionError):
            row["reasons"].append("invalid_payload_or_key")
        else:
            report = _object(payload.get("etf_shadow")) if key.startswith("daily-combined:") else payload
            if payload.get("trade_date") != str(day) or report.get("trade_date") != str(day):
                row["reasons"].append("report_date_mismatch")
            else:
                _rotation(session, day, _object(report.get("rotation")), row)
                _scores(session, day, report, row)
        yield row


def _entries(rows):
    for (day, ident), group in groupby(rows, key=lambda r: (r["day"], r["signal_id"])):
        outcomes = list(group)
        row = dict(
            date=str(day),
            signal_id=ident,
            horizons=[r["horizon_sessions"] for r in outcomes],
            outcome_ids=[r["outcome_id"] for r in outcomes],
            issues=[],
            reasons=[],
        )
        if len(outcomes) < 2:
            row["reasons"].append("single_horizon")
        else:
            if entry_conflict(outcomes):
                row["issues"].append("entry_conflict")
            for outcome in outcomes:
                state = entry_state(outcome["fill_status"], outcome["fill_reason"])
                if (
                    state in (None, "uncertain")
                    or not outcome["entry_date"]
                    or (state == "entered" and not outcome["entry_price"])
                ):
                    row["reasons"].append("incomplete_entry_evidence")
                    break
        yield row


def _scan(session, start, end):
    result = dict(start=str(start), end=str(end), live_sent_reports=_summary(_reports(session, start, end)))
    for key, signal, outcome, fk in (
        ("shadow", ShadowSignal, ShadowOutcome, ShadowOutcome.shadow_id),
        ("rule_shadow", RuleShadowSignal, RuleShadowOutcome, RuleShadowOutcome.signal_id),
        ("formal", TargetDecision, DecisionOutcome, DecisionOutcome.decision_id),
    ):
        stmt = (
            select(
                signal.decision_date.label("day"),
                signal.id.label("signal_id"),
                outcome.id.label("outcome_id"),
                outcome.horizon_sessions,
                outcome.entry_date,
                outcome.entry_price,
                outcome.fill_status,
                outcome.fill_reason,
            )
            .join(outcome, fk == signal.id)
            .where(signal.decision_date.between(start, end))
            .order_by(signal.decision_date, signal.id, outcome.horizon_sessions)
        )
        result[key] = _summary(_entries(session.execute(stmt).mappings()))
    # The view resolves the canonical attempt, then the latest applicable revision
    # for each horizon. Never fall back to an earlier fill after a retraction.
    current = text("""
        SELECT d.trade_date AS day, o.decision_uid AS signal_id, o.outcome_uid AS outcome_id,
               o.horizon_sessions, o.entry_date, o.entry_fill AS entry_price,
               o.execution_state AS fill_status, COALESCE(NULLIF(o.fill_reason, ''), o.invalid_reason) AS fill_reason
        FROM signals.chain_decision_current_outcome o
        JOIN signals.chain_decision d USING (decision_uid)
        WHERE d.trade_date BETWEEN :start AND :end AND o.execution_state IN ('filled', 'unfilled')
        ORDER BY d.trade_date, o.decision_uid, o.horizon_sessions
    """)
    result["current_chain"] = _summary(_entries(session.execute(current, dict(start=start, end=end)).mappings()))
    return result


def scan(url, start, end):
    target = make_url(url)
    if target.drivername not in {"postgresql", "postgresql+psycopg"} or not target.database:
        raise ValueError("explicit PostgreSQL database required")
    engine = create_engine(
        target.set(drivername="postgresql+psycopg"), connect_args={"options": "-cdefault_transaction_read_only=on"}
    )
    try:
        with Session(engine, autoflush=False) as session:
            session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            if session.scalar(text("SHOW transaction_read_only")) != "on":
                raise ValueError("cannot confirm read-only transaction")
            return _scan(session, start, end)
    finally:
        engine.dispose()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=dt.date.fromisoformat)
    parser.add_argument("--start", type=dt.date.fromisoformat)
    parser.add_argument("--end", type=dt.date.fromisoformat)
    args = parser.parse_args(argv)
    if args.date and not (args.start or args.end):
        start = end = args.date
    elif not args.date and args.start and args.end and args.start <= args.end:
        start, end = args.start, args.end
    else:
        parser.error("use --date or an inclusive --start and --end")
    url = os.environ.get("QP_REVIEW_DATABASE_URL", "").strip()
    if not url:
        parser.error("set QP_REVIEW_DATABASE_URL explicitly")
    try:
        report = scan(url, start, end)
    except (SQLAlchemyError, ValueError, OSError):
        # Driver errors can contain credentials, server addresses or payloads.
        print(json.dumps({"error": "read_only_scan_failed"}), file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
