"""Read-only session brief for the single-user site. Serve only through the authenticated Unix socket."""

from __future__ import annotations

import datetime as dt
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from qp.auth.sessions import resolve_session
from qp.config import get_settings
from qp.db import get_engine
from qp.market import trading_calendar as calendar
from qp.models.signals import TargetDecision
from qp.signals import go_live_gate as gate
from qp.signals.chain_base import CST, scheduled_run
from qp.signals.chain_read import decision_rows
from sqlalchemy import select, text
from sqlalchemy.orm import Session

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def session_dates(db: Session, now: dt.datetime) -> tuple[dt.date, dt.date] | None:
    """Do not carry yesterday's candidates through another exchange close."""
    today = now.date()
    state = calendar.day_status(db, today)
    if not state.is_known:
        return None
    closed = (
        today
        if state.is_open and now.time() >= dt.time(15)
        else calendar.previous_open_day(db, today)
    )
    if not closed:
        return None
    following = calendar.next_open_days(db, closed, 1)
    if not following or following[0] < today:
        return None
    if calendar.weekday_gaps(db, start=closed, as_of=following[0]):
        return None
    return closed, following[0]


def watchlist(
    rows: list[dict[str, Any]], current_id: int, evidence: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Same event definition as the formal gate, including the original observation date."""
    complete = gate._complete_runs(rows)
    events = {tuple(entry["event"]): entry for entry in evidence}
    first: dict[tuple[str, str, str], dt.date] = {}
    current: set[tuple[str, str, str]] = set()
    for row in rows:
        if row["run_id"] not in complete or not gate._eligible(row):
            continue
        for key in gate._event_keys(row):
            first[key] = min(first.get(key, row["trade_date"]), row["trade_date"])
            if row["run_id"] == current_id and key in events:
                current.add(key)
    notes = []
    for key in sorted(current):
        entry = events[key]
        notes.append(
            {
                "code": key[0],
                "kind": key[1],
                "source": key[2],
                "first": first[key].isoformat(),
                "due": entry["expected_maturity_date"],
                "state": entry["state"],
            }
        )
    return notes


def brief(db: Session, now: dt.datetime) -> dict[str, Any]:
    answer: dict[str, Any] = {
        "as_of": now.isoformat(timespec="seconds"),
        "state": "calendar",
        "watch": [],
        "for_day": None,
        "close_day": None,
        "run_id": None,
    }
    dates = session_dates(db, now)
    if not dates:
        return answer
    day, target = dates
    answer.update(
        close_day=day.isoformat(), for_day=target.isoformat(), state="waiting"
    )
    run = scheduled_run(db, day, started_through=now)
    if not run or not run.finished_at or run.finished_at > now:
        return answer
    answer.update(run_id=run.run_id, state="unverified")
    if (
        run.status != "success"
        or run.data_date != day
        or run.failed_count
        or run.evaluated_count != run.target_count
        or not run.target_count
    ):
        return answer
    report = gate.evaluate(db, as_of=day)
    checks = {item["id"]: item for item in report["checks"]}
    if checks["G1_eod_healthy"]["metrics"].get(
        "decision_date"
    ) != day.isoformat() or any(
        checks[key]["status"] != "PASS"
        for key in ("G1_eod_healthy", "G2_acceptance", "G3_macro_data")
    ):
        return answer
    stats = report["sample"]
    rows = decision_rows(db, horizon=gate.HORIZON, as_of=day, natural_only=True)
    items = watchlist(rows, run.run_id, stats["event_evidence"])
    # Use names only, never expose adjusted prices as a possible trade instruction.
    names = dict(
        db.execute(
            select(TargetDecision.code, TargetDecision.name).where(
                TargetDecision.run_id == run.run_id,
                TargetDecision.decision_state == "allowed",
                TargetDecision.risk_action == "allowed",
                TargetDecision.data_status == "ok",
            )
        ).all()
    )
    if (
        set(names) != {entry["code"] for entry in items}
        or len(names) != run.allowed_signal_count
    ):
        return answer
    for entry in items:
        entry["name"] = names[entry["code"]]
    due = sorted(
        {
            e["expected_maturity_date"]
            for e in stats["event_evidence"]
            if e["state"] == "pending" and e["expected_maturity_date"]
        }
    )
    answer.update(
        state="checked",
        scanned=run.evaluated_count,
        watch=items,
        decisions=stats["live_allowed_decisions"],
        events=stats["live_allowed_events"],
        mature=stats["matured_t20_events"],
        required=report["thresholds"]["min_matured_t20_events"],
        horizon=report["horizon"],
        next_due=due[0] if due else None,
        overdue=stats["overdue_events"],
        mean_excess=stats["avg_excess_return"],
        median_excess=stats["median_excess_return"],
        win_rate=stats["win_rate"],
        gate=report["verdict"],
        blocked=report["blocking"],
    )
    return answer


@app.get("/session")
def session_view(request: Request) -> JSONResponse:
    cookie = request.cookies.get(get_settings().cookie_name)
    if not cookie:
        raise HTTPException(401)
    # Read a single snapshot. Even the existing last_seen_at mutation is discarded.
    with Session(get_engine(), autoflush=False) as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        if resolve_session(db, cookie) is None:
            raise HTTPException(401)
        db.expunge_all()
        result = brief(db, dt.datetime.now(CST))
    return JSONResponse(result, headers={"Cache-Control": "private, no-store"})
