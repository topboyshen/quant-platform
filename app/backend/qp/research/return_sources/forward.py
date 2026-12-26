"""Offline audit of the existing c13-attribution.v1 observer. Never opens a database."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
from pathlib import Path

from qp.research.personal.report import Row, encoded
from qp.research.rotation_snapshot import MODEL, MODEL_HASH, PROTOCOL, require, score_order, unpack
from qp.research.rotation_study import FIRST_REVIEW, _blend, analyze
from qp.signals.eod import CST
from qp.signals.rotation_shadow_data import CODES, REBALANCE

# The existing observer only starts sealing after the 2026 rollover.
ROLLOVER = dt.date(2027, 1, 1)
FEEDS = {
    20: (MODEL, MODEL_HASH),
    5: ("qp-etf-lgbm5-v1-900634da", "900634da0bde859f29b7d2848e5d35c1e345375a1cbaafd8a51287a24bea2d5a"),
}


def _read(path: Path) -> bytes:
    require(path.is_file() and not path.is_symlink(), "expected regular file")
    return path.read_bytes()


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _registration(folder: Path, pin: str, source: Path, protocol: Path) -> Row:
    raw = _read(folder / "registration.json")
    require(_sha(raw) == pin, "registration drift")
    plan = json.loads(raw)
    require(plan["protocol"] == PROTOCOL and plan["protocol_sha256"] == _sha(_read(protocol)), "protocol drift")
    require(plan["observed_baseline_excluded"] is True, "historical inclusion")
    require(plan["promotion_allowed"] is False and plan["live_writes"] is False, "unexpected write permissions")
    require(plan["watch_sha256"] == _sha(_read(folder / "watch.py")), "launcher drift")
    require(not source.is_symlink() and source.is_dir(), "missing archived source")
    files = {str(p.relative_to(source)): _sha(_read(p)) for p in source.rglob("*.py")}
    require("read.py" in files and files == plan["sources"], "observer source drift")
    return plan


def _baseline(folder: Path, plan: Row) -> Row:
    raw = _read(folder / "result.json")
    require(_sha(raw) == plan["baseline_result_sha256"], "diagnostic result drift")
    result = analyze(json.loads(_read(folder / "inputs.json")), plan["baseline_input"])
    require(encoded(json.loads(raw)) == encoded(result), "diagnostic result mismatch")
    require(result["valid_score_periods"] == 0 and result["standard"]["spreads"]["A-G"] is None, "bound history")
    return {k: result[k] for k in ("baseline", "through", "sessions", "historical_unbound_periods")}


def _verify_seal(day: str, seal: Row, scores: dict[str, Row], previous: str | None) -> None:
    item = unpack(seal)
    plan, score = item["plan"], item["score"]
    require(plan["signal"] == day and (previous is None or plan["previous"] == previous), "off-clock seal")
    _, reason = _blend(plan, seal)
    if reason != "available":
        return
    require(plan["previous"] in scores, "no verified previous-session score")
    saved = scores[plan["previous"]]
    require(
        score["archive_sha256"] == saved["archive_sha256"]
        and score["id"] == saved["run_id"]
        and score["scores_sha256"] == saved["scores_sha256"]
        and score_order(score["rows"], list(CODES)) == saved["eligible_codes"]
        and score["generated_at"] == saved["generated"]
        and score["created_at"] == saved["imported"]
        and any(
            x["id"] == score["receipt"]["job_id"] and x["finished"] == score["receipt"]["finished_at"]
            for x in saved["receipts"]
        ),
        "unbound previous-session score",
    )


def _score_archive(record: Row) -> Row:
    scores = record["scores"]
    require(sorted(s["horizon"] for s in scores) == [5, 20], "missing model")
    observed = dt.datetime.fromisoformat(record["source_time"])
    for score in scores:
        require((score["version"], score["model_sha256"]) == FEEDS[score["horizon"]], "wrong daily model")
        # A valid archive may be regenerated after the original import. At least one
        # completed import (including a duplicate) must cover that archived file.
        generated, imported, archived = (
            dt.datetime.fromisoformat(score[k]) for k in ("generated", "imported", "archive_generated")
        )
        receipts = [dt.datetime.fromisoformat(r["finished"]) for r in score["receipts"]]
        require(
            all(
                t.tzinfo and str(t.astimezone(CST).date()) == record["as_of"]
                for t in (generated, imported, archived, *receipts)
            )
            and generated <= imported <= observed
            and all(imported <= t <= observed for t in receipts)
            and any(archived <= t for t in receipts),
            "invalid score archive clock",
        )
        require(
            score["cutoff"] == record["as_of"]
            and score["rows"] == score["eligible"] == len(CODES)
            and len(score["eligible_codes"]) == len(CODES)
            and set(score["eligible_codes"]) == set(CODES)
            and type(score["run_id"]) is int
            and score["run_id"] > 0
            and all(type(r["id"]) is int and r["id"] > 0 for r in score["receipts"])
            and re.fullmatch("[0-9a-f]{64}", score["scores_sha256"])
            and re.fullmatch("[0-9a-f]{64}", score["archive_sha256"]),
            "incomplete daily archive",
        )
    return next(x for x in scores if x["horizon"] == 20)


def _replay(record: Row, seals: dict[str, Row], sessions: dict[str, int], prefix: list[Row]) -> tuple[Row, list[Row]]:
    snapshot = record["study"]
    data = unpack(snapshot)
    bound = [r["execution"] for r in data["days"] if "execution" in r]
    require([x["plan"]["signal"] for x in bound] == list(seals), "missing or extra seal")
    require(all(x["seal"] == seals[x["plan"]["signal"]] for x in bound), "replaced seal")
    require(data["days"][: len(prefix)] == prefix, "past ledger changed")
    expected = [(s, i) for s, i in sessions.items() if s >= min(seals)]
    require([(r["day"], r["session"]) for r in data["days"]] == expected, "session coverage mismatch")
    result = analyze(snapshot)
    require(result["historical_unbound_periods"] == 0, "unsealed historical decision")
    require(encoded(result) == encoded(record["study_result"]), "replay mismatch")
    return result, data["days"]


def audit(folder: Path, pin: str, source: Path, protocol: Path, baseline: Path, as_of: dt.date) -> Row:
    """Check weekday receipts through an inclusive, post-close date. Preflight is never read."""
    plan = _registration(folder, pin, source, protocol)
    diagnostic = _baseline(baseline, plan)
    start, stop = (dt.date.fromisoformat(plan[k]) for k in ("start", "through"))
    created = dt.datetime.fromisoformat(plan["time"])
    require(created.tzinfo and created.astimezone(CST).date() < start <= stop, "registration outside window")
    require(as_of >= created.astimezone(CST).date(), "audit predates registration")
    days = [start + dt.timedelta(days=n) for n in range((stop - start).days + 1)]
    slots = [str(day) for day in days if day.weekday() < 5]
    path = folder / "records"
    require(not path.is_symlink() and (not path.exists() or path.is_dir()), "wrong records path")
    received: list[str] = []
    warnings: list[str] = []
    sessions: dict[str, int] = {}
    scores: dict[str, Row] = {}
    seals: dict[str, Row] = {}
    prefix: list[Row] = []
    result: Row = {}
    prior: str | None = None
    for file in sorted(path.glob("*.json")):
        day = file.stem
        require(day in slots and day <= str(as_of), "record outside observation window")
        raw = _read(file)
        row = json.loads(raw)
        stamp = dt.datetime.fromisoformat(row["source_time"])
        require(
            stamp.tzinfo
            and str(stamp.astimezone(CST).date()) == day == row["as_of"]
            and stamp.astimezone(CST).hour >= 18,
            "wrong observation clock",
        )
        require(row["registration_sha256"] == pin and row["prior_record_sha256"] == prior, "broken record chain")
        require(
            row["db_read_only"] is True and row["promotion_allowed"] is False and row["preflight"] is False,
            "invalid receipt type",
        )
        prior = _sha(raw)
        received.append(day)
        require(isinstance(row["errors"], list), "invalid error list")
        if row["errors"]:
            warnings.append(day)
        require(type(row["is_open"]) is bool, "unknown session")
        if not row["is_open"]:
            require(not {"seal", "study", "study_result"}.intersection(row), "closed session credited")
            continue
        index = row["session_index"]
        previous = next(reversed(sessions), None)
        require(
            type(index) is int and index >= 0 and (previous is None or sessions[previous] + 1 == index), "session gap"
        )
        sessions[day] = index
        if seals:
            result, prefix = _replay(row, seals, sessions, prefix)
        else:
            require("study" not in row and "study_result" not in row, "study before first seal")
        due = day >= str(ROLLOVER) and (index + 1) % REBALANCE == 0
        require(due == ("seal" in row), "missing or extra decision")
        if due:
            _verify_seal(day, row["seal"], scores, previous)
            seals[day] = row["seal"]
        if row.get("score_coverage") is True:
            saved = _score_archive(row)
            if day >= str(ROLLOVER):
                scores[day] = saved
        elif day not in warnings:
            warnings.append(day)
    missing = [d for d in slots if d <= str(as_of) and d not in received]
    periods = result.get("standard", {}).get("periods", [])
    valid = result.get("valid_score_periods", 0)
    usable = [d for d in slots if d >= str(ROLLOVER)]
    return {
        "protocol": PROTOCOL,
        "registration_sha256": pin,
        "sources_verified": len(plan["sources"]),
        "as_of": str(as_of),
        "start": str(start),
        "through": str(stop),
        "last_record_sha256": prior,
        "weekday_slots": len(slots),
        "eligible_weekday_slots_upper_bound": len(usable),
        "window_can_cover_review": len(usable) >= FIRST_REVIEW * REBALANCE + 1,
        "diagnostic_excluded": diagnostic,
        "records": len(received),
        "missing_weekdays": missing,
        "warning_dates": warnings,
        "open_sessions": len(sessions),
        "decisions_sealed": len(seals),
        "complete_periods": sum(p["complete"] for p in periods),
        "complete_fallbacks": sum(p["complete"] and p["score_status"] != "available" for p in periods),
        "partial_sessions": periods[-1]["sessions"] if periods and not periods[-1]["complete"] else 0,
        "valid_periods": valid,
        "required_periods": FIRST_REVIEW,
        "sessions_per_period": REBALANCE,
        "first_review": None if missing else result.get("first_review"),
        "disposition": "incomplete_records" if missing else result.get("disposition", "insufficient"),
        "promotion_allowed": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("observations", "source", "protocol", "baseline"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--registration-sha256", required=True)
    parser.add_argument("--as-of", type=dt.date.fromisoformat, required=True)
    args = parser.parse_args()
    try:
        result = audit(
            args.observations, args.registration_sha256, args.source, args.protocol, args.baseline, args.as_of
        )
    except (ValueError, KeyError, TypeError, OSError, ArithmeticError, IndexError, AttributeError):
        print(json.dumps({"disposition": "invalid_evidence", "promotion_allowed": False, "first_review": None}))
        return 2
    print(encoded(result).decode())
    return int(bool(result["missing_weekdays"] or result["warning_dates"]))


if __name__ == "__main__":
    raise SystemExit(main())
