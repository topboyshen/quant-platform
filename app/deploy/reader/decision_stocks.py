"""Publish dated, descriptive sector breadth and relative strength, never orders."""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
from array import array
from pathlib import Path

from qp.collect import qlib_incremental
from qp.research.industry import GROUPS
from qp.research.industry.members import Series, Stocks, classes, dated, weights
from qp.research.industry.panel import combined, coverage, profile, summarize
from qp.research.industry.prepare import series, sha
from qp.research.leaders.prepare import FEATURES
from qp.research.leaders.signals import eligibility, rank
from qp.research.leaders.tape import Prices, company_names

FILES = ("classifications.csv", "weights.csv", "names.csv")
WINDOW = 80


def fingerprints(root: Path) -> tuple[str, ...]:
    expected = tuple(f"{sha(root / f)}  {f}" for f in FILES)
    receipt = root / "SHA256SUMS"
    if receipt.is_symlink() or sorted(
        receipt.read_text("ascii").splitlines()
    ) != sorted(expected):
        raise ValueError("classification, weight or company name receipt mismatch")
    return expected


def generation(root: Path) -> tuple[bytes, str, list[str]]:
    return (
        (root / ".qlib-dolt-incremental.json").read_bytes(),
        (root / ".qlib-release").read_text("ascii").strip(),
        (root / "calendars/day.txt").read_text("ascii").splitlines(),
    )


def values(root: Path, code: str, field: str, count: int, length: int) -> array[float]:
    symbol = ("sh" if code.startswith("6") else "sz") + code
    raw = (root / "features" / symbol / f"{field}.day.bin").read_bytes()
    data = array("f", series(raw, count - length, count, count))
    if sys.byteorder != "little":
        data.byteswap()
    return data


def strength(root, count, etf, names, published, valid):
    """Apply stage 3 filters and the A ranking, independent of ETF entry timing."""
    pool = {}
    for member in valid:
        code, tape = member.code, member.series
        name, conflict = names[published, code]
        raw = Prices(*(values(root, code, field, count, 1) for field in FEATURES))
        quote = raw.quote(0, tape.price[-1])
        # Qlib amounts are thousands of yuan. Average over the last 20 sessions.
        amount = (tape.traded[-1] - tape.traded[-21]) * 50
        if not quote or eligibility(
            code, name, conflict, True, member.weight, amount, quote.close
        ):
            continue
        pool[code] = {
            "name": name,
            "reason": "",
            "weight": member.weight,
            "amount": amount,
            "early": tape.price[-6] / tape.price[-21] - 1,
            "late": tape.price[-1] / tape.price[-6] - 1,
            "whole": tape.price[-1] / tape.price[-21] - 1,
        }
    picks = rank(pool, etf).get("A", ())
    return len(pool), [
        dict(code=c, **{k: pool[c][k] for k in ("name", "early", "late")})
        for c in picks
    ]


def build(qlib: Path, inputs: Path) -> dict:
    before = generation(qlib)
    raw, tag, calendar = before
    doc = qlib_incremental.parse_manifest(raw)
    dates = [dated(day) for day in calendar]
    if (
        len(dates) < WINDOW
        or dates != sorted(set(dates))
        or not qlib_incremental.valid_generation(
            doc, tag, calendar, qlib_incremental.checksum(doc)
        )
    ):
        raise ValueError("Qlib generation or target date not verified")
    pins = fingerprints(inputs)
    stocks = Stocks(
        dates[-WINDOW:],
        {},
        classes(inputs / FILES[0], dates[-1]),
        weights(inputs / FILES[1], set(dates)),
        {},
        "",
    )
    i = WINDOW - 1
    cov, _ = coverage(stocks, i, sorted(stocks.labels), sorted(stocks.index), {})
    if cov["reason"]:
        raise ValueError(cov["reason"])
    published, snapshot = dated(cov["published"]), dated(cov["snapshot"])
    stocks.index = {snapshot: stocks.index[snapshot]}
    names = company_names(inputs, stocks)
    stocks.labels = {published: stocks.labels[published]}
    count = len(dates)
    for code in stocks.index[snapshot].keys() & stocks.labels[published].keys():
        stocks.prices[code] = Series(
            values(qlib, code, "adjclose", count, WINDOW),
            values(qlib, code, "amount", count, WINDOW),
        )
    _, groups = coverage(stocks, i, [published], [snapshot], {})
    profiles = {g: profile(bucket, i) for g, bucket in groups.items()}
    now = math.fsum(p.latest for p in profiles.values())
    prior = math.fsum(p.earlier for p in profiles.values())
    result = []
    for group, (etf, _) in GROUPS.items():
        roster = combined(group, groups)
        p = profiles.get(group) or profile(roster, i)
        summary = summarize(group, roster, p, now, prior, None)
        eligible, picks = 0, []
        if not summary["reason"]:
            eligible, picks = strength(qlib, count, etf, names, published, p.valid)
        result.append(
            {
                "code": etf,
                "members": len(roster),
                "n": summary["n"],
                "above": p.above,
                "breadth": summary["breadth"],
                "eligible": eligible,
                "picks": picks,
            }
        )
    if fingerprints(inputs) != pins or generation(qlib) != before:
        raise ValueError("inputs changed while reading")
    return {
        "version": 1,
        "day": cov["day"],
        "published": cov["published"],
        "snapshot": cov["snapshot"],
        "revision": doc["sourceCommit"],
        "groups": result,
    }


def publish(qlib: Path, inputs: Path, out: Path) -> None:
    if out.resolve().is_relative_to(qlib.resolve()) or out.resolve() in {
        (inputs / f).resolve() for f in (*FILES, "SHA256SUMS")
    }:
        raise ValueError("refusing to overwrite inputs")
    body = json.dumps(
        build(qlib, inputs), ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    with tempfile.NamedTemporaryFile(
        dir=out.parent, mode="w", encoding="utf-8", delete_on_close=False
    ) as tmp:
        tmp.write(body + "\n")
        tmp.flush()
        os.fchmod(tmp.fileno(), 0o640)
        os.fsync(tmp.fileno())
        tmp.close()
        os.replace(tmp.name, out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("qlib", "inputs", "out"):
        parser.add_argument("--" + flag, type=Path, required=True)
    publish(**vars(parser.parse_args()))
