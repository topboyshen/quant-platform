"""Create a checksummed historical precursor report. No trading or service connections."""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import os
import sys
from collections.abc import Callable
from decimal import InvalidOperation
from pathlib import Path

from qp.research.freeze import FreezeError
from qp.research.industry.members import Stocks
from qp.research.industry.prepare import sha
from qp.research.industry.signals import inputs
from qp.research.leaders.__main__ import cell
from qp.research.leaders.tape import Tape
from qp.research.personal.report import encoded

from .study import Study, build
from .validation import verify


def write_report(study: Study, out: Path, fixed_name: bool = False) -> str:
    verify(study)
    return export(study, out, fixed_name, "precursor")


def export(study: Study, out: Path, fixed_name: bool, prefix: str) -> str:
    data = gzip.compress(encoded(study.report), compresslevel=5, mtime=0)
    name = f"{prefix}.json.gz" if fixed_name else f"{prefix}-{hashlib.sha256(data).hexdigest()}.json.gz"
    out.mkdir(exist_ok=False, parents=True, mode=0o700)
    (out / name).write_bytes(data)
    for table in study.tables:
        rows = study.tables[table]
        columns = list(dict.fromkeys(k for r in rows for k in r))
        with (out / (table + ".csv")).open("x", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns or ["band", "case", "book"])
            writer.writeheader()
            for r in rows:
                writer.writerow({k: cell(v) for k, v in r.items()})
    checks = [f"{sha(p)}  {p.name}\n" for p in sorted(out.iterdir())]
    (out / "SHA256SUMS").write_text("".join(checks), encoding="ascii")
    return name


def main() -> int:
    return invoke(__doc__, build, write_report, "Precursor")


def invoke(
    description: str | None, build_study: Callable[..., Study], writer: Callable[[Study, Path, bool], str], label: str
) -> int:
    parser = argparse.ArgumentParser(description=description)
    for k in ("dataset", "stocks", "trading", "parent", "out"):
        parser.add_argument("--" + k, required=True, type=Path)
    for k in (
        "manifest-sha256",
        "stocks-sha256",
        "trading-sha256",
        "signal-root",
        "parent-sha256",
        "trades-sha256",
    ):
        parser.add_argument("--" + k, required=True)
    parser.add_argument("--fixed-name", action="store_true")
    args = parser.parse_args()
    try:
        if (
            args.out.exists()
            or args.out.is_symlink()
            or any(
                args.out.resolve().is_relative_to(p.resolve())
                for p in (args.dataset, args.stocks, args.trading, args.parent.parent)
            )
        ):
            raise ValueError("choose a new output outside the inputs")
        stocks = Stocks.read(args.stocks, args.stocks_sha256)
        market, source = inputs(args.dataset, args.manifest_sha256, stocks)
        tape = Tape.read(args.trading, args.trading_sha256, stocks, market)
        study = build_study(tape, source, args.signal_root, args.parent, args.parent_sha256, args.trades_sha256)
        filename = writer(study, args.out, args.fixed_name)
        print(json.dumps(dict(report=filename, status=study.report["verdict"]["status"], promotion_allowed=False)))
        return 0
    except (
        FreezeError,
        EOFError,
        AttributeError,
        OSError,
        csv.Error,
        InvalidOperation,
        ArithmeticError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
    ) as err:
        print(
            f"{label} replay rejected ({type(err).__name__}). Check the frozen inputs, clock and ledger.",
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main())
