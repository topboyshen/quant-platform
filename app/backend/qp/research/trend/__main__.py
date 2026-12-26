"""Replay the A-share ETF trend diagnostic in a new private directory."""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

from qp.research.freeze import FreezeError
from qp.research.personal.report import Row, encoded

from .account import CASES
from .signals import Tape, digest, load
from .study import TABLES, Study, build


def _cell(value: Any) -> Any:
    if isinstance(value, (list, dict)):
        return encoded(value).decode()
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _chain(rows: list[Row]) -> None:
    previous = None
    for row in rows:
        if row["previous"] != previous or row["seal"] != digest({k: v for k, v in row.items() if k != "seal"}):
            raise ValueError("broken historical evidence chain")
        previous = row["seal"]


def verify(study: Study) -> None:
    signals = study.tables["signals"]
    decisions = study.tables["decisions"]
    _chain(signals)
    _chain(decisions)
    if not decisions or len(decisions) != study.report["sessions"]:
        raise ValueError("incomplete simulation")
    seals = {s["day"]: s["seal"] for s in signals}
    for i, d in enumerate(decisions):
        if (
            d["signal"] >= d["execution"]
            or (i and decisions[i - 1]["execution"] != d["signal"])
            or seals[d["signal"]] != d["evidence"]
        ):
            raise ValueError("misaligned decision evidence")
    for case in CASES:
        receipts = [r for r in study.tables["receipts"] if r["case"] == case]
        _chain(receipts)
        if receipts[-1]["seal"] != study.report["cases"][case]["receipt"]:
            raise ValueError("changed receipt root")
        daily: dict[str, Row] = {}
        for row in study.tables["daily"]:
            if row["case"] == case:
                daily.setdefault(row["day"], {})[row["book"]] = {
                    k: v for k, v in row.items() if k not in ("case", "book")
                }
        for d, r in zip(decisions, receipts, strict=True):
            if r["decision"] != d["seal"] or r["day"] != d["execution"] or r["accounts"] != digest(daily[r["day"]]):
                raise ValueError("receipt does not match its book or decision")


def write_report(study: Study, out: Path, *, fixed_name: bool = False) -> str:
    verify(study)
    content = gzip.compress(encoded(study.report), compresslevel=5, mtime=0)
    filename = "trend.json.gz" if fixed_name else f"trend-{hashlib.sha256(content).hexdigest()}.json.gz"
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    with (out / filename).open("xb") as f:
        f.write(content)
    for kind in TABLES:
        rows = study.tables[kind]
        fields = list(dict.fromkeys(k for row in rows for k in row))
        with (out / f"{kind}.csv").open("x", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields or ["case", "status"])
            writer.writeheader()
            for row in rows:
                writer.writerow({k: _cell(v) for k, v in row.items()})
    with (out / "SHA256SUMS").open("x", encoding="ascii") as dest:
        for path in sorted(out.iterdir()):
            if path.name != "SHA256SUMS":
                with path.open("rb") as source:
                    dest.write(f"{hashlib.file_digest(source, 'sha256').hexdigest()}  {path.name}\n")
    return filename


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--expenses", type=Path)
    parser.add_argument("--fixed-name", action="store_true")
    args = parser.parse_args()
    try:
        if args.out.exists() or args.out.resolve().is_relative_to(args.dataset.resolve()):
            raise ValueError("new output path required")
        market, classes, scope = load(args.dataset, args.manifest_sha256)
        study = build(Tape(market, classes), scope, expenses=args.expenses)
        name = write_report(study, args.out, fixed_name=args.fixed_name)
        print(json.dumps({"report": name, "status": study.report["verdict"]["status"], "promotion_allowed": False}))
        return 0
    except (FreezeError, OSError, csv.Error, ValueError, ArithmeticError, KeyError, TypeError) as e:
        print(f"Trend simulation failed ({type(e).__name__}). Check input and output paths.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main())
