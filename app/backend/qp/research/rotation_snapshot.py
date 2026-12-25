"""Read-only C13 research snapshots. No backfills, price downloads or orders."""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from qp.db import get_engine
from qp.models.market import TradingDay
from qp.models.ops import JobRun
from qp.models.research import EtfScore, EtfScoreRun
from qp.models.signals import RotationShadowAccount, RotationShadowDay, RotationShadowRun
from qp.research.etf_score import ScorePayloadError, _scores_sha256, validate_scores
from qp.signals.eod import CST
from qp.signals.rotation_shadow_data import (
    CODES,
    REBALANCE,
    RISK_RULE_VERSION,
    RULE,
    TOP_K,
    DataIssue,
    _digest,
    parameters,
)
from qp.signals.rotation_shadow_plan import (
    _calendar_holes,
    _history_check,
    _input_digest,
    _load_frames,
    _open_days,
    _ranking,
    _selection,
)
from qp.signals.rotation_shadow_replay import _increase_blocked, _selection_from_plan

MODEL_HASH = "2cfe3a2ac1e1e1411d2d822d05efca28f3cefeb48888c46c4b5b7ebf0753f480"
MODEL = "qp-etf-lgbm20-v1-2cfe3a2a"
PROTOCOL = "c13-attribution.v1"


def require(ok: object, message: str) -> None:
    if not ok:
        raise DataIssue(message)


def envelope(data: dict) -> dict:
    return {"data": data, "sha256": _digest(data)}


def unpack(item: dict) -> dict:
    require(item["sha256"] == _digest(item["data"]), "digest mismatch")
    require(item["data"]["protocol"] == PROTOCOL, "wrong study protocol")
    return item["data"]


def score_order(rows: list[dict], pool: list[str]) -> list[str]:
    eligible = sorted((r for r in rows if r["eligible"]), key=lambda r: r["rank"])
    if any(a["score"] < b["score"] for a, b in zip(eligible, eligible[1:], strict=False)):
        raise ScorePayloadError("score_rank_conflict")
    members = set(pool)
    order = [r["code"] for r in eligible if r["code"] in members]
    if len(order) != len(pool):
        raise ScorePayloadError("incomplete_pool")
    return order


def _receipt(s: Session, run: EtfScoreRun, digest: str, decided: dt.datetime) -> dict | None:
    # created_at is a transaction timestamp. Require a completed import before the plan.
    query = (
        select(JobRun)
        .where(
            JobRun.job_name == "research.etf_score_import",
            JobRun.trigger == "timer",
            JobRun.status == "succeeded",
            JobRun.finished_at >= run.created_at,
            JobRun.finished_at <= decided,
        )
        .order_by(JobRun.finished_at, JobRun.id)
    )
    for job in s.scalars(query):
        for item in job.result.get("imports", []):
            if (
                job.finished_at is not None
                and item.get("ok") is True
                and item.get("feed") == "20d"
                and item.get("run_id") == run.id
                and item.get("model_version") == MODEL
                and item.get("content_sha256") == digest
                and item.get("data_cutoff") == str(run.data_cutoff)
            ):
                return {"job_id": job.id, "finished_at": job.finished_at.isoformat(), "content_sha256": digest}
    return None


def _scores(s: Session, previous: dt.date, decided: dt.datetime, pool: list[str]) -> dict:
    """Only called while taking a new, same-evening research decision."""
    run = s.scalar(
        select(EtfScoreRun).where(
            EtfScoreRun.model_version == MODEL,
            EtfScoreRun.data_cutoff == previous,
        )
    )
    if not run:
        return {"reason": "missing_previous_session"}
    if run.model_sha256 != MODEL_HASH or run.label_horizon != 20:
        return {"reason": "wrong_model"}
    if (
        not run.generated_at
        or run.generated_at.astimezone(CST).date() < previous
        or not (run.generated_at <= run.created_at <= decided)
    ):
        return {"reason": "invalid_score_clock"}
    rows = s.scalars(select(EtfScore).where(EtfScore.run_id == run.id).order_by(EtfScore.code))
    try:
        clean = validate_scores(
            [
                dict(code=r.code, name=r.name, reason=r.reason, score=r.score, rank=r.rank, eligible=r.eligible)
                for r in rows
            ]
        )
        order = score_order(clean, pool)
    except ScorePayloadError:
        return {"reason": "invalid_scores"}
    digest = _scores_sha256(clean)
    receipt = _receipt(s, run, digest, decided)
    if not receipt:
        return {"reason": "missing_import_receipt"}
    return {
        "reason": "available",
        "version": MODEL,
        "model_sha256": MODEL_HASH,
        "id": run.id,
        "cutoff": str(previous),
        "created_at": run.created_at.isoformat(),
        "generated_at": run.generated_at.isoformat(),
        "receipt": receipt,
        "scores_sha256": digest,
        "rows": clean,
        "order": order,
    }


def _plan(s: Session, day: dt.date, frames: dict, params: dict) -> tuple[RotationShadowRun, dict]:
    row = s.scalar(
        select(RotationShadowRun).where(
            RotationShadowRun.phase == "forward",
            RotationShadowRun.rule_version == RULE,
            RotationShadowRun.signal_date == day,
        )
    )
    if row is None:
        raise DataIssue(f"no forward plan at {day}")
    info = row.detail
    require(info["parameters_sha256"] == _digest(params), "parameters changed")
    require(_input_digest(frames, day) == info["input_sha256"], "ranking inputs changed")
    require(not _history_check(s, frames, day, CODES), "incomplete warmup")
    selected, size = _selection(frames, day)
    require(
        size == row.universe and size >= TOP_K and row.top_k == TOP_K and selected == row.selected, "selection mismatch"
    )
    bound = _selection_from_plan(row)
    require(info.get("risk_rule_version") == RISK_RULE_VERSION and bound["status"] != "unverified", "unverified risk")
    when = bound["decided_at"]
    require(
        when.astimezone(CST).date() == day and info["risk_binding"]["decided_at"] == info["decided_at"],
        "bad decision day",
    )
    require(info["risk_binding"]["snapshot_isolation"] == "repeatable read", "unverified risk snapshot")
    if bound["status"] == "fresh":
        require(
            bound["observed_at"].astimezone(CST).date() == day
            and max(bound["observed_at"], bound["created_at"]) <= when,
            "late risk",
        )
    previous = s.scalar(
        select(TradingDay.date)
        .where(TradingDay.origin == "qp", TradingDay.is_open, TradingDay.date < day)
        .order_by(TradingDay.date.desc())
        .limit(1)
    )
    require(previous is not None, "missing previous session")
    pool = [code for _, code in _ranking(frames, day)]
    return row, {
        "signal": str(day),
        "previous": str(previous),
        "ranked": pool,
        "universe": row.universe,
        "ranking_sha256": _digest(pool),
        "plan_id": row.id,
        "risk": info["risk_binding"],
        "blocked": sorted(_increase_blocked(bound, set(CODES))),
        "input_sha256": info["input_sha256"],
        "parameters_sha256": info["parameters_sha256"],
        "ew_matches_pool": set(info["ew_weights"]) == set(pool),
    }


def seal(s: Session) -> dict:
    """Freeze a separate research decision before execution. No caller-supplied clock."""
    now = s.scalar(text("SELECT clock_timestamp()")).astimezone(CST)
    day = now.date()
    params = _parameters(s)
    frames = _load_frames(s, until=day, codes=CODES)
    row, plan = _plan(s, day, frames, params)
    require(row.status == "pending" and not row.fills, "cannot seal an executed plan")
    decided = dt.datetime.fromisoformat(plan["risk"]["decided_at"])
    require(decided <= now, "plan not yet decided")
    score = _scores(s, dt.date.fromisoformat(plan["previous"]), decided, plan["ranked"])
    return envelope({"protocol": PROTOCOL, "plan": plan, "score": score, "sealed_at": now.isoformat()})


def _parameters(s: Session) -> dict:
    account = s.get(RotationShadowAccount, (RULE, "forward"))
    if account is None or account.parameters != parameters():
        raise DataIssue("unknown C13 contract")
    return account.parameters


def capture(s: Session, signal: dt.date, through: dt.date, seals: Path | None = None) -> dict:
    """Capture complete sessions in one consistent read, preserving original plan and ledger evidence."""
    require(signal < through, "empty interval")
    params = _parameters(s)
    days = _open_days(s, signal, through)
    require(days and days[0] == signal and days[-1] == through, "expected open dates")
    frames = _load_frames(s, until=through, codes=CODES)
    require(set(frames) == set(CODES) and not _calendar_holes(s, frames, signal, through), "calendar or frame gaps")
    marks = list(
        s.scalars(
            select(RotationShadowDay)
            .where(
                RotationShadowDay.rule_version == RULE,
                RotationShadowDay.phase == "forward",
                RotationShadowDay.trade_date.between(signal, through),
            )
            .order_by(RotationShadowDay.trade_date)
        )
    )
    require([m.trade_date for m in marks] == days, "missing ledger day")
    start = marks[0].session_index
    require(start >= 0 and (start + 1) % REBALANCE == 0, "must start at a rebalance decision")
    rows: list[dict[str, Any]] = []
    for i, (day, mark) in enumerate(zip(days, marks, strict=True)):
        require(mark.session_index == start + i, "ledger clock drift")
        bars = {c: f.bars[f.idx[day]] for c, f in frames.items() if day in f.idx}
        require(set(bars) == set(CODES), f"missing bars {day}")
        prices = {c: [b.open, b.high, b.low, b.close, b.volume] for c, b in bars.items()}
        digest = _digest([[c, str(day), *prices[c]] for c in sorted(prices)])
        require(digest == mark.detail["input_sha256"], f"day digest mismatch {day}")
        record: dict[str, Any] = {
            "day": str(day),
            "input_sha256": digest,
            "session": mark.session_index,
            "prices": prices,
            "cash": float(mark.cash),
            "shares": mark.positions,
            "nav": float(mark.nav),
            "exposure": float(mark.exposure),
        }
        if i > 0 and (i - 1) % REBALANCE == 0:
            row, plan = _plan(s, days[i - 1], frames, params)
            require(row.status == "executed" and row.execute_date == day, "off-clock plan")
            gate = row.detail.get("risk_gate")
            if not gate or gate != mark.detail.get("risk_gate"):
                raise DataIssue("execution risk mismatch")
            if row.nav_before is None or row.nav_after is None or row.turnover is None:
                raise DataIssue("missing execution values")
            held = set(marks[i - 1].positions) | set(plan["ranked"][:TOP_K])
            require(set(gate["increase_blocked"]) == held.intersection(plan["blocked"]), "blocked codes mismatch")
            record["execution"] = {
                "plan": plan,
                "fills": row.fills,
                "before": float(row.nav_before),
                "after": float(row.nav_after),
                "turnover": float(row.turnover),
            }
            if seals:
                # Do not silently convert an absent research decision to a prospective observation.
                path = seals / f"{plan['signal']}.json"
                record["execution"]["seal"] = json.loads(path.read_text(encoding="utf-8"))
        rows.append(record)
    return envelope({"protocol": PROTOCOL, "parameters": params, "sessions": list(map(str, days)), "days": rows})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("seal")
    grab = actions.add_parser("capture")
    grab.add_argument("--signal", type=dt.date.fromisoformat, required=True)
    grab.add_argument("--through", type=dt.date.fromisoformat, required=True)
    grab.add_argument("--seals", type=Path)
    args = parser.parse_args()
    with Session(get_engine(), autoflush=False) as session:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        result = seal(session) if args.action == "seal" else capture(session, args.signal, args.through, args.seals)
    print(json.dumps(result, sort_keys=True, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
