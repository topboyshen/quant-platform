"""Deterministic stock study archives and their shared ledger encoding."""

from __future__ import annotations

import csv
import gzip
import hashlib
from collections import defaultdict
from pathlib import Path
from typing import Protocol

from qp.research.industry import BANDS
from qp.research.industry.prepare import sha
from qp.research.personal.report import Row, encoded
from qp.research.trend.signals import digest


class StudyData(Protocol):
    report: Row
    tables: dict[str, list[Row]]


def matches_header(study: StudyData, tables: tuple[str, ...], protocol: str, fmt: str, books: tuple[str, ...]) -> bool:
    report = study.report
    return (
        set(study.tables) == set(tables)
        and all(row["band"] in BANDS for rows in study.tables.values() for row in rows)
        and report["protocol"] == protocol
        and report["format"] == fmt
        and tuple(report["books"]) == books
        and report["historical"] is True
        and report["actual_expenses"] is False
        and report["forward_samples"] == 0
        and report["promotion_allowed"] is False
        and set(report["bands"]) == set(BANDS)
    )


def group_rows(tables: dict[str, list[Row]], *, split_positions: bool) -> dict[tuple[str, str, str, str], list[Row]]:
    """Index rows by table, period, case and book, keeping the original row order."""
    book_tables: tuple[str, ...] = ("daily", "legs", "trades", "matched")
    if split_positions:  # From the relay study on, issues and holdings are reconciled per book.
        book_tables += ("issues", "holdings")
    batches: dict[tuple[str, str, str, str], list[Row]] = defaultdict(list)
    for table, records in tables.items():
        for row in records:
            case = row.get("case", "")
            book = row["book"] if table in book_tables else ""
            omit = {"band"}
            if case:
                omit.add("case")
            if book:
                omit.add("book")
            batches[table, row["band"], case, book].append({k: v for k, v in row.items() if k not in omit})
    return batches


def check_chain(rows: list[Row], root: str) -> None:
    previous = None
    for r in rows:
        if r["previous"] != previous or digest({k: v for k, v in r.items() if k != "seal"}) != r["seal"]:
            raise ValueError("broken ledger or plan chain")
        previous = r["seal"]
    if not previous or previous != root:
        raise ValueError("incorrect final seal")


def cell(value: object) -> object:
    if isinstance(value, (tuple, list, dict)):
        return encoded(value).decode()
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def export(study: StudyData, out: Path, fixed_name: bool, prefix: str, *, tables: tuple[str, ...] | None = None) -> str:
    """Write a verified study, respecting fixed table lists for the earlier protocols."""
    data = gzip.compress(encoded(study.report), compresslevel=5, mtime=0)
    name = f"{prefix}.json.gz" if fixed_name else f"{prefix}-{hashlib.sha256(data).hexdigest()}.json.gz"
    out.mkdir(exist_ok=False, parents=True, mode=0o700)
    (out / name).write_bytes(data)
    for table in study.tables if tables is None else tables:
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
