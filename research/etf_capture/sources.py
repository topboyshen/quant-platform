"""The previous study is an immutable input, including the unsuccessful orders."""

import csv
import gzip
import hashlib
import json
from datetime import date
from decimal import Decimal as D

from .engine import BOOKS, check, schedule

PIN = "45bb608e5e10fede3dc460333b238a22e9da33badb89ecf35bbb8fba4dea1ad6"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def inputs(folder):
    manifest = (folder / "SHA256SUMS").read_bytes()
    check(digest(manifest) == PIN, "unexpected frozen input list")
    files = {}
    for line in manifest.decode().splitlines():
        sha, name = line.split("  ")
        path = folder / name
        check(not path.is_symlink() and path.is_file(), "irregular input")
        files[name] = path.read_bytes()
        check(digest(files[name]) == sha, name)
    tape = json.loads(gzip.decompress(files["book_inputs.json.gz"]), parse_float=D)
    published = json.loads(files["allocation.json"], parse_float=D)
    rows = tape["bands"]["recent"]
    early = tape["bands"]["early"]
    for part, period in zip((rows, early), published["periods"], strict=True):
        days = [date.fromisoformat(r["date"]).isoformat() for r in part]
        check(days == sorted(set(days)) and days[1:] == period["dates"], "calendar")
    check(len(early) == 685 and all(r["ready"] < 40 for r in early[:-1]), "early pool")
    first = next(i + 1 for i, r in enumerate(rows[:-1]) if r["ready"] == 40)
    check(
        rows[first - 1]["date"] == "2025-02-24" and len(rows) - first == 419, "cutoff"
    )
    universe = sorted(rows[first - 1]["etfs"])
    check(len(universe) == 40, "fund count")
    above = [{} for _ in rows]
    for t in range(first - 1, len(rows)):
        row = rows[t]
        check(row["ready"] == 40 and sorted(row["etfs"]) == universe, "incomplete pool")
        for code, bar in row["etfs"].items():
            op, hi, lo, cl, prior, adj = bar
            check(
                hi >= max(op, cl) >= min(op, cl) >= lo > 0 and prior > 0 and adj > 0,
                "bad fund quote",
            )
            prev = rows[t - 1]["etfs"][code]
            check(prev[3] == prior, "broken close link")
            cash, bonus, units = map(D, row["actions"].get(code, [0, 0, 0])[:3])
            link = (cl * (1 + bonus + units) + cash) / prior
            check(abs(adj / prev[5] - link) < D("0.0000001"), "unreconciled adjustment")
            above[t][code] = adj * 10 >= sum(
                day["etfs"][code][5] for day in rows[t - 9 : t + 1]
            )
    ends = set(
        {
            r["date"][:7]: r["date"]
            for r in rows[1:]
            if r["date"][:7] in tape["months"]
        }.values()
    )
    check(len(ends) == 32, "personal costs")
    return (rows, schedule(rows), above, ends), published, first, files


def check_baseline(account, files, published):
    book = account.book
    check(
        book in BOOKS and account.rule == "fixed" and account.stress == "standard",
        "wrong baseline",
    )
    recent = published["periods"][0]
    ref = recent["scenarios"][0] if book == "base" else recent["comparison"][book][0]
    check([r["curve"] for r in account.daily] == ref["curve"], "baseline daily curve")
    tests = {}
    for group, rows in (
        ("events", account.events),
        ("ledger", account.legs),
        ("daily", account.daily),
    ):
        original = files[f"recent.{book}.{group}.csv"].decode("utf-8-sig").splitlines()
        for new, old in zip(rows, csv.DictReader(original), strict=True):
            for key, value in new.items():
                if key in ("exit", "curve"):
                    continue
                actual = old[key] if isinstance(value, str) else D(old[key])
                check(
                    actual == value,
                    f"{book} {group} {new['day']} {key} {actual} != {value}",
                )
        tests[group] = len(rows)
    return tests
