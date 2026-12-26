"""Validate and archive one supplied dated universe receipt, separate from historical results."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from qp.research.personal.market import CST, Date
from qp.research.personal.report import Row, encoded

from .signals import CLASSES, digest


def _unique(pairs: list[tuple[str, Any]]) -> Row:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate attribute")
    return obj


def _instant(stamp: str) -> dt.datetime:
    value = dt.datetime.fromisoformat(stamp)
    if value.tzinfo is None:
        raise ValueError("time zone required")
    return value.astimezone(CST)


def check(payload: bytes, sha256: str, day: Date) -> Row:
    if hashlib.sha256(payload).hexdigest() != sha256:
        raise ValueError("receipt digest mismatch")
    data = json.loads(payload, object_pairs_hook=_unique)
    if set(data) != {"as_of", "published", "received", "complete", "members"}:
        raise ValueError("unexpected receipt fields")
    published, received = _instant(data["published"]), _instant(data["received"])
    cutoff = dt.datetime.combine(day, dt.time(15), tzinfo=CST)
    if (
        data["as_of"] != str(day)
        or received.date() != day
        or published > received
        or received > cutoff
        or data["complete"] is not True
        or not isinstance(data["members"], list)
        or not data["members"]
    ):
        raise ValueError("missing, late or future roster")
    seen = set()
    active = {}
    required = {
        "code",
        "category",
        "index",
        "effective",
        "visible",
        "status",
        "domestic_equity",
        "leveraged",
        "source_sha256",
        "disposition_sha256",
    }
    for member in data["members"]:
        if set(member) != required:
            raise ValueError("missing universe evidence")
        c = member["code"]
        if (
            not re.fullmatch("[0-9]{6}", c)
            or c in seen
            or member["category"] not in CLASSES
            or not re.fullmatch(r"[A-Za-z0-9._-]{1,48}", member["index"])
            or member["domestic_equity"] is not True
            or member["leveraged"] is not False
            or member["status"] not in {"active", "suspended", "terminated"}
            or Date.fromisoformat(member["effective"]) > day
            or _instant(member["visible"]) > received
            or not re.fullmatch("[a-f0-9]{64}", member["source_sha256"])
        ):
            raise ValueError("unverified or duplicate member")
        seen.add(c)
        disposition = member["disposition_sha256"]
        if member["status"] == "terminated":
            if not disposition or not re.fullmatch("[a-f0-9]{64}", disposition):
                raise ValueError("unresolved termination")
        elif disposition is not None:
            raise ValueError("unexpected disposition")
        elif member["status"] == "active":
            active[c] = member["index"]
    record = {
        "source": sha256,
        "data": data,
        "active_indices": active,
        "forward_trials_added": 0,
        "authenticity_verified": False,
        "promotion_allowed": False,
    }
    return {**record, "seal": digest(record)}


def archive(source: Path, sha256: str, day: Date, out: Path) -> Path:
    if source.is_symlink() or not source.is_file() or source.stat().st_size > 8_000_000:
        raise ValueError("expected a local roster")
    record = check(source.read_bytes(), sha256, day)
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = out / f"{day}.json"
    with target.open("xb") as f:
        f.write(encoded(record))
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--day", type=Date.fromisoformat, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    archive(args.input, args.sha256, args.day, args.out)


if __name__ == "__main__":
    os.umask(0o077)
    main()
