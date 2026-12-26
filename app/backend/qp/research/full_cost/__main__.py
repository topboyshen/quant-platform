"""Generate local research evidence without contacting a database, broker or quote service."""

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
from qp.research.personal.market import load_market
from qp.research.personal.report import encoded

from .account import Rates
from .study import TABLES, Study, build


def _cell(value: Any) -> Any:
    if isinstance(value, (list, dict)):
        return encoded(value).decode()
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def write_report(study: Study, output: Path, *, fixed_name: bool = False) -> str:
    content = gzip.compress(encoded(study.report), compresslevel=5, mtime=0)
    digest = hashlib.sha256(content).hexdigest()
    filename = "costs.json.gz" if fixed_name else f"costs-{digest}.json.gz"
    output.mkdir(mode=0o700, exist_ok=False)
    (output / filename).write_bytes(content)
    for kind in TABLES:
        rows = study.tables[kind]
        fields = list(dict.fromkeys(k for row in rows for k in row))
        if not fields:
            fields = (
                [
                    "cost",
                    "line",
                    "day",
                    "kind",
                    "owner",
                    "treatment",
                    "cash",
                    "minutes",
                    "rate",
                    "time",
                    "active",
                    "reference",
                    "sign",
                    "priced_at",
                    "mark",
                    "factor",
                    "month_factor",
                ]
                if kind == "expenses"
                else ["cost", "start", "mode", "book", "day", "code", "kind", "reason"]
            )
        with (output / f"{kind}.csv").open("x", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            for row in rows:
                writer.writerow({k: _cell(v) for k, v in row.items()})
    inventory = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in sorted(output.iterdir()))
    (output / "SHA256SUMS").write_text(inventory, encoding="ascii")
    return filename


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--fixed-name", action="store_true")
    parser.add_argument("--expenses", type=Path)
    parser.add_argument(
        "--rates", type=float, nargs=5, metavar=("COMMISSION", "MINIMUM", "SLIP", "BUY_EXTRA", "SELL_EXTRA")
    )
    parser.add_argument("--receipt", nargs=4, metavar=("COST", "BOOK", "MONTH", "CSV"))
    args = parser.parse_args()
    try:
        if args.out.resolve().is_relative_to(args.dataset.resolve()):
            raise ValueError("keep frozen inputs read-only")
        rates = Rates(*args.rates) if args.rates else None
        receipt = (*args.receipt[:3], Path(args.receipt[3])) if args.receipt else None
        market = load_market(args.dataset, args.manifest_sha256)
        study = build(market, expenses=args.expenses, custom=rates, receipt=receipt)
        filename = write_report(study, args.out, fixed_name=args.fixed_name)
        print(json.dumps({"report": filename, "status": study.report["status"], "promotion_allowed": False}))
        return 0
    except (FreezeError, OSError, csv.Error, ValueError, ArithmeticError, KeyError, TypeError) as exc:
        print(
            f"Full-cost replay failed ({type(exc).__name__}). Check input, coverage and output path.", file=sys.stderr
        )
        return 2


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main())
