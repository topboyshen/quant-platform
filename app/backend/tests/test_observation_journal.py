"""Journal evidence survives log rotation without accepting conflicting events."""

import datetime as dt
import hashlib
import json
import os
import stat
from pathlib import Path
from runpy import run_path

import pytest

pytestmark = pytest.mark.assets
COLLECTOR = Path(__file__).resolve().parents[3] / "app/deploy/observation/journal-evidence"


def journal_row(collector, day, cursor, *, kind=0, invocation="1" * 32):
    when = dt.datetime.combine(day, dt.time(18, 30, kind), collector["CST"])
    return {
        "UNIT": "qp-job@research.dual_engine.service",
        "INVOCATION_ID": invocation,
        "MESSAGE_ID": collector["KINDS"][kind],
        "__REALTIME_TIMESTAMP": str(int(when.timestamp()) * 1_000_000),
        "__CURSOR": f"s={cursor}",
        "_BOOT_ID": "2" * 32,
    }


def test_archive_merges_replayed_events_and_keeps_rotated_history():
    collector = run_path(str(COLLECTOR))
    merge = collector["merge_events"]
    first = dt.date(2026, 12, 23)
    next_day = dt.date(2026, 12, 24)
    start = journal_row(collector, first, "1")
    finish = journal_row(collector, first, "2", kind=1)
    next_start = journal_row(collector, next_day, "3", invocation="3" * 32)
    assert merge([start, finish], [next_start], next_day) == [start, finish, next_start]
    assert merge([start, finish, next_start], [start], first) == [start, finish, next_start]


@pytest.mark.parametrize("conflict", ["invocation", "cursor", "future"])
def test_archive_rejects_conflicting_or_out_of_range_events(conflict):
    collector = run_path(str(COLLECTOR))
    day = dt.date(2026, 12, 23)
    original = journal_row(collector, day, "1")
    changes = {
        "invocation": {"__CURSOR": "s=2"},
        "cursor": {"INVOCATION_ID": "3" * 32},
        "future": {
            "__REALTIME_TIMESTAMP": journal_row(collector, day + dt.timedelta(days=1), "1")["__REALTIME_TIMESTAMP"],
        },
    }
    with pytest.raises(ValueError, match="journal event"):
        collector["merge_events"]([original], [dict(original, **changes[conflict])], day)


@pytest.mark.parametrize("conflict", ["service", "boot", "chronology", "same_time"])
def test_both_halves_must_belong_to_one_ordered_invocation(conflict):
    collector = run_path(str(COLLECTOR))
    day = collector["START"]
    start = journal_row(collector, day, "1")
    finish = journal_row(collector, day, "2", kind=1)
    merge = collector["merge_events"]
    assert merge([finish], [], day) == [finish]
    assert merge([finish], [start], day) == [start, finish]
    if conflict == "service":
        finish["UNIT"] = collector["UNITS"][0]
    elif conflict == "boot":
        finish["_BOOT_ID"] = "3" * 32
    else:
        start["__REALTIME_TIMESTAMP"] = str(int(finish["__REALTIME_TIMESTAMP"]) + int(conflict == "chronology"))
    with pytest.raises(ValueError, match="conflicting journal events"):
        merge([start], [finish], day)


def prior_receipt():
    rule = {
        "day": "2026-12-23",
        "status": "ok",
        "coverage": "40/40",
        "attempts": [
            {"id": 64743, "state": "blocked", "checked": 38},
            {"id": 64790, "state": "succeeded", "checked": 40},
        ],
    }
    dual = {"day": "2026-12-23", "freeze": "ok", "freeze_id": 65053, "dual": "ok", "dual_id": 65080}
    daily = {
        "as_of": "2026-12-29",
        "status": "pending",
        "issues": [],
        "pending": [],
        "rule": {"rows": [rule, {"day": "2026-12-24"}]},
        "dual": {"rows": [dual, {"day": "2026-12-24"}]},
    }
    return {
        "check": "research",
        "ok": True,
        "exit": 0,
        "report": {"status": "DAY_VERIFIED", "issues": [], "daily_check": daily},
    }


def checkpoints(prior):
    digest = hashlib.sha256(prior).hexdigest()
    return [
        {
            "source": "verified_syslog_checkpoint",
            "UNIT": unit,
            "job_id": job,
            "started_at": f"2026-12-23T{clock}:01.300000+08:00",
            "finished_at": f"2026-12-23T{clock}:12.300000+08:00",
            "prior_receipt_sha256": digest,
            "invocation_id": invocation,
        }
        for unit, job, clock, invocation in (
            ("qp-job@signals.rule_shadow.service", 64790, "16:00", None),
            ("qp-job@research.freeze_daily.service", 65053, "18:15", "1" * 32),
            ("qp-job@research.dual_engine.service", 65080, "18:30", "2" * 32),
        )
    ]


def test_historical_checkpoint_requires_intact_prior_receipt(monkeypatch):
    collector = run_path(str(COLLECTOR))
    prior = json.dumps(prior_receipt()).encode()
    rows = checkpoints(prior)
    checkpoint = collector["read_checkpoint"]
    monkeypatch.setitem(
        checkpoint.__globals__,
        "read_private_bytes",
        lambda path: collector["jsonl"](rows).encode() if path.suffix == ".jsonl" else prior,
    )
    assert checkpoint(Path("syslog-checkpoint.jsonl")) == rows
    rows[2]["invocation_id"] = rows[1]["invocation_id"]
    with pytest.raises(ValueError, match="invalid historical syslog checkpoint"):
        checkpoint(Path("syslog-checkpoint.jsonl"))
    rows = checkpoints(prior)
    prior += b" changed"
    with pytest.raises(ValueError, match="invalid historical syslog checkpoint"):
        checkpoint(Path("syslog-checkpoint.jsonl"))


@pytest.mark.parametrize(
    "field,bad",
    [
        ("ok", False),
        ("exit", 1),
        ("report.status", "REVIEW"),
        ("report.issues", ["unknown"]),
        ("report.daily_check.as_of", "2026-12-28"),
        ("report.daily_check.pending", ["missing"]),
        ("report.daily_check.rule.rows.0.day", "2026-12-24"),
        ("report.daily_check.rule.rows.0.coverage", "39/40"),
        ("report.daily_check.rule.rows.0.attempts.1.id", 64743),
        ("report.daily_check.rule.rows.0.attempts.1.state", "blocked"),
        ("report.daily_check.rule.rows.0.attempts.1.checked", 39),
        ("report.daily_check.dual.rows.0.freeze", "failed"),
        ("report.daily_check.dual.rows.0.freeze_id", 65054),
        ("report.daily_check.dual.rows.0.dual_id", 65081),
        ("report.daily_check.dual.rows.1.day", "2026-12-23"),
    ],
)
def test_matching_digest_cannot_replace_successful_prior_verification(monkeypatch, field, bad):
    collector = run_path(str(COLLECTOR))
    receipt = prior_receipt()
    row = receipt
    *keys, name = field.split(".")
    for key in keys:
        row = row[int(key) if key.isdigit() else key]
    row[name] = bad
    prior = json.dumps(receipt).encode()
    data = collector["jsonl"](checkpoints(prior)).encode()
    checkpoint = collector["read_checkpoint"]
    monkeypatch.setitem(
        checkpoint.__globals__, "read_private_bytes", lambda path: data if path.suffix == ".jsonl" else prior
    )
    with pytest.raises(ValueError, match="invalid prior verification"):
        checkpoint(Path("syslog-checkpoint.jsonl"))


def test_collect_keeps_native_events_on_failure_and_never_emits_future_days(monkeypatch, tmp_path):
    collector = run_path(str(COLLECTOR))
    collect = collector["collect"]
    state = tmp_path / "private"
    state.mkdir(mode=0o700)
    first = collector["START"]
    later = first + dt.timedelta(days=1)
    start = journal_row(collector, first, "1")
    finish = journal_row(collector, first, "2", kind=1)
    other = journal_row(collector, later, "3", invocation="3" * 32)
    fresh = [start]
    monkeypatch.setitem(collect.__globals__, "STATE", state)
    monkeypatch.setitem(collect.__globals__, "get_live_events", lambda day: fresh)

    # Keep the real lock, mode checks, fsync and atomic rename. Only ownership
    # is simulated so the test never needs root or the system journal.
    def as_root(info):
        fields = list(info)
        fields[stat.ST_UID] = 0
        return os.stat_result(fields)

    lstat, fstat = Path.lstat, os.fstat
    monkeypatch.setattr(Path, "lstat", lambda p: as_root(lstat(p)) if p == state else lstat(p))
    monkeypatch.setattr(os, "fstat", lambda fd: as_root(fstat(fd)))
    checkpoint = state / "syslog-checkpoint.jsonl"
    checkpoint.write_text("{}\n")
    checkpoint.chmod(0o600)
    with pytest.raises(ValueError, match="missing prior verification"):
        collect(first)
    archive = state / "events.jsonl"
    assert stat.S_IMODE(archive.stat().st_mode) == 0o600
    assert collector["read_jsonl"](archive.read_bytes()) == [start]
    checkpoint.unlink()
    fresh[:] = [finish, other]
    assert collect(later) == [start, finish, other]
    inode = archive.stat().st_ino
    fresh.clear()
    assert collect(first) == [start, finish]
    assert collect(later) == [start, finish, other]
    assert archive.stat().st_ino == inode
    archive.chmod(0o644)
    with pytest.raises(ValueError, match="unsafe journal evidence file"):
        collect(first)
