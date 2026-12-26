"""Build local monthly personal statements or compare one against a sanitized CSV."""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import os
import sys
import zlib
from pathlib import Path

from qp.research.freeze import FreezeError

from .ledger import INITIAL, MONTHLY
from .market import load_market
from .receipts import reconcile
from .report import FORMAT, build, case_key, read_deposits, write_report


def compare(args: argparse.Namespace) -> int:
    p = args.report
    if p.is_symlink() or not p.is_file() or p.stat().st_size > 32_000_000:
        raise ValueError("invalid report file")
    content = p.read_bytes()
    if p.name != f"personal-{hashlib.sha256(content).hexdigest()}.json.gz":
        raise ValueError("invalid report digest")
    with gzip.open(io.BytesIO(content), "rb") as f:
        raw = f.read(96_000_001)
    if len(raw) > 96_000_000:
        raise ValueError("report too large")
    data = json.loads(raw)
    if not isinstance(data, dict) or data["initial"] != INITIAL or data["monthly_target"] != MONTHLY:
        raise ValueError("invalid scenario")
    if (
        data["format"] != FORMAT
        or data["promotion_allowed"] is not False
        or data["simulation_only"] is not True
        or data["broker"] != "unverified"
    ):
        raise ValueError("invalid simulation report")
    key = case_key(args.start, "raw", 1, args.draw)
    if args.start != "full" and args.start not in data["starts"]:
        raise ValueError("invalid rolling start")
    rows = data["cases"][key]["c13"]
    selected = [r for r in rows if r["month"] == args.month]
    if len(selected) != 1:
        raise ValueError("no unique statement")
    result = reconcile(selected[0], args.receipts, data["sessions"])
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 0 if result["status"] == "matched_entries" else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    generate = sub.add_parser("build")
    generate.add_argument("--dataset", type=Path, required=True)
    generate.add_argument("--manifest-sha256", required=True)
    generate.add_argument("--deposits", type=Path)
    generate.add_argument("--out", type=Path, required=True)
    match = sub.add_parser("reconcile")
    match.add_argument("--report", type=Path, required=True)
    match.add_argument("--start", default="full", help="full or first month of rolling year")
    match.add_argument("--draw", action="store_true")
    match.add_argument("--month", required=True, help="statement YYYY-MM")
    match.add_argument("--receipts", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "reconcile":
            return compare(args)
        if args.out.exists() or args.out.is_symlink():
            raise ValueError("output exists")
        market = load_market(args.dataset, args.manifest_sha256)
        data = build(market, read_deposits(args.deposits, market))
        name = write_report(data, args.out)
        print(
            json.dumps(
                {
                    "report": name,
                    "months": len(market.complete_months),
                    "simulation_only": True,
                    "summary": data["summary"]["raw/1/c13"],
                },
                allow_nan=False,
            )
        )
        return 0
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        csv.Error,
        FreezeError,
        EOFError,
        zlib.error,
        AttributeError,
        OverflowError,
        RecursionError,
    ) as exc:
        # Do not include paths, source rows or identifiers on user-facing channels.
        print(
            f"Personal statement failed ({type(exc).__name__}). Check input format, dates, digest and output path.",
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main())
