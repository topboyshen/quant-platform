"""Replay the dated industry diagnostic into a new private directory."""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from qp.research.freeze import FreezeError
from qp.research.personal.report import Row, encoded
from qp.research.trend.signals import digest

from . import BANDS, BOOKS, BY_CODE, CASES, GROUPS
from .members import Stocks
from .signals import inputs
from .study import TABLES, Study, build, evaluate


def _check(rows: list[Row], root: str) -> None:
    previous = None
    for row in rows:
        if row["previous"] != previous or row["seal"] != digest({k: v for k, v in row.items() if k != "seal"}):
            raise ValueError("broken evidence chain")
        previous = row["seal"]
    if not previous or previous != root:
        raise ValueError("invalid root")


def verify(study: Study) -> None:
    report, tables = study.report, study.tables
    _check(tables["signals"], report["signal_root"])
    candidates: dict[str, Row] = defaultdict(dict)
    for r in tables["universe"]:
        if r["code"] in candidates[r["day"]]:
            raise ValueError("duplicate ETF evidence")
        candidates[r["day"]][r["code"]] = r
    seals = {}
    for s in tables["signals"]:
        day = s["day"]
        if day in seals or candidates[day].keys() != BY_CODE.keys() or s["rows_sha256"] != digest(candidates[day]):
            raise ValueError("changed ETF evidence")
        seals[day] = s["seal"]
    if seals.keys() != candidates.keys():
        raise ValueError("unknown close")
    expected = {(day, group) for day in candidates if day >= "2020-01-02" for group in GROUPS}
    for r in tables["industries"]:
        if r["group"] not in GROUPS or r["day"] not in candidates:
            continue
        if (r["day"], r["group"]) not in expected:
            raise ValueError("duplicate industry evidence")
        expected.remove((r["day"], r["group"]))
        code = GROUPS[r["group"]][0]
        if candidates[r["day"]][code]["industry_sha256"] != digest(r):
            raise ValueError("changed industry evidence")
    if expected:
        raise ValueError("missing industry evidence")
    for band in BANDS:
        result = report["bands"][band]
        decisions = [{k: v for k, v in r.items() if k != "band"} for r in tables["decisions"] if r["band"] == band]
        if len(decisions) != result["sessions"] or not decisions:
            raise ValueError("incomplete band")
        _check(decisions, decisions[-1]["seal"])
        for i, d in enumerate(decisions):
            if (
                d["signal"] >= d["execution"]
                or (i and decisions[i - 1]["execution"] != d["signal"])
                or seals[d["signal"]] != d["evidence"]
            ):
                raise ValueError("decision clock mismatch")
        for case in CASES:
            receipts = [r for r in tables["receipts"] if r["band"] == band and r["case"] == case]
            _check(receipts, result["cases"][case]["receipt"])
            daily: dict[str, Row] = defaultdict(dict)
            for row in tables["daily"]:
                if row["band"] == band and row["case"] == case:
                    if row["book"] in daily[row["day"]]:
                        raise ValueError("duplicate account")
                    daily[row["day"]][row["book"]] = {k: v for k, v in row.items() if k not in ("band", "case", "book")}
            if len(daily) != len(decisions):
                raise ValueError("missing account days")
            for i, (d, r) in enumerate(zip(decisions, receipts, strict=True)):
                books = daily[r["day"]]
                if (
                    set(books) != set(BOOKS)
                    or r["decision"] != d["seal"]
                    or r["day"] != d["execution"]
                    or r["accounts"] != digest(books)
                ):
                    raise ValueError("receipt does not match execution")
                for k, record in books.items():
                    lag = int(k == "D" and case == "late")
                    selected = decisions[i - lag] if i >= lag else None
                    choice = selected if selected and selected["scheduled"] else None
                    if record["risk_close"] != d["signal"] or record["decision"] != (
                        choice["signal"] if choice else None
                    ):
                        raise ValueError("account read the wrong close")
                    if choice and choice["reselect"]:
                        intended = [c for c in choice["baskets"][k] if c not in d["forced"]]
                        if record["mode"] != "rebuild" or record["basket"] != intended:
                            raise ValueError("selection does not match plan")
                    elif record["mode"] == "rebuild":
                        raise ValueError("unscheduled selection")
        if evaluate(result["cases"]) != result["verdict"]:
            raise ValueError("invalid conclusion")
    if report["verdict"] != report["bands"]["recent"]["verdict"] or report["promotion_allowed"] is not False:
        raise ValueError("cannot promote historical results")


def cell(value: Any) -> Any:
    if isinstance(value, (list, dict, tuple)):
        return encoded(value).decode()
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def write_report(study: Study, out: Path, *, fixed_name: bool = False) -> str:
    verify(study)
    blob = gzip.compress(encoded(study.report), compresslevel=5, mtime=0)
    filename = "industry.json.gz" if fixed_name else f"industry-{hashlib.sha256(blob).hexdigest()}.json.gz"
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    with (out / filename).open("xb") as f:
        f.write(blob)
    for kind in TABLES:
        rows = study.tables[kind]
        fields = list(dict.fromkeys(k for row in rows for k in row))
        with (out / f"{kind}.csv").open("x", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields or ["band", "case", "status"])
            writer.writeheader()
            for row in rows:
                writer.writerow({k: cell(v) for k, v in row.items()})
    with (out / "SHA256SUMS").open("x", encoding="ascii") as dest:
        for path in sorted(out.iterdir()):
            if path.name != "SHA256SUMS":
                with path.open("rb") as source:
                    dest.write(f"{hashlib.file_digest(source, 'sha256').hexdigest()}  {path.name}\n")
    return filename


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("dataset", "stocks", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--stocks-sha256", required=True)
    parser.add_argument("--fixed-name", action="store_true")
    args = parser.parse_args()
    try:
        if args.out.exists() or any(
            args.out.resolve().is_relative_to(p.resolve()) for p in (args.stocks, args.dataset)
        ):
            raise ValueError("new output path required")
        stocks = Stocks.read(args.stocks, args.stocks_sha256)
        market, scope = inputs(args.dataset, args.manifest_sha256, stocks)
        study = build(market, scope, stocks)
        name = write_report(study, args.out, fixed_name=args.fixed_name)
        print(json.dumps({"report": name, "status": study.report["verdict"]["status"], "promotion_allowed": False}))
        return 0
    except (FreezeError, OSError, csv.Error, ValueError, ArithmeticError, KeyError, TypeError, IndexError) as e:
        print(f"Industry replay failed ({type(e).__name__}). Check inputs and private output.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main())
