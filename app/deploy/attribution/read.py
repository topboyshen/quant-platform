"""Isolated repeatable-read observer. No writes or service calls."""

import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT / "vendor")]

from qp.db import get_engine
from qp.models.market import TradingDay
from qp.models.ops import JobRun
from qp.models.research import EtfScore, EtfScoreRun
from qp.models.signals import RotationShadowDay
from qp.research.etf_score import (
    ScorePayloadError,
    _scores_sha256,
    validate,
    validate_scores,
)
from qp.research.rotation_snapshot import (
    MODEL,
    MODEL_HASH,
    REBALANCE,
    RULE,
    capture,
    envelope,
    require,
    score_order,
    seal,
)
from qp.research.rotation_study import analyze
from qp.signals.eod import CST
from sqlalchemy import select, text
from sqlalchemy.orm import Session

FEEDS = {
    20: (MODEL, MODEL_HASH, ""),
    5: (
        "qp-etf-lgbm5-v1-900634da",
        "900634da0bde859f29b7d2848e5d35c1e345375a1cbaafd8a51287a24bea2d5a",
        "5d-",
    ),
}


def score_report(s, stamp, horizon):
    day = stamp.date()
    name, sha, prefix = FEEDS[horizon]
    path = Path("/var/lib/qp/etf-score") / f"etf-score-{prefix}{day}.json"
    raw = path.read_bytes()
    archive = validate(json.loads(raw))
    run = s.scalar(
        select(EtfScoreRun).where(
            EtfScoreRun.data_cutoff == day, EtfScoreRun.model_version == name
        )
    )
    require(
        run
        and run.model_sha256 == sha == archive["model_sha256"]
        and archive["model_version"] == name,
        "version mismatch",
    )
    require(
        horizon == archive["label_horizon"] == run.label_horizon
        and archive["data_cutoff"] == day,
        "wrong session",
    )
    require(
        run.generated_at
        and run.generated_at.astimezone(CST).date() == day
        and run.generated_at <= run.created_at <= stamp,
        "wrong import clock",
    )
    dated = archive["generated_at"]
    require(
        dated and dated.astimezone(CST).date() == day and dated <= stamp,
        "wrong archive clock",
    )
    stored = s.scalars(
        select(EtfScore).where(EtfScore.run_id == run.id).order_by(EtfScore.code)
    )
    rows = validate_scores(
        [
            {
                "code": r.code,
                "name": r.name,
                "reason": r.reason,
                "score": r.score,
                "rank": r.rank,
                "eligible": r.eligible,
            }
            for r in stored
        ]
    )
    digest = _scores_sha256(rows)
    require(digest == archive["scores_sha256"], "archive mismatch")
    ordered = score_order(rows, [r["code"] for r in rows if r["eligible"]])
    receipts = []
    for j in s.scalars(
        select(JobRun)
        .where(
            JobRun.job_name == "research.etf_score_import",
            JobRun.trigger == "timer",
            JobRun.status == "succeeded",
            JobRun.finished_at >= run.created_at,
            JobRun.finished_at <= stamp,
        )
        .order_by(JobRun.id)
    ):
        for r in (j.result or {}).get("imports", []):
            if (
                r.get("ok") is True
                and r.get("feed") == f"{horizon}d"
                and r.get("run_id") == run.id
                and r.get("model_version") == name
                and r.get("data_cutoff") == str(day)
                and r.get("content_sha256") == digest
            ):
                receipts.append(
                    {
                        "id": j.id,
                        "finished": j.finished_at.isoformat(),
                        "duplicate": r.get("skipped") == "duplicate",
                    }
                )
    require(
        receipts
        and any(dt.datetime.fromisoformat(r["finished"]) >= dated for r in receipts),
        "no matching import",
    )
    return {
        "horizon": horizon,
        "version": name,
        "model_sha256": sha,
        "rows": len(rows),
        "eligible": len(ordered),
        "eligible_codes": ordered,
        "run_id": run.id,
        "cutoff": str(day),
        "scores_sha256": digest,
        "receipts": receipts,
        "generated": run.generated_at.isoformat(),
        "imported": run.created_at.isoformat(),
        "archive_generated": dated.isoformat(),
        "archive_sha256": hashlib.sha256(raw).hexdigest(),
    }


def validate_seal(frozen, saved):
    data = frozen["data"]
    score = data["score"]
    if score["reason"] == "available":
        previous = saved.get(data["plan"]["previous"], {})
        ok = (
            previous.get("run_id") == score["id"]
            and previous.get("scores_sha256") == score["scores_sha256"]
            and score["receipt"]["job_id"]
            in [x["id"] for x in previous.get("receipts", [])]
        )
        if not ok:
            data["score"] = {"reason": "unverified_archive"}
        else:
            score["archive_sha256"] = previous["archive_sha256"]
    return envelope(data)


def read(s, chain):
    prior = chain.get("prior", {})
    stamp = s.scalar(text("select clock_timestamp()")).astimezone(CST)
    day = stamp.date()
    state = s.scalar(
        select(TradingDay.is_open).where(
            TradingDay.date == day, TradingDay.origin == "qp"
        )
    )
    out = {
        "as_of": str(day),
        "db_read_only": s.scalar(text("show transaction_read_only")) == "on",
        "is_open": state,
        "source_time": stamp.isoformat(),
        "promotion_allowed": False,
        "errors": [],
    }
    require(out["db_read_only"], "not read only")
    if state is None:
        out["errors"].append("unknown_session")
    if not state:
        return out
    scores = []
    for h in FEEDS:
        try:
            scores.append(score_report(s, stamp, h))
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            ScorePayloadError,
            RuntimeError,
        ) as exc:
            out["errors"].append(f"score_{h}d_{type(exc).__name__}")
    out["scores"] = scores
    out["score_coverage"] = sorted(
        r["horizon"] for r in scores if r["rows"] == 40 and r["eligible"] == 40
    ) == [5, 20]
    mark = s.scalar(
        select(RotationShadowDay).where(
            RotationShadowDay.phase == "forward",
            RotationShadowDay.rule_version == RULE,
            RotationShadowDay.trade_date == day,
        )
    )
    if not mark:
        out["errors"].append("no_current_ledger")
    else:
        out["session_index"] = mark.session_index
        if day.year >= 2027 and (mark.session_index + 1) % REBALANCE == 0:
            try:
                out["seal"] = validate_seal(seal(s), chain.get("scores", {}))
            except Exception as exc:  # noqa: BLE001 - preserve partial evidence on study errors
                out["errors"].append("pending_plan_" + type(exc).__name__)
    if not mark:
        return out
    try:
        if 29 <= mark.session_index <= 39:
            out["diagnostic"] = capture(s, dt.date(2026, 12, 11), day)
            out["diagnostic_result"] = analyze(out["diagnostic"])
        if prior:
            start = dt.date.fromisoformat(min(prior))
            require(start < day, "cannot use a future seal")
            snapshot = capture(s, start, day)
            used = []
            for row in snapshot["data"]["days"]:
                if "execution" in row:
                    key = row["execution"]["plan"]["signal"]
                    row["execution"]["seal"] = prior[key]
                    used.append(key)
            require(used == sorted(prior), "missing or unbound prior decision")
            out["study"] = envelope(snapshot["data"])
            out["study_result"] = analyze(out["study"])
    except Exception as exc:  # noqa: BLE001 - preserve partial evidence on study errors
        out["errors"].append("study_" + type(exc).__name__)
    return out


if __name__ == "__main__":
    with Session(get_engine(), autoflush=False) as session:
        session.execute(
            text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        )
        session.execute(text("SET LOCAL statement_timeout='30s'"))
        if sys.argv[1:] == ["--check"]:
            require(
                session.scalar(text("show transaction_read_only")) == "on",
                "not read only",
            )
            result = {"db_read_only": True}
        elif sys.argv[1:]:
            raise ValueError("unknown reader option")
        else:
            result = read(session, json.load(sys.stdin))
    print(
        json.dumps(
            result, ensure_ascii=False, sort_keys=True, allow_nan=False, default=str
        )
    )
