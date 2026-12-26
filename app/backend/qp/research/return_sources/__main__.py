"""Compile a local, immutable historical report and CSV audit trail."""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import os
import sys
from pathlib import Path

from qp.research.freeze import FreezeError
from qp.research.personal.market import load_market
from qp.research.personal.report import encoded

from .study import Study, build

TABLES = ("signals", "monthly", "windows", "daily", "fills", "issues", "contributions")


def write_report(study: Study, output: Path, *, fixed_name: bool = False) -> str:
    output.mkdir(mode=0o700, exist_ok=False)
    content = gzip.compress(encoded(study.report), compresslevel=5, mtime=0)
    digest = hashlib.sha256(content).hexdigest()
    name = "sources.json.gz" if fixed_name else f"sources-{digest}.json.gz"
    (output / name).write_bytes(content)
    for kind in TABLES:
        rows = study.tables[kind]
        columns = list(dict.fromkeys(k for row in rows for k in row))
        with (output / f"{kind}.csv").open("x", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=columns)
            if columns:
                writer.writeheader()
            for row in rows:
                # The corporate action confidence is free text from the dataset.
                if "confidence" in row and str(row["confidence"]).lstrip().startswith(("=", "-", "+", "@")):
                    row = {**row, "confidence": "'" + row["confidence"]}
                writer.writerow(row)
    inventory = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in sorted(output.iterdir()))
    (output / "SHA256SUMS").write_text(inventory, encoding="ascii")
    return name


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--fixed-name", action="store_true", help="use a static output name for managed experiments")
    args = parser.parse_args()
    try:
        study = build(load_market(args.dataset, args.manifest_sha256))
        filename = write_report(study, args.out, fixed_name=args.fixed_name)
        print(json.dumps({"report": filename, "status": study.report["status"], "promotion_allowed": False}))
        return 0
    except (FreezeError, OSError, ValueError, ArithmeticError, KeyError, TypeError) as exc:
        print(f"Return attribution failed ({type(exc).__name__}). Verify dataset and output path.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main())
