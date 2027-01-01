"""Publish dated, descriptive sector breadth and relative strength, never orders."""

from __future__ import annotations

import argparse
import csv
import datetime as dt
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
from qp.signals import stock_journal as tape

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


def generation(root: Path) -> tuple[bytes | None, str, list[str]]:
    manifest = root / ".qlib-dolt-incremental.json"
    return (
        manifest.read_bytes() if manifest.exists() or manifest.is_symlink() else None,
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


def verified(before, root: Path) -> tuple[str, list[dt.date]]:
    raw, tag, calendar = before
    dates = [dated(day) for day in calendar]
    if (
        len(dates) < WINDOW
        or dates != sorted(set(dates))
        or (root.parent / ".tag").read_text("ascii").strip() != tag
    ):
        raise ValueError("Qlib generation or target date not verified")
    if raw is not None:
        doc = qlib_incremental.parse_manifest(raw)
        if not qlib_incremental.valid_generation(
            doc, tag, calendar, qlib_incremental.checksum(doc)
        ):
            raise ValueError("Qlib generation or target date not verified")
        return doc["sourceCommit"], dates
    # A complete release tree has no incremental manifest. Its real release
    # tag is the generation identity and is published on or after the data
    # day, including weekend or holiday releases for the prior trade date.
    if dates[-1] > dated(tag):
        raise ValueError("Qlib generation or target date not verified")
    return tag, dates


def build(qlib: Path, inputs: Path) -> dict:
    before = generation(qlib)
    revision, dates = verified(before, qlib)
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
        "revision": revision,
        "groups": result,
    }


def stock_bar(qlib: Path, code: str, count: int, prior: dict | None = None) -> dict:
    """Keep the original raw ticks in mills, never substitute an adjusted quote."""
    empty = {
        "open": None,
        "close": None,
        "previous": None,
        "factor": None,
        "previous_factor": None,
        "adjusted": None,
        "previous_adjusted": None,
    }
    try:
        raw = Prices(*(values(qlib, code, field, count, 2) for field in FEATURES))
        adjusted = values(qlib, code, "adjclose", count, 2)
        amount = values(qlib, code, "amount", count, 2)
        previous, current = (raw.quote(i, adjusted[i]) for i in (0, 1))
        if (
            not previous
            or not current
            or not all(math.isfinite(v) and v > 0 for v in amount)
        ):
            return dict(empty, status="missing")
        bar = {
            "open": current.opening,
            "close": current.close,
            "previous": previous.close,
            "factor": raw.factor[1],
            "previous_factor": raw.factor[0],
            "adjusted": adjusted[1],
            "previous_adjusted": adjusted[0],
        }
        bar["status"] = "action" if tape.action(bar) else "ok"
        return bar if tape.valid_bar(bar, prior) else dict(empty, status="invalid")
    except (ValueError, OSError, OverflowError):
        return dict(empty, status="invalid")


def store(out: Path, body: str, *, append: bool = False) -> None:
    with tempfile.NamedTemporaryFile(
        dir=out.parent, mode="w", encoding="utf-8", delete_on_close=False
    ) as tmp:
        tmp.write(body)
        tmp.flush()
        os.fchmod(tmp.fileno(), 0o640)
        os.fsync(tmp.fileno())
        tmp.close()
        if append:
            os.link(tmp.name, out)
        else:
            os.replace(tmp.name, out)


def encoded(value: dict) -> str:
    return (
        json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        + "\n"
    )


def clock() -> dt.datetime:
    return dt.datetime.now(tape.CST)


def delayed_display(
    qlib: Path, inputs: Path, day: dt.date, revision: str, dates: list[dt.date]
) -> dict | None:
    """Refresh the visible ranking from a late generation without journal evidence."""
    try:
        panel = build(qlib, inputs)
        tape.checked_panel(panel, day, dates[-6])
    except (OSError, ValueError, KeyError, csv.Error) as exc:
        print("Stock rankings unavailable:", type(exc).__name__, file=sys.stderr)
        return None
    if panel["day"] != str(day) or panel["revision"] != revision:
        raise ValueError("stock inputs changed while reading")
    return panel


def freeze(qlib: Path, inputs: Path, root: Path) -> dict | None:
    """Record today's first available post-close generation, or reuse the frozen ranks."""
    before = generation(qlib)
    revision, dates = verified(before, qlib)
    with tape.journal_lock(root) as fd:
        now = clock()
        history = tape.read_locked(fd, now)
        last = history[-1] if history else None
        del history
    day = dates[-1]
    if last and last["day"] == str(day):
        return last["panel"]
    if last and last["day"] > str(day):
        raise ValueError("Qlib calendar moved backwards")
    if day > now.date():
        return None
    if day < now.date():
        # A later natural read may refresh the visible ranking, but only the
        # first same-day post-close generation can become journal evidence.
        return delayed_display(qlib, inputs, day, revision, dates)
    if now.time() < dt.time(15):
        return None
    try:
        panel = build(qlib, inputs)
        tape.checked_panel(panel, day, dates[-6])
    except (OSError, ValueError, KeyError, csv.Error) as exc:
        # Expired membership or a failed rank check must not stop marking prior holdings.
        print("Stock rankings unavailable:", type(exc).__name__, file=sys.stderr)
        panel = None
    codes = tape.leaders(panel).union(last["bars"] if last else ())
    prior = last["bars"] if last and last["day"] == str(dates[-2]) else {}
    bars = {
        code: stock_bar(qlib, code, len(dates), prior.get(code))
        for code in sorted(codes)
    }
    with tape.journal_lock(root, exclusive=True) as fd:
        at = clock()
        latest = tape.read_locked(fd, at)
        if latest and latest[-1]["day"] == str(day):
            return latest[-1]["panel"]
        if (latest[-1] if latest else None) != last or generation(qlib) != before:
            raise ValueError("stock inputs changed while reading")
        record = {
            "version": 1,
            "day": str(day),
            "at": at.isoformat(),
            "previous_day": str(dates[-2]),
            "weight_ceiling": str(dates[-6]),
            "revision": revision,
            "panel": panel,
            "bars": bars,
            "prior": qlib_incremental.checksum(last) if last else None,
        }
        tape.check_record(record, at, last)
        store(root / f"stock-{day}.json", encoded(record), append=True)
        os.fsync(fd)
        store(root / tape.HEAD, qlib_incremental.checksum(record))
        os.fsync(fd)
        return panel


def publish(qlib: Path, inputs: Path, out: Path, *, journal: bool = False) -> None:
    if (
        out.resolve().is_relative_to(qlib.resolve())
        or out.resolve() in {(inputs / f).resolve() for f in (*FILES, "SHA256SUMS")}
        or out.name == tape.HEAD
        or out.name.startswith("stock-")
    ):
        raise ValueError("refusing to overwrite inputs")
    panel = freeze(qlib, inputs, out.parent) if journal else build(qlib, inputs)
    if panel is not None:
        store(out, encoded(panel))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("qlib", "inputs", "out"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument(
        "--journal", action="store_true", help="Freeze same-day private account inputs"
    )
    publish(**vars(parser.parse_args()))
