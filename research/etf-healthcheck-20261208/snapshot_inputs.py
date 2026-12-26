"""Extract only the dated scores and price fields used by the frozen ETF study.

Standard library only. The source account needs no access to the output directory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from datetime import date
from pathlib import Path

START = "2026-11-16"


def check_master(path: Path) -> str:
    # immutable SQLite readers ignore an active WAL. Reject one before opening
    # the file, and recheck the file and sidecars after fetching all rows.
    if any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError("SQLite sidecar present; use a quiescent snapshot")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def capture(master: Path, scores: Path, calendar: Path, through: str) -> dict:
    through = date.fromisoformat(through).isoformat()
    if through < START:
        raise ValueError("cutoff precedes original anchor")
    master = master.resolve(strict=True)
    digest = check_master(master)
    with closing(sqlite3.connect(master.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        rows = db.execute(
            """SELECT a.date, a.code, a.adj_open, a.adj_close, b.open, b.high, b.low, b.close
               FROM adjust_factor a LEFT JOIN bar b USING (date, code)
               WHERE a.date BETWEEN ? AND ? ORDER BY a.date, a.code""",
            (START, through),
        ).fetchall()
        last = db.execute("SELECT max(date) FROM adjust_factor").fetchone()[0]
    if digest != check_master(master):
        raise ValueError("master changed during read")
    dated = {}
    for path in sorted(scores.glob("etf-score-????-??-??.json")) + sorted(
        scores.glob("etf-score-5d-????-??-??.json")
    ):
        if START <= path.stem[-10:] <= through:
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"unexpected score path {path.name}")
            dated[path.name] = path.read_bytes().decode("utf-8")
    return {
        "through": through,
        "master_sha256": digest,
        "master_last_date": last,
        "calendar": calendar.read_bytes().decode("utf-8"),
        "scores": dated,
        "prices": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("master", "scores", "calendar"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--through", required=True)
    args = parser.parse_args()
    if sys.stdout.isatty():
        parser.error("redirect private snapshot to a new file")
    print(json.dumps(capture(**vars(args)), ensure_ascii=False, separators=(",", ":"), allow_nan=False))
