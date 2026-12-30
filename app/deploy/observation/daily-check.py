"""Read-only review of the 2026-12-23 natural observation windows, Asia/Shanghai."""

import datetime as dt
import hashlib
import json
import math
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import psycopg
import qp
from psycopg.rows import dict_row
from qp.research.dualengine.common import calendar_from_dataset, engine_fingerprint
from qp.research.dualengine.provenance import (
    parse_systemd_timestamp,
    schedule_provenance_problems,
    verify_natural_dataset_provenance,
)
from qp.research.dualengine.window import evaluate_window
from qp.research.freeze.reader import open_frozen_dataset
from qp.signals.acceptance import accepted_timer_run
from qp.signals.rule_shadow import TARGETS, V2_RULE, V2_SIGNAL_TYPE, collection_ok, generation_ok

zone = ZoneInfo("Asia/Shanghai")
now = dt.datetime.now(zone)
day: dt.date
start = dt.date(2026, 12, 23)
end = dt.date(2027, 1, 6)
one = dt.timedelta(days=1)
root = Path("/var/lib/qp")
obs = root / "dual-engine"
datasets = root / "natural-freeze/datasets"
release = Path.cwd()
fp = "16192f48780c9b8a25e4ec11fdcee4ac43959e5f0ec97a1e1260c4b8a52809e8"
study = "2025-07-01"
n = len(TARGETS)
issues = []
waits = []
out = dict(
    checked_at=now.isoformat(timespec="seconds"),
    timezone="Asia/Shanghai",
    release=release.name,
    start=str(start),
    required=10,
)
stage = "journal"
START_MESSAGE = "7d4958e842da4a758f6c1cdc7b36dcc5"
SUCCESS_MESSAGE = "39f53479d3a045ac8e11786248231fbf"
RECOVERED_JOBS = {
    64790: "qp-job@signals.rule_shadow.service",
    65053: "qp-job@research.freeze_daily.service",
    65080: "qp-job@research.dual_engine.service",
}
CHECKPOINT_SOURCE = "verified_syslog_checkpoint"


def require(ok, reason):
    if not ok and reason not in issues:
        issues.append(reason)
    return ok


def at(d, clock):
    return dt.datetime.combine(d, dt.time.fromisoformat(clock), zone)


def due(d, clock, name, minutes=15):
    if now < at(d, clock):
        return "not_due"
    if now < at(d, clock) + dt.timedelta(minutes=minutes):
        waits.append(name)
        return "pending"
    require(False, f"{name}:missing_or_incomplete")
    return "failed"


def stamp(s):
    value = dt.datetime.fromisoformat(s)
    if value.utcoffset() is None:
        raise ValueError("naive schedule timestamp")
    return value.astimezone(zone)


def parse_checkpoint(item):
    fields = {"source", "job_id", "UNIT", "started_at", "finished_at", "prior_receipt_sha256", "invocation_id"}
    if (
        set(item) != fields
        or item["source"] != CHECKPOINT_SOURCE
        or type(item["job_id"]) is not int
        or item["job_id"] not in RECOVERED_JOBS
        or RECOVERED_JOBS[item["job_id"]] != item["UNIT"]
    ):
        raise ValueError("invalid historical schedule checkpoint identity")
    if not re.fullmatch(r"[0-9a-f]{64}", item["prior_receipt_sha256"]):
        raise ValueError("invalid historical schedule checkpoint receipt digest")
    invocation = item["invocation_id"]
    if item["job_id"] == 64790:
        if invocation is not None:
            raise ValueError("unexpected invocation for historical rule scan")
    elif not isinstance(invocation, str) or not re.fullmatch(r"[0-9a-f]{32}", invocation):
        raise ValueError("invalid historical schedule checkpoint invocation")
    begin = dt.datetime.fromisoformat(item["started_at"])
    finish = dt.datetime.fromisoformat(item["finished_at"])
    if begin.utcoffset() is None or finish.utcoffset() is None or finish <= begin:
        raise ValueError("invalid historical schedule checkpoint times")
    begin, finish = begin.astimezone(zone), finish.astimezone(zone)
    if begin.date() != start or finish.date() != start:
        raise ValueError("historical schedule checkpoint outside December 23")
    return begin, finish


def load_events(lines):
    data = {}
    native_days = set()
    checkpoints = {}
    identities = {}
    cursors = set()
    for line in lines:
        item = json.loads(line)
        if "source" in item:
            if item["source"] != CHECKPOINT_SOURCE:
                raise ValueError("unknown schedule evidence source")
            begin, finish = parse_checkpoint(item)
            run_id = item["job_id"]
            if run_id in checkpoints:
                raise ValueError("duplicate historical schedule checkpoint")
            checkpoints[run_id] = (item, begin, finish)
            continue
        name, iid = item.get("UNIT"), item.get("INVOCATION_ID")
        key = {START_MESSAGE: "start", SUCCESS_MESSAGE: "success"}.get(item.get("MESSAGE_ID"))
        boot, cursor = item.get("_BOOT_ID"), item.get("__CURSOR")
        if (
            not name
            or not key
            or not cursor
            or cursor in cursors
            or not re.fullmatch(r"[0-9a-f]{32}", iid or "")
            or not re.fullmatch(r"[0-9a-f]{32}", boot or "")
            or identities.setdefault(iid, (name, boot)) != (name, boot)
        ):
            raise ValueError("invalid or conflicting journal identity")
        cursors.add(cursor)
        seconds, micros = divmod(int(item["__REALTIME_TIMESTAMP"]), 1_000_000)
        captured = dt.datetime.fromtimestamp(seconds, zone).replace(microsecond=micros)
        if not start <= captured.date() <= day:
            raise ValueError("journal event outside observation window")
        native_days.add((name, captured.date()))
        pair = data.setdefault((name, iid), {})
        if key in pair:
            raise ValueError("duplicate journal event")
        pair[key] = captured
    if checkpoints and (
        checkpoints.keys() != RECOVERED_JOBS.keys()
        or len({r["prior_receipt_sha256"] for r, _, _ in checkpoints.values()}) != 1
    ):
        raise ValueError("incomplete or inconsistent historical schedule checkpoint")
    return data, native_days, checkpoints


def matches_job_times(begin, finish, started, finished):
    return (
        begin <= finish
        and started < finished
        and -1 <= (begin - started).total_seconds() <= 30
        and -1 <= (finished - finish).total_seconds() <= 30
    )


def proven(r, clocks, ev=None):
    if not r or r["status"] != "succeeded" or r["trigger"] != "timer" or not r["finished_at"]:
        return False
    begin, finish = r["started_at"], r["finished_at"]
    if not start <= begin.date() <= day or not any(
        -5 <= (begin - at(begin.date(), clock)).total_seconds() <= 90 for clock in clocks
    ):
        return False
    expected_unit = "qp-job@" + r["job_name"] + ".service"
    for (unit, iid), ts in events.items():
        if unit != expected_unit or set(ts) != {"start", "success"}:
            continue
        if ev is not None and (
            iid != ev["service_invocation_id"]
            or abs((ts["start"] - stamp(ev["service_exec_start"])).total_seconds()) > 3
        ):
            continue
        if matches_job_times(begin, finish, ts["start"], ts["success"]):
            return True
    checkpoint = historical_events.get(r["id"])
    if not checkpoint or begin.date() != start or (expected_unit, begin.date()) in native_event_days:
        return False
    # These are lifecycle timestamps copied from the host's rotated syslog and
    # confirmed by a prior independent review while the original journal existed.
    # No synthetic journal entries are accepted. Later dates require native evidence.
    source, started, finished = checkpoint
    if expected_unit != source["UNIT"] or not matches_job_times(begin, finish, started, finished):
        return False
    if ev is not None and (
        source["invocation_id"] != ev["service_invocation_id"]
        or abs((started - stamp(ev["service_exec_start"])).total_seconds()) > 3
    ):
        return False
    # Freeze and dual checks first probe the receipt without provenance, then
    # compare the invocation to the independent manifest or experiment evidence.
    if source["invocation_id"] is None or ev is not None:
        history_used[r["id"]] = source
    return True


def read_data():
    with psycopg.connect(
        dbname="qp",
        host="/var/run/postgresql",
        user="qp",
        connect_timeout=4,
        row_factory=dict_row,
        options="-c default_transaction_read_only=on -c statement_timeout=7000 -c lock_timeout=1000 -c timezone=Asia/Shanghai",
    ) as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        if db.execute("SHOW transaction_read_only").fetchone()["transaction_read_only"] != "on":
            raise RuntimeError("read-only transaction required")

        def rows(sql, *args):
            return db.execute(sql, args).fetchall()

        days = rows(
            """SELECT date, is_open FROM market.trading_day WHERE origin='qp' AND date BETWEEN %s AND %s ORDER BY date""",
            start - one,
            end,
        )
        jobs = rows(
            """SELECT id,job_name,status,trigger,started_at,finished_at,
             CASE WHEN job_name='signals.watchdog' THEN jsonb_build_object('ok',result->'ok','terminal',result#>'{daily_report,terminal_ok}')
                  WHEN job_name='signals.acceptance' THEN jsonb_build_object('ok',result->'ok','date',result->'date','verdict',result->'verdict',
                    'natural_pass',result->'natural_pass','delivery', (result->'delivery') - 'message_id'::text,
                    'evaluation_run_id',result->'evaluation_run_id','formal_evaluation',result->'formal_evaluation',
                    'run_quality',result->'run_quality','generated_at',result->'generated_at',
                    'checks',jsonb_path_query_array(result::jsonb, '$.checks[*] ? (@.id == "A1_run")'))
                  ELSE result END AS result FROM ops.job_run
             WHERE started_at >= %s AND started_at < %s AND job_name IN ('signals.rule_shadow','signals.rule_shadow_outcomes',
             'research.freeze_daily','research.dual_engine','signals.acceptance','research.compare','signals.watchdog','research.etf_shadow_report')
             ORDER BY started_at""",
            start,
            day + one,
        )
        eods = rows(
            """SELECT DISTINCT ON (decision_date) run_id, decision_date, data_date, finished_at, status, target_count, evaluated_count, failed_count
                       FROM signals.eod_run WHERE decision_date BETWEEN %s AND %s AND legacy_run_id IS NULL
                       AND details->>'batch_source'='timer'
                       ORDER BY decision_date,attempt_no DESC,run_id DESC""",
            start,
            day,
        )
        marks = rows(
            """SELECT trade_date,nav,benchmark_nav,ew_nav FROM signals.rotation_shadow_day
            WHERE rule_version='qp-rotation.v1' AND phase='forward' AND trade_date<=%s ORDER BY trade_date""",
            day,
        )
        starters = rows(
            """SELECT id,result->>'run_id' rid FROM ops.job_run
            WHERE started_at >= %s AND started_at < %s AND job_name IN ('signals.eod','signals.eod_retry')
            AND trigger='timer' AND status='succeeded'""",
            start,
            day + one,
        )
        for e in eods:
            e["job_ids"] = [r["id"] for r in starters if r["rid"] == str(e["run_id"])]
        samples = rows(
            """SELECT decision_date, code, signal_type, detail->'generation_job_id' job_id, detail->'eod_run_id' eod_id
            FROM signals.rule_shadow_signal WHERE rule_version=%s AND decision_date BETWEEN %s AND %s""",
            V2_RULE,
            start,
            day,
        )
        messages = rows(
            """SELECT source_job_run_id AS id, o.mode, o.status, o.receipt_status, j.job_name,
            (SELECT count(*) FROM notify.delivery_attempt a JOIN ops.job_run sr ON sr.id=(a.detail->>'send_job_run_id')::bigint
             WHERE a.outbox_id=o.id AND a.ok AND a.mode=o.mode AND sr.job_name='notify.send'
             AND sr.trigger='timer' AND sr.status='succeeded' AND jsonb_typeof(a.detail->'message_id')='number'
             AND (a.detail->>'message_id')::bigint>0) sent,
            body::jsonb#>'{attempts,latest,run_id}' eod_id, body::jsonb->>'report_type' kind, body::jsonb->>'trade_date' trade_date, body::jsonb->'terminal_ok' terminal,
            COALESCE(body::jsonb->'etf_shadow',body::jsonb)->'rotation' rotation,
            COALESCE(body::jsonb->'etf_shadow',body::jsonb)->'scores' scores
            FROM notify.outbox o JOIN ops.job_run j ON j.id=o.source_job_run_id
            WHERE o.created_at >= %s AND o.created_at < %s AND
              (o.dedup_key LIKE 'daily-combined:%%' OR o.dedup_key LIKE 'etf-shadow:%%' OR o.dedup_key LIKE 'watchdog:%%')
            AND j.job_name IN ('signals.watchdog','research.etf_shadow_report')""",
            day,
            day + one,
        )
        ids = [x.get("run_id") for msg in messages for x in (msg.get("scores") or {}).values() if x]
        scores = (
            rows(
                """SELECT r.id,r.data_cutoff, r.label_horizon, count(s.id) total,
            count(s.id) FILTER (WHERE s.eligible) eligible FROM research.etf_score_run r
            LEFT JOIN research.etf_score s ON s.run_id=r.id WHERE r.id=ANY(%s) GROUP BY r.id""",
                ids,
            )
            if ids
            else []
        )
        return (
            {x["date"]: x["is_open"] for x in days},
            jobs,
            {e["run_id"]: e for e in eods},
            samples,
            messages,
            {x["id"]: x for x in scores},
            marks,
        )


def find_jobs(d, name):
    return [j for j in jobs if j["started_at"].date() == d and j["job_name"] == name and j["trigger"] == "timer"]


def single(d, name, clock):
    found = [j for j in find_jobs(d, name) if j["started_at"] >= at(d, clock) - dt.timedelta(seconds=5)]
    reason = f"{d}:{name}"
    if not found or found[-1]["status"] in ("queued", "running"):
        return None, due(d, clock, reason)
    if not require(len(found) == 1 and proven(found[0], [clock]), reason + ":receipt"):
        return None, "failed"
    return found[0], "ok"


def rule_check(d):
    good = []
    attempts = []
    for r in find_jobs(d, "signals.rule_shadow"):
        if r["started_at"] < at(d, "15:36"):
            continue
        p = r["result"] or {}
        gate = p.get("upstream_gate") or {}
        e = eods.get(gate.get("eod_run_id")) or {}
        attempts.append(
            dict(
                id=r["id"],
                checked=p.get("checked"),
                state="dedup" if p.get("skipped") == "already_covered" else r["status"],
            )
        )
        if (
            p.get("ok") is True
            and p.get("day") == str(d)
            and generation_ok(p)
            and p.get("expected") == n
            and gate.get("ok") is True
            and gate.get("upstream_run_id") in e.get("job_ids", [])
            and e.get("decision_date") == e.get("data_date") == d
            and e.get("status") == "success"
            and e.get("target_count") == e.get("evaluated_count") == n
            and e.get("failed_count") == 0
            and proven(r, ["15:37", "16:00"])
        ):
            good.append(r)
    result = dict(day=str(d), attempts=attempts)
    if len(good) != 1:
        if len(good) > 1 or now >= at(d, "16:15"):
            require(False, f"{d}:rule_coverage")
            result["status"] = "failed"
        elif now < at(d, "15:37"):
            result["status"] = "not_due"
        else:
            result["status"] = "pending"
            waits.append(f"{d}:rule_retry")
        return result
    r = good[0]
    eod = r["result"]["upstream_gate"]["eod_run_id"]
    rows = [x for x in samples if x["decision_date"] == d]
    count = len(rows)
    p = r["result"]
    # The first two sessions predate rule_version in the job receipt. They
    # recorded zero inserts, so never attribute a sample via this exception.
    legacy_empty = d in (start, start + one) and "rule_version" not in p and not rows
    ok = require(
        (legacy_empty or p.get("rule_version") == V2_RULE)
        and type(p.get("inserted")) is int
        and p["inserted"] == count
        and len({x["code"] for x in rows}) == count
        and {x["code"] for x in rows} <= {target.code for target in TARGETS}
        and all(x["signal_type"] == V2_SIGNAL_TYPE and x["job_id"] == r["id"] and x["eod_id"] == eod for x in rows),
        f"{d}:unbound_rule_samples",
    )
    result.update(status="ok" if ok else "failed", coverage=f"{n}/{n}", samples=count)
    return result


def check_timer(name):
    args = ["systemctl", "show", name, "--property=ActiveState,Result,LastTriggerUSec,NextElapseUSecRealtime"]
    raw = subprocess.check_output(args, timeout=5, text=True, stderr=subprocess.DEVNULL)
    attrs = dict(line.split("=", 1) for line in raw.strip().splitlines() if "=" in line)
    require(attrs.get("ActiveState") == "active" and attrs.get("Result") == "success", name + ":inactive")
    prev = parse_systemd_timestamp(attrs.get("LastTriggerUSec"))
    return prev.astimezone(zone) if prev else None


def frozen_check(d):
    sched, status = single(d, "research.freeze_daily", "18:15")
    result = dict(day=str(d), freeze=status)
    if not sched:
        return result
    dest = datasets / str(d)
    try:
        handle = open_frozen_dataset(dest)
        fr = sched["result"]
        ev = handle.manifest["code_version"]["schedule_provenance"]
        proof = verify_natural_dataset_provenance(
            handle, business_day=d, freeze_evidence=ev, freeze_receipt=sched, require_freeze_receipt=True
        )
        rpt = handle.manifest["parameters"]["research_window"]
        valid = (
            proof["ok"]
            and proven(sched, ["18:15"], ev)
            and fr["path"] == str(dest)
            and fr["window_start"] == rpt["start"] == study
            and fr["as_of"] == rpt["end"] == str(d)
            and fr["dataset_provenance"]["ok"]
            and fr["dataset_provenance"]["schedule_provenance"] == ev
            and (
                not last_freeze
                or last_freeze.date() != d
                or abs((last_freeze - stamp(ev["timer_last_trigger"])).total_seconds()) < 2
            )
        )
        valid = valid and handle.manifest["schema_version"] == ("1.0" if d < dt.date(2026, 12, 25) else "1.1")
        if not require(valid, f"{d}:freeze_provenance"):
            result["freeze"] = "failed"
        result.update(
            freeze_id=sched["id"], schema=handle.manifest["schema_version"], manifest=handle.manifest_sha256[:12]
        )
    except Exception as exc:
        require(False, f"{d}:freeze_{type(exc).__name__}")
        result["freeze"] = "failed"
    return result


def dual_check(d, record):
    job, status = single(d, "research.dual_engine", "18:30")
    record.update(dual=status)
    if not job:
        return
    try:
        p = job["result"]
        ref = p["observation"]
        rid = ref["experiment_id"]
        if not re.fullmatch("dual-" + d.strftime("%Y%m%d") + "-natural-[0-9a-f]+", rid):
            raise ValueError()
        raw = (obs / "experiments" / rid / "experiment.json").read_bytes()
        data = json.loads(raw)
        pars = data["parameters"]
        claim = json.loads((obs / "natural_claims" / (str(d) + ".json")).read_bytes())
        ev = pars["schedule_provenance"]
        audit = [a for a in audits if a["experiment_id"] == rid]
        h = hashlib.sha256((datasets / str(d) / "manifest.json").read_bytes()).hexdigest()
        good = (
            record["freeze"] == "ok"
            and proven(job, ["18:30"], ev)
            and not schedule_provenance_problems(ev, role="dual", business_day=d)
            and (
                not last_dual
                or last_dual.date() != d
                or abs((last_dual - stamp(ev["timer_last_trigger"])).total_seconds()) < 2
            )
            and p["ok"] is True
            and p["trigger"] == pars["trigger"] == "natural"
            and p["date"] == p["observed_on"] == claim["observed_on"] == pars["observed_on"] == str(d)
            and claim["schedule_provenance"] == ev
            and ref["status"] == pars["status"] == "accepted"
            and len(audit) == 1
            and audit[0]["record_sha256"] == hashlib.sha256(raw).hexdigest()
            and audit[0]["dataset_manifest_sha256"] == h == data["dataset_manifest_sha256"]
            and ref["dataset_id"] == data["dataset_id"] == audit[0]["dataset_id"]
            and data["dataset_path"] == str(datasets / str(d))
            and pars["engine"]["fingerprint_sha256"] == fp
            and pars["dataset"]["research_window"] == {"start": study, "end": str(d)}
            and p["window"]["status"] in ("pending", "complete")
            and p["window"]["window_start"] == str(start)
            and not any(p["window"].get(k) for k in ("missing_days", "failed_days", "errors"))
        )
        record.update(dual_id=job["id"], receipt_count=p["window"]["observed_days"])
        for key in ("c3", "c13"):
            info = pars["reports"][key]["summary"]
            good = (
                good
                and info["accepted"]
                and ref["reports"][key]["accepted"]
                and info["n_keys"] > 0
                and info["n_unexplained"] == ref["reports"][key]["n_unexplained"] == 0
            )
            record[key] = dict(keys=info["n_keys"], unexplained=info["n_unexplained"], explained=info["n_explained"])
        if not require(good, f"{d}:dual_provenance"):
            record["dual"] = "failed"
    except Exception as exc:
        require(False, f"{d}:dual_{type(exc).__name__}")
        record["dual"] = "failed"


def receipt(m, clock):
    if m["status"] in ("pending", "queued", "retry", "sending"):
        return due(day, clock, "delivery", 20)
    ok = m["mode"] == "live" and m["status"] == "sent" and m["sent"] >= 1
    if m["mode"] == "shadow" and m["status"] == "shadowed":
        waits.append("shadow_only")
        return "shadow_only"
    return "sent" if require(ok and m["sent"] == 1, "report_send") else "failed"


def nav_proof(rot):
    if (
        not marks
        or not rot
        or rot.get("rule_version") != "qp-rotation.v1"
        or rot.get("trade_date") != str(marks[-1]["trade_date"])
    ):
        return False
    current = marks[-1]
    baseline = marks[0]
    prior = max((d for d, opened in calendar.items() if opened and d < day), default=None)
    previous = next((m for m in marks if m["trade_date"] == prior and current["trade_date"] == day), None)
    if rot.get("baseline_date") != str(baseline["trade_date"]) or rot.get("previous_trade_date") != (
        str(prior) if previous else None
    ):
        return False
    for key, field in (("nav", "nav"), ("benchmark", "benchmark_nav"), ("ew", "ew_nav")):
        price = rot.get(field)
        if field not in rot or (price is None) != (current[field] is None):
            return False
        if price is not None and (
            type(price) not in (int, float) or not math.isfinite(price) or price <= 0 or price != float(current[field])
        ):
            return False
        for prefix, reference in (("", baseline), ("daily_", previous)):
            column = prefix + key + "_return"
            if column not in rot:
                return False
            value = rot[column]
            if not reference or not reference[field] or current[field] is None:
                if value is not None:
                    return False
            else:
                expected = float(current[field]) / float(reference[field]) - 1
                if type(value) not in (int, float) or not math.isclose(value, expected, abs_tol=1e-11):
                    return False
    if previous is None:
        waits.append("daily_return_unavailable")
    return True


def accepted_report(acc, signals):
    """Bind the scheduled acceptance to the very same release of the daily report."""
    p = acc["result"]
    delivery = p.get("delivery") or {}
    run = eods.get(signals.get("eod_id"))
    return bool(
        run
        and run["decision_date"] == day
        and signals.get("status") == "ok"
        and p.get("natural_pass") is True
        and p.get("run_quality") == "natural"
        and accepted_timer_run(SimpleNamespace(**run), SimpleNamespace(**acc))
        and type(delivery.get("successful")) is int
        and delivery["successful"] == 1
        and delivery.get("source_job_run_id") == signals["id"]
        and delivery.get("execution_source") == delivery.get("send_execution_source") == "scheduled"
    )


def daily():
    result = {}
    etf, state = single(day, "research.etf_shadow_report", "17:40")
    result["etf"] = {"status": state}
    etfs = [m for m in messages if m["kind"] in ("daily_combined_report", "etf_shadow_report")]
    if etf:
        p = etf["result"]
        ok = (
            p["ok"]
            and p["trade_date"] == str(day)
            and len(etfs) == 1
            and etfs[0]["id"] == etf["id"]
            and etfs[0]["trade_date"] == str(day)
            and p["combined"] == (etfs[0]["kind"] == "daily_combined_report")
            and not p.get("missing")
        )
        if require(ok, "etf_report"):
            msg = etfs[0]
            rot = msg["rotation"] or {}
            scores = msg["scores"] or {}
            coverage = {
                k: {f: (scores.get(k) or {}).get(f) for f in ("eligible", "total", "data_cutoff", "complete", "stale")}
                for k in ("5", "20")
            }
            fields = all(
                "daily_" + key + "_return" in rot and key + "_return" in rot for key in ("nav", "benchmark", "ew")
            )
            valid = fields and all(
                v["complete"] is True
                and isinstance(v["total"], int)
                and isinstance(v["eligible"], int)
                and 0 <= v["eligible"] <= v["total"]
                and v["total"] > 0
                for v in coverage.values()
            )
            row_match = True
            for k, v in coverage.items():
                dbscore = stats.get((scores.get(k) or {}).get("run_id")) or {}
                row_match = (
                    row_match
                    and dbscore.get("label_horizon") == int(k)
                    and v["data_cutoff"] == str(dbscore.get("data_cutoff"))
                    and v["eligible"] == dbscore.get("eligible")
                    and v["total"] == dbscore.get("total")
                )
            nav_ok = nav_proof(rot) if fields else None
            if day >= dt.date(2026, 12, 25) and not require(valid and row_match and nav_ok, "daily_fields_or_values"):
                state = "failed"
            if any(v["stale"] for v in coverage.values()):
                waits.append("stale_scores")
            result["etf"] = dict(
                id=etf["id"],
                status=state,
                combined=p["combined"],
                delivery=receipt(msg, "17:40"),
                coverage=coverage,
                daily_and_cumulative=fields,
                nav_verified=nav_ok,
                score_rows_verified=(row_match if fields else None),
                nav_date=rot.get("trade_date"),
                previous=rot.get("previous_trade_date"),
                daily_nav_available=rot.get("daily_nav_return") is not None,
                baseline=rot.get("baseline_date"),
            )
        else:
            result["etf"]["status"] = "failed"
    signals = [m for m in messages if m["kind"] in ("daily_combined_report", "eod_daily_report")]
    if not signals:
        result["signals"] = {"status": due(day, "17:40", "signal_report")}
    else:
        msg = signals[0]
        combined = msg["kind"] == "daily_combined_report"
        origin = [j for j in jobs if j["id"] == msg["id"]]
        clock = "17:40" if combined else "15:50"
        good = (
            len(signals) == len(origin) == 1
            and msg["trade_date"] == str(day)
            and msg["job_name"] == ("research.etf_shadow_report" if combined else "signals.watchdog")
            and type(msg["eod_id"]) is int
            and eods.get(msg["eod_id"], {}).get("decision_date") == day
            and msg["terminal"] is True
            and origin[0]["result"]["ok"]
            and proven(origin[0], [clock])
        )
        result["signals"] = dict(
            status="ok" if require(good, "signal_report") else "failed",
            id=msg["id"],
            eod_id=msg["eod_id"],
            delivery=receipt(msg, clock),
        )
    acc, state = single(day, "signals.acceptance", "17:50")
    result["acceptance"] = {"status": state}
    if acc:
        p = acc["result"]
        delivery = p.get("delivery") or {}
        ok = accepted_report(acc, result["signals"])
        result["acceptance"] = dict(
            id=acc["id"],
            status="ok" if require(ok, "acceptance") else "failed",
            verdict=p.get("verdict"),
            natural=p.get("natural_pass"),
            send_count=delivery.get("successful"),
        )
    research, state = single(day, "research.compare", "18:10")
    result["research"] = {"status": state}
    if research:
        p = research["result"]
        expected = root / "research-reports" / f"{day}.research-compare.run-{research['id']}.json"
        try:
            doc = json.loads(expected.read_text())
            ok = (
                str(expected) in p["files"]
                and doc["run_id"] == research["id"]
                and doc["trigger"] == "timer"
                and stamp(doc["generated_at"]).date() == day
                and doc["gate_ok"] is True
                and all(doc[k] == p[k] == "PASS" for k in ("business_overall", "notification_overall", "overall"))
            )
        except Exception:
            ok = False
        result["research"] = dict(
            id=research["id"],
            status="ok" if require(ok, "research_compare") else "failed",
            business=p.get("business_overall"),
            notification=p.get("notification_overall"),
            overall=p.get("overall"),
        )
    return result


def main():
    global day, events, native_event_days, historical_events, history_used
    global jobs, eods, samples, messages, stage, audits, last_dual, last_freeze, marks, stats, calendar
    if len(sys.argv) != 2 or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", sys.argv[1]):
        raise ValueError("expected YYYY-MM-DD")
    day = dt.date.fromisoformat(sys.argv[1])
    if not start <= day <= min(now.date(), end):
        raise ValueError("as_of_out_of_range")
    out["as_of"] = str(day)
    events, native_event_days, historical_events = load_events(sys.stdin)
    history_used = {}
    stage = "release"
    require(Path(qp.__file__).resolve().is_relative_to(release / "venv"), "unexpected_import")
    out["content"] = (release / "RELEASE_SHA").read_text().strip()[:12]
    active = engine_fingerprint()["fingerprint_sha256"]
    out["engine"] = active
    require(active == fp, "engine_changed")
    stage = "snapshot"
    calendar, jobs, eods, samples, messages, stats, marks = read_data()
    opens = [d for d in calendar if d >= start and calendar[d]]
    expected = opens[9] if len(opens) >= 10 else None
    horizon = max(day, expected or day)
    gaps = [
        str(start + i * one)
        for i in range((horizon - start).days + 1)
        if start + i * one not in calendar and (start + i * one).weekday() < 5
    ]
    require(not gaps, "calendar_gaps")
    out.update(
        market="open" if calendar.get(day) else "closed" if day in calendar else "unknown",
        projected_end=str(expected) if expected and not gaps else None,
        calendar_gaps=gaps,
    )
    stage = "timers"
    last_freeze = check_timer("qp-research-freeze-daily.timer")
    last_dual = check_timer("qp-research-dual-engine.timer")
    last_rule = check_timer("qp-signals-rule-shadow.timer")
    out["last_timer"] = {
        k: v.isoformat() if v else None for k, v in (("freeze", last_freeze), ("dual", last_dual), ("rule", last_rule))
    }
    stage = "reports"
    if calendar.get(day):
        out["reports"] = daily()
        r, state = single(day, "signals.rule_shadow_outcomes", "16:17")
        if r:
            p = r["result"]
            if not require(p["ok"] and p["as_of"] == str(day) and collection_ok(p), "rule_outcomes"):
                state = "failed"
        out["reports"]["rule_outcomes"] = dict(status=state, checked=r["result"].get("checked") if r else None)
    else:
        out["reports"] = {"status": "non_open_session"}
    stage = "sessions"
    audits = list(map(json.loads, (obs / "audit.jsonl").read_text().splitlines()))
    sessions = [d for d in opens if d <= day][:10]
    rules = [rule_check(d) for d in sessions]
    checked = sum(q["status"] == "ok" for q in rules)
    count = sum(q.get("samples", 0) for q in rules)
    out["rule"] = dict(
        observed=checked,
        status="failed" if any(q["status"] == "failed" for q in rules) else "complete" if checked == 10 else "pending",
        samples=count,
        sample_status="insufficient" if count == 0 else "requires_separate_evaluation",
        rows=rules,
    )
    evidence = []
    for d in sessions:
        rec = frozen_check(d)
        dual_check(d, rec)
        evidence.append(rec)
    stage = "window"
    through = [d for d, r in zip(sessions, evidence, strict=True) if r["dual"] not in ("pending", "not_due")]
    verified = sum(row["dual"] == row["freeze"] == "ok" for row in evidence)
    out["dual"] = dict(observed=verified, rows=evidence, status="pending", dataset_start=study)
    if through:
        cutoff = through[-1]
        valid_frozen = [d for d, r in zip(sessions, evidence, strict=True) if d <= cutoff and r["freeze"] == "ok"]
        if valid_frozen:
            path = datasets / str(valid_frozen[-1])
            win = evaluate_window(obs, calendar=calendar_from_dataset(path), start=start, as_of=cutoff)
            ok = (
                win["status"] in ("pending", "complete")
                and win["observed_days"] == verified == len(through)
                and win["open_days"] == list(map(str, through))
                and win["engine_fingerprint_sha256"] == fp
                and win["dataset_window_start"] == study
                and not any(win[k] for k in ("errors", "failed_days", "missing_days", "calendar_unknown"))
                and all(r.get("receipt_count") == i for i, r in enumerate(evidence[: len(through)], 1))
            )
            out["dual"].update(
                as_of=str(cutoff),
                dataset=str(path),
                observed=win["observed_days"],
                status=win["status"] if require(ok, "dual_window") else "failed",
                proven=verified,
                missing=win["missing_days"],
                failed=[q["date"] for q in win["failed_days"]],
                calendar_unknown=[q["date"] for q in win["calendar_unknown"]],
                errors=[x["code"] for x in win["errors"]],
            )
        else:
            require(False, "no_verified_dataset")
            out["dual"]["status"] = "failed"
    require(Path("/opt/qp/current").resolve() == release, "release_changed_during_check")
    due_later = calendar.get(day) and now < at(day, "18:30")
    out["status"] = (
        "failed"
        if issues
        else "pending"
        if waits
        else "not_due"
        if due_later
        else "pending"
        if checked < 10 or verified < 10
        else "complete"
    )
    out["issues"] = issues
    out["pending"] = waits
    out["historical_schedule_proofs"] = [history_used[run_id] for run_id in sorted(history_used)]


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        out.update(status="failed", issues=issues + [stage + ":" + type(exc).__name__])
    print(json.dumps(out, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
    sys.exit(1 if out["status"] == "failed" else 0)
