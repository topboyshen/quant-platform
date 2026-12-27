"""Produce one private, deterministic historical stock selection study from pinned inputs."""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import os
import sys
from collections import defaultdict
from decimal import InvalidOperation
from pathlib import Path

from qp.research.freeze import FreezeError
from qp.research.industry import BANDS
from qp.research.industry.members import Stocks
from qp.research.industry.prepare import sha
from qp.research.industry.signals import inputs
from qp.research.personal.report import Row, encoded
from qp.research.trend.signals import digest

from . import BOOKS, CASES, FORMAT, PROTOCOL
from .inference import verdict
from .signals import rank
from .study import TABLES, Study, build
from .tape import Tape


def check_chain(rows: list[Row], root: str) -> None:
    previous = None
    for r in rows:
        if r["previous"] != previous or digest({k: v for k, v in r.items() if k != "seal"}) != r["seal"]:
            raise ValueError("broken ledger or plan chain")
        previous = r["seal"]
    if not previous or previous != root:
        raise ValueError("incorrect final seal")


def verify(study: Study) -> None:
    r = study.report
    if (
        r["format"] != FORMAT
        or r["protocol"] != PROTOCOL
        or r["promotion_allowed"] is not False
        or r["forward_samples"] != 0
        or r["actual_expenses"] is not False
        or r["historical"] is not True
        or r["verdict"] != r["bands"]["recent"]["verdict"]
        or set(r["bands"]) != set(BANDS)
    ):
        raise ValueError("invalid historical scope")
    for name, b in r["bands"].items():
        plans = [
            {k: v for k, v in row.items() if k != "band"} for row in study.tables["signals"] if row["band"] == name
        ]
        check_chain(plans, b["signal_root"])
        sources = {p["signal"]: p for p in plans}
        if (
            len(sources) != len(plans)
            or len(plans) != b["sessions"]
            or (plans[0]["execution"], plans[-1]["execution"]) != BANDS[name]
        ):
            raise ValueError("misaligned account dates")
        for i, p in enumerate(plans):
            if p["signal"] >= p["execution"] or (i and p["signal"] != plans[i - 1]["execution"]):
                raise ValueError("plan used an unavailable close")
        rosters: dict[str, dict[str, Row]] = defaultdict(dict)
        for member in study.tables["rosters"]:
            if member["band"] != name:
                continue
            cohort = rosters[member["event"]]
            if member["code"] in cohort:
                raise ValueError("repeated member")
            cohort[member["code"]] = {k: v for k, v in member.items() if k != "band"}
        events = b["events"]
        if [x for row in plans for x in row["events"]] != [e["seal"] for e in events] or len(events) != len(rosters):
            raise ValueError("missing decisions")
        for e in events:
            roster = rosters[e["event"]]
            source = sources[e["signal"]]
            if (
                e["entry"] != source["execution"]
                or e["etf"] not in source["onsets"]
                or digest(dict(protocol=PROTOCOL, source=source["source"], rows=roster, picks=e["picks"])) != e["seal"]
                or rank({c: m.copy() for c, m in roster.items()}, e["etf"]) != e["picks"]
            ):
                raise ValueError("changed picks")
        accounts: dict[tuple[str, str], list[Row]] = defaultdict(list)
        for row in study.tables["daily"]:
            if row["band"] != name:
                continue
            for field in ("cash", "invested", "receivable", "available", "unsettled", "nav"):
                if not isinstance(row[field], int | float):
                    raise ValueError("non-numeric balance")
            if (
                abs(row["nav"] - row["cash"] - row["invested"] - row["receivable"]) > 0.001
                or abs(row["cash"] - row["available"] - row["unsettled"]) > 0.001
            ):
                raise ValueError("unreconciled day")
            accounts[row["case"], row["book"]].append(
                {k: v for k, v in row.items() if k not in ("case", "band", "book")}
            )
        for case in CASES:
            s = b["cases"][case]
            for book in BOOKS:
                days = accounts[case, book]
                stats = s["stats"][book]
                check_chain(days, stats["seal"])
                if (
                    [x["day"] for x in days] != [x["execution"] for x in plans]
                    or stats["nav"] != days[-1]["nav"]
                    or (case == "standard" and days != s["daily"][book])
                ):
                    raise ValueError("daily ledger mismatch")
            if round(s["stats"]["A"]["nav"] - s["stats"]["M"]["nav"], 2) != s["economics"]["spread"]:
                raise ValueError("account spread mismatch")
        if verdict(b["cases"]) != b["verdict"]:
            raise ValueError("inconsistent stop decision")


def cell(value: object) -> object:
    if isinstance(value, (tuple, list, dict)):
        return encoded(value).decode()
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def write_report(study: Study, out: Path, fixed_name: bool = False) -> str:
    verify(study)
    data = gzip.compress(encoded(study.report), compresslevel=5, mtime=0)
    name = "leaders.json.gz" if fixed_name else f"leaders-{hashlib.sha256(data).hexdigest()}.json.gz"
    out.mkdir(exist_ok=False, parents=True, mode=0o700)
    (out / name).write_bytes(data)
    for table in TABLES:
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
    parser = argparse.ArgumentParser(description=__doc__)
    for k in ("dataset", "stocks", "trading", "out"):
        parser.add_argument("--" + k, required=True, type=Path)
    for k in ("manifest-sha256", "stocks-sha256", "trading-sha256", "signal-root"):
        parser.add_argument("--" + k, required=True)
    parser.add_argument("--fixed-name", action="store_true")
    args = parser.parse_args()
    try:
        if args.out.exists() or any(
            args.out.resolve().is_relative_to(p.resolve()) for p in (args.dataset, args.stocks, args.trading)
        ):
            raise ValueError("choose a new output outside the inputs")
        stocks = Stocks.read(args.stocks, args.stocks_sha256)
        market, source = inputs(args.dataset, args.manifest_sha256, stocks)
        tape = Tape.read(args.trading, args.trading_sha256, stocks, market)
        study = build(tape, source, args.signal_root)
        filename = write_report(study, args.out, args.fixed_name)
        print(json.dumps(dict(report=filename, status=study.report["verdict"]["status"], promotion_allowed=False)))
        return 0
    except (
        FreezeError,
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
            f"Leaders replay rejected ({type(err).__name__}). Check the frozen inputs, clock and ledger.",
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main())
