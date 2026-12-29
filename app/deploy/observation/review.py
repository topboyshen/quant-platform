"""Read-only evening and release acceptance for the 2026-12-23 observation window."""

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
CST = ZoneInfo("Asia/Shanghai")
START = "2026-12-23"
END = dt.date(2027, 1, 6)
REVIEW_AT = dt.time(18, 50)
BINDING = HERE / "release-sha256"
RELEASE_DIGEST = re.compile(r"[a-f0-9]{64}")
SQL = """
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
WITH recorded AS (
  SELECT id, job_name, status, started_at, finished_at, result FROM ops.job_run
   WHERE job_name IN ('signals.outcomes','signals.acceptance')
     AND trigger = 'timer'
     AND started_at >= TIMESTAMPTZ '2026-12-23 00:00:00+08'
     AND started_at < TIMESTAMPTZ '2026-12-24 00:00:00+08'
), wanted AS (
  SELECT d.id FROM signals.target_decision d JOIN signals.eod_run r ON d.run_id=r.run_id
   WHERE d.decision_date=DATE '2026-12-22' AND r.decision_date=d.decision_date
     AND d.decision_state='allowed' AND r.details->>'batch_source'='timer'
     AND r.legacy_run_id IS NULL
), settled AS (
  SELECT o.* FROM signals.decision_outcome o JOIN wanted w ON w.id=o.decision_id
   WHERE o.horizon_sessions=1
)
SELECT json_build_object('read_only',current_setting('transaction_read_only'),
  'allowed',(SELECT count(*) FROM wanted),'settled',(SELECT count(*) FROM settled),
  'due_date',(SELECT min(date) FROM market.trading_day WHERE origin='qp' AND is_open AND date>DATE '2026-12-22'),
  'jobs',(SELECT json_agg(json_build_object('job',job_name,'id',id,'status',status,
    'started_at',started_at,'finished_at',finished_at,'as_of',result->'as_of',
    'date',result->'date','ok',result->'ok','failure_count',CASE WHEN job_name='signals.outcomes' THEN result->'failed' END,
    'verdict',result->'verdict','formal',result->'formal_evaluation',
    'a7',(SELECT json_build_object('status',c->'status','expected',c#>'{metrics,expected}','actual',c#>'{metrics,actual}')
       FROM jsonb_array_elements(result->'checks') c WHERE c->>'id'='A7_outcomes'))
    ORDER BY started_at,id) FROM recorded));
ROLLBACK;
"""


def read_job(q):
    cmd = [
        "/usr/bin/sudo",
        "-n",
        "-u",
        "qp",
        "--",
        "/usr/bin/env",
        "-i",
        "PATH=/usr/bin:/bin",
        "PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=5000 -c lock_timeout=1500 -c timezone=Asia/Shanghai",
        "/usr/bin/psql",
        "-X",
        "-qAt",
        "-w",
        "-v",
        "ON_ERROR_STOP=1",
        "-d",
        "qp",
    ]
    return json.loads(
        subprocess.run(
            cmd,
            cwd="/",
            capture_output=True,
            input=q,
            text=True,
            timeout=15,
            check=True,
        ).stdout
    )


def assess_maturity(data, now):
    if data.get("read_only") != "on" or data.get("due_date") != START or data.get("allowed") != 1:
        return "EVIDENCE_MISMATCH"
    deadline = dt.datetime(2026, 12, 23, 16, 10, tzinfo=CST)
    if now < deadline:
        return "NOT_DUE" if data["settled"] == 0 else "EARLY_RESULT"
    jobs = data["jobs"] or []
    outcomes = [r for r in jobs if r["job"] == "signals.outcomes"]
    receipts = [r for r in jobs if r["job"] == "signals.acceptance"]
    if len(outcomes) != 1 or not outcomes[0].get("finished_at"):
        return "PENDING" if now < deadline + dt.timedelta(minutes=15) else "OUTCOME_TIMER_MISSING_OR_INCOMPLETE"
    r = outcomes[0]
    if (
        r["status"] != "succeeded"
        or r["ok"] is not True
        or r["failure_count"] != 0
        or r["as_of"] != START
        or dt.datetime.fromisoformat(r["started_at"]) < deadline
        or data["settled"] != 1
    ):
        return "SETTLEMENT_FAILED"
    if len(receipts) != 1 or not receipts[0].get("finished_at"):
        return "PENDING" if now < deadline.replace(hour=18, minute=5) else "ACCEPTANCE_MISSING_OR_INCOMPLETE"
    a = receipts[0]
    totals = a.get("a7") or {}
    if (
        a["status"] != "succeeded"
        or a["date"] != START
        or a["formal"] is not True
        or a["ok"] is not True
        or dt.datetime.fromisoformat(a["started_at"]) < dt.datetime.fromisoformat(r["finished_at"])
        or totals.get("status") != "PASS"
        or not isinstance(totals.get("expected"), int)
        or totals["expected"] < 2
        or totals.get("actual") != totals["expected"]
    ):
        return "A7_FAILED"
    return "PASS" if a["verdict"] == "PASS" else "A7_PASS_OTHER_SIGNALS_REVIEW"


def invoke(name, *args):
    try:
        r = subprocess.run(
            [sys.executable, "-I", "-B", str(HERE / name), *args],
            cwd="/",
            capture_output=True,
            text=True,
            timeout=185,
            check=False,
        )
        data = json.loads(r.stdout)
        if not isinstance(data, dict) or not isinstance(data.get("status"), str) or not data["status"]:
            raise ValueError
        # check_compare returns 2 while waiting. Keep those reports and the
        # checkers' own failure details, but never accept a failed process as a pass.
        if r.returncode and (data.get("ok") is True or data["status"] == "PASS"):
            return {"status": "ERROR", "issues": ["checker_exit_mismatch"], "returncode": r.returncode}
        return data
    except (ValueError, subprocess.SubprocessError, OSError):
        return {"status": "ERROR", "issues": ["checker_unavailable"]}


def verify_daily(today, window, expected_release):
    """Check the delivered payload and its source data without running a job."""
    try:
        result = subprocess.run(
            ["/usr/local/lib/qp-test-169/observe", today],
            cwd="/",
            capture_output=True,
            text=True,
            timeout=165,
            check=False,
        )
        data = json.loads(result.stdout)
        issues = []
        if (
            result.returncode
            or data.get("issues")
            or data.get("as_of") != today
            or data.get("content") != expected_release[:12]
            or data.get("release") != window.get("release")
            or data.get("status") not in ("not_due", "pending", "complete")
        ):
            issues.append("daily_check_invalid")
        if data.get("pending"):
            issues.append("daily_check_pending")
        if window.get("evaluated_through") == today and window.get("ok"):
            if data.get("status") == "not_due":
                issues.append("daily_check_not_due")
            if window["progress"] != str(data["dual"]["observed"]) + "/10":
                issues.append("dual_count_mismatch")
            if window.get("complete") and data.get("status") != "complete":
                issues.append("daily_check_incomplete")
        return data, issues
    except (ValueError, TypeError, AttributeError, KeyError, OSError, subprocess.SubprocessError) as exc:
        return {"status": "failed", "error": type(exc).__name__}, ["daily_check_unavailable"]


def release_cutoff(now):
    due = now.date()
    if now.time() < REVIEW_AT:
        due -= dt.timedelta(days=1)
    return min(due, END).isoformat()


def release_days(window, cutoff):
    """Use only the ten ordered, distinct sessions supplied by the observation calendar."""
    calendar = window.get("calendar")
    opens = calendar.get("open_days") if isinstance(calendar, dict) else None
    if not isinstance(opens, list) or len(opens) != 10 or not all(isinstance(day, str) for day in opens):
        return []
    try:
        if any(dt.date.fromisoformat(day).isoformat() != day for day in opens):
            return []
    except ValueError:
        return []
    if calendar.get("gaps") or opens != sorted(set(opens)) or opens[0] != START:
        return []
    return [day for day in opens if day <= cutoff]


def release_evidence_complete(window, cutoff, days):
    if not days:
        return False
    entries = window.get("days")
    complete = len(days) == 10
    expected_status = "complete" if complete else "pending" if cutoff == days[-1] else "closed"
    return (
        window.get("as_of") == cutoff
        and window.get("archive_verified") is True
        and window.get("issues") == []
        and window.get("waiting") == []
        and window.get("evaluated_through") == days[-1]
        and window.get("progress") == f"{len(days)}/10"
        and window.get("status") == expected_status
        and window.get("complete") is complete
        and (cutoff != END.isoformat() or complete)
        and isinstance(entries, list)
        and len(entries) == len(days)
        and all(
            isinstance(entry, dict) and entry.get("date") == day and entry.get("verified") is True and entry.get("dual")
            for entry, day in zip(entries, days, strict=True)
        )
    )


def review(now, expected_release, *, for_release=False):
    today = now.date().isoformat()
    cutoff = release_cutoff(now) if for_release else today
    w = invoke("check_window.py", "--as-of", cutoff) if for_release else invoke("check_window.py")
    cal = w.get("calendar", {})
    days = release_days(w, cutoff) if for_release else [d for d in cal.get("open_days", []) if d <= cutoff]
    daily_day = days[-1] if for_release and days else cutoff
    # If the calendar is not available, still collect the current day's first comparison.
    if not for_release and not days and not cal:
        days = [today]
    comparisons = {d: invoke("check_compare.py", "--date", d) for d in days}
    issues = []
    if w.get("scope") != "observation" or w.get("start") != START or w.get("ok") is not True:
        issues.append("window_incomplete_or_invalid")
    if w.get("release_sha256") != expected_release:
        issues.append("release_changed_review_required")
    if for_release and not release_evidence_complete(w, cutoff, days):
        issues.append("release_evidence_incomplete")
    for day, c in comparisons.items():
        if c["status"] not in ("PASS", "PENDING", "NOT_DUE", "RUNNING") or (
            (for_release or day < today) and c["status"] != "PASS"
        ):
            issues.append(day + ":compare:" + c["status"])
        require_receipt = for_release and c["status"] == "PASS"
        if require_receipt and (c.get("date") != day or c.get("job") != "research.compare" or c.get("issues") != []):
            issues.append(day + ":compare:receipt_mismatch")
        timer_count = c.get("timer_count", None if require_receipt else 1)
        pending = not for_release and day == today and c["status"] == "PENDING" and timer_count == 0
        if not pending and (type(timer_count) is not int or timer_count != 1):
            issues.append(day + ":compare:timer_count")
    for day in w.get("days") or []:
        if not isinstance(day, dict):
            issues.append("invalid_daily_evidence")
            continue
        freeze = day.get("freeze")
        rows = freeze.get("rows") if isinstance(freeze, dict) else None
        if not isinstance(rows, dict) or rows.get("universe") != 40:
            issues.append(f"{day.get('date')}:freeze:universe_changed")
    try:
        maturity = read_job(SQL)
        maturity["status"] = assess_maturity(maturity, now)
    except (
        KeyError,
        TypeError,
        AttributeError,
        ValueError,
        subprocess.SubprocessError,
        OSError,
    ) as e:
        maturity = {"status": "ERROR", "reason": type(e).__name__}
    if maturity["status"] not in ("PASS", "NOT_DUE", "PENDING"):
        issues.append("2026-12-23:T+1:" + maturity["status"])
    if for_release and not days:
        daily = {"status": "unavailable"}
    else:
        daily, additional = verify_daily(daily_day, w, expected_release)
        issues.extend(additional)
    status = "REVIEW" if issues else "WAITING"
    if not issues and maturity["status"] == "PASS" and all(c["status"] == "PASS" for c in comparisons.values()):
        if (
            w.get("status") == "complete"
            and w.get("complete") is True
            and len(days) == 10
            and w.get("progress") == "10/10"
        ):
            status = "WINDOW_COMPLETE"
        elif w.get("status") == "closed":
            status = "CLOSED"
        elif w.get("status") == "pending" and w.get("evaluated_through") == daily_day:
            status = "DAY_VERIFIED"
    result = {
        "checked_at": now.isoformat(timespec="seconds"),
        "status": status,
        "issues": issues,
        "maturity_20261223": maturity,
        "comparisons": comparisons,
        "research_window": w,
        "daily_check": daily,
    }
    if for_release:
        result.update(scope="release", evidence_through=w.get("evaluated_through"))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--record", action="store_true", help="Save a local evening acceptance record.")
    mode.add_argument("--for-release", metavar="SHA", help="Verify a candidate against the trading days already due.")
    args = parser.parse_args()
    now = dt.datetime.now(CST)
    try:
        expected_release = (
            args.for_release
            if args.for_release is not None
            else (BINDING.read_bytes().decode("ascii").removesuffix("\n"))
        )
        if not RELEASE_DIGEST.fullmatch(expected_release):
            raise ValueError("invalid release digest")
    except (OSError, ValueError):
        print(
            json.dumps(
                {
                    "checked_at": now.isoformat(timespec="seconds"),
                    "status": "REVIEW",
                    "issues": ["release_binding_invalid"],
                    "research_window": {"progress": None},
                }
            )
        )
        return 1
    data = review(now, expected_release, for_release=args.for_release is not None)
    if args.record:
        os.umask(0o077)
        root = HERE / "records"
        root.mkdir(mode=0o700, exist_ok=True)
        file = root / (now.strftime("%Y%m%dT%H%M%S%f") + ".json")
        data["record"] = str(file)
        with file.open("x", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False, allow_nan=False)
            f.write("\n")
    print(json.dumps(data, ensure_ascii=False, allow_nan=False))
    return {"REVIEW": 1, "WAITING": 2}.get(data["status"], 0)


if __name__ == "__main__":
    sys.exit(main())
