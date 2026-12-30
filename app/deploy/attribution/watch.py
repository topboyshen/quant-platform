"""Append one scheduled record to an existing C13 observation chain."""

import argparse
import datetime as dt
import fcntl
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
CST = ZoneInfo("Asia/Shanghai")
RECORD_FIELDS = frozenset(
    {
        "as_of",
        "db_read_only",
        "is_open",
        "source_time",
        "promotion_allowed",
        "errors",
        "scores",
        "score_coverage",
        "session_index",
        "seal",
        "diagnostic",
        "diagnostic_result",
        "study",
        "study_result",
    }
)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inventory(root):
    files = {}
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"linked runtime file: {path.name}")
        if path.is_file() and path != root / "runtime.json":
            files[path.relative_to(root).as_posix()] = digest(path)
    return files


def verified(path, expected):
    if path.is_symlink() or digest(path) != expected:
        raise ValueError(f"unexpected digest: {path.name}")
    return json.loads(path.read_bytes())


def read_records(folder, today, registration, anchor=None, runtime=None):
    """Verify the inherited prefix before trusting scores or pending seals."""
    if not folder.is_dir() or folder.is_symlink():
        raise ValueError("missing records directory")
    previous, tail = None, None
    prior, scores = {}, {}
    found = anchor is None
    for path in sorted(folder.glob("*.json")):
        record = json.loads(path.read_bytes())
        day = path.stem
        if (
            path.is_symlink()
            or dt.date.fromisoformat(day).isoformat() != day
            or record["as_of"] != day
            or not valid_clock(record, day)
            or day > today
            or record["prior_record_sha256"] != previous
            or record["registration_sha256"] != registration
            or record["preflight"] is not False
            or record["db_read_only"] is not True
            or record["promotion_allowed"] is not False
        ):
            raise ValueError(f"invalid daily record: {day}")
        if found and runtime and record.get("runtime_sha256") != runtime:
            raise ValueError(f"unbound runtime: {day}")
        if "seal" in record:
            prior[day] = record["seal"]
        if record.get("score_coverage") and record["is_open"] and day >= "2027-01-01":
            scores[day] = next(r for r in record["scores"] if r["horizon"] == 20)
        previous = digest(path)
        tail = {"day": day, "sha256": previous}
        if tail == anchor:
            found = True
    if not found:
        raise ValueError("missing or changed historical anchor")
    return tail, {"prior": prior, "scores": scores}


def append(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            payload = json.dumps(
                data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False
            )
            stream.write((payload + "\n").encode())
            stream.flush()
            os.fsync(stream.fileno())
            tmp.chmod(0o400)
            os.link(tmp, path)
        finally:
            tmp.unlink()


def reader(root, chain, check):
    # No application env file, user site, editable install or release interpreter.
    command = [
        "/usr/bin/sudo",
        "-n",
        "-u",
        "qp",
        "--",
        "/usr/bin/env",
        "-i",
        "PATH=/usr/bin:/bin",
        "PGOPTIONS=-c default_transaction_read_only=on",
        "/usr/bin/python3",
        "-ISB",
        str(root / "read.py"),
    ]
    if check:
        command.append("--check")
    proc = subprocess.run(
        command,
        check=False,
        capture_output=True,
        cwd="/",
        text=True,
        timeout=90,
        input="" if check else json.dumps(chain, allow_nan=False),
    )
    if proc.returncode:
        raise RuntimeError(
            f"read-only reader failed ({proc.returncode}), no observation written"
        )
    report = json.loads(proc.stdout)
    if report.get("db_read_only") is not True:
        raise ValueError("missing read-only transaction")
    return report


def valid_clock(record, day):
    stamp = dt.datetime.fromisoformat(record["source_time"])
    return (
        stamp.tzinfo is not None
        and stamp.astimezone(CST).date().isoformat() == day
        and stamp.astimezone(CST).hour >= 18
    )


def observe(study, root, stamp, check):
    today = stamp.date().isoformat()
    registration = os.environ["QP_STUDY_SHA256"]
    runtime = os.environ["QP_OBSERVER_SHA256"]
    plan = verified(study / "registration.json", registration)
    if plan["live_writes"] is not False or plan["promotion_allowed"] is not False:
        raise ValueError("unexpected study permissions")
    manifest = verified(root / "runtime.json", runtime)
    if (
        manifest["registration_sha256"] != registration
        or manifest["files"].get("ATTRIBUTION.md") != plan["protocol_sha256"]
        or inventory(root) != manifest["files"]
    ):
        raise ValueError("runtime or registration drift")
    folder = study / "records"
    tail, chain = read_records(folder, today, registration, manifest["anchor"], runtime)
    if check:
        if reader(root, {}, True) != {"db_read_only": True}:
            raise ValueError("unexpected readiness response")
        print("Read-only runtime verified, no sample taken")
        return
    if not (
        plan["start"] <= today <= plan["through"]
        and stamp.weekday() < 5
        and stamp.time() >= dt.time(18, 5)
    ):
        raise ValueError("outside review window")
    current = folder / f"{today}.json"
    if current.exists():
        report = json.loads(current.read_bytes())
        print("Already recorded", today)
    else:
        report = reader(root, chain, False)
        if (
            report["as_of"] != today
            or not valid_clock(report, today)
            or report["db_read_only"] is not True
            or (type(report["is_open"]) is not bool and not report["errors"])
            or report["promotion_allowed"] is not False
            or not isinstance(report["errors"], list)
            or not report.keys() <= RECORD_FIELDS
        ):
            raise ValueError("invalid daily report")
        report.update(
            prior_record_sha256=tail["sha256"] if tail else None,
            registration_sha256=registration,
            runtime_sha256=runtime,
            preflight=False,
        )
        append(current, report)
        print("Recorded", today, "open", report["is_open"], "sealed", "seal" in report)
    if report["errors"] or (report["is_open"] and not report.get("score_coverage")):
        raise RuntimeError("Incomplete daily evidence. See the stored record.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    with (args.study / "watch.lock").open("r") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        observe(args.study, ROOT, dt.datetime.now(CST), args.check)
