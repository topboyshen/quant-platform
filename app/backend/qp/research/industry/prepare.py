"""Freeze a private, bounded stock tape from local Qlib bars and dated public records."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import struct
from pathlib import Path

from qp.research.personal.market import Date
from qp.research.personal.report import encoded

from . import PROTOCOL

FILES = ("calendar.txt", "symbols.txt", "quotes.bin", "classifications.csv", "weights.csv")
STOCK = re.compile(r"(?:00|30|60|68)[0-9]{4}")
START = "2019-06-03"
STOP = "2026-12-25"


def sha(file: Path) -> str:
    if not file.is_file() or file.is_symlink():
        raise ValueError("missing or indirect input")
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def series(raw: bytes, start: int, stop: int, count: int) -> bytes:
    """Copy original binary32 values. NaN denotes unavailable history, not a price."""
    if len(raw) < 8 or len(raw) % 4:
        raise ValueError("truncated Qlib feature")
    offset = struct.unpack_from("<f", raw)[0]
    if not math.isfinite(offset) or not offset.is_integer() or not 0 <= offset < count:
        raise ValueError("bad Qlib feature offset")
    lo = int(offset)
    hi = lo + len(raw) // 4 - 1
    if hi > count or not 0 <= start < stop <= count:
        raise ValueError("misaligned feature calendar")
    data = bytearray(struct.pack("<f", math.nan) * (stop - start))
    left, right = max(start, lo), min(stop, hi)
    if left < right:
        data[4 * (left - start) : 4 * (right - start)] = raw[4 * (1 + left - lo) : 4 * (1 + right - lo)]
    return bytes(data)


def freeze(qlib: Path, classifications: Path, weights: Path, revision: str, out: Path) -> str:
    if out.exists() or out.resolve().is_relative_to(qlib.resolve()):
        raise ValueError("choose a new private output outside Qlib")
    token = qlib / ".qlib-dolt-incremental.json"
    raw = token.read_bytes()
    meta = json.loads(raw)
    if (
        meta.get("status") != "validated"
        or not re.fullmatch("[a-z0-9]{32}", revision)
        or meta.get("sourceCommit") != revision
        or meta.get("targetDate") != STOP
    ):
        raise ValueError("unverified or mismatched Qlib revision")
    dates = (qlib / "calendars/day.txt").read_text(encoding="ascii").splitlines()
    if dates != sorted(set(dates)) or dates[-1] != STOP or any(str(Date.fromisoformat(t)) != t for t in dates):
        raise ValueError("unexpected trading calendar")
    start = dates.index(START)
    symbols = {}
    for line in (qlib / "instruments/all.txt").read_text(encoding="utf-8").splitlines():
        symbol = line.split("\t")[0]
        if not re.fullmatch("SZ(?:00|30)[0-9]{4}|SH(?:60|68)[0-9]{4}", symbol):
            continue
        if symbol[2:] in symbols:
            raise ValueError("duplicate symbol")
        symbols[symbol[2:]] = symbol.lower()
    if not symbols:
        raise ValueError("empty Qlib")
    out.mkdir(parents=True, mode=0o700)
    (out / "calendar.txt").write_bytes(("".join(d + "\n" for d in dates[start:])).encode())
    (out / "symbols.txt").write_bytes(("".join(c + "\n" for c in sorted(symbols))).encode())
    source = hashlib.sha256()
    with (out / "quotes.bin").open("xb") as dest:
        for code, folder in sorted(symbols.items()):
            for feature in ("adjclose", "amount"):
                blob = (qlib / "features" / folder / (feature + ".day.bin")).read_bytes()
                source.update(code.encode() + feature.encode() + hashlib.sha256(blob).digest())
                dest.write(series(blob, start, len(dates), len(dates)))
    if token.read_bytes() != raw:
        raise ValueError("Qlib changed while reading")
    for file, name in ((classifications, "classifications.csv"), (weights, "weights.csv")):
        (out / name).write_bytes(file.read_bytes())
    manifest = {
        "format": "qp.industry.inputs.v1",
        "protocol": PROTOCOL,
        "revision": revision,
        "qlib_receipt": hashlib.sha256(raw).hexdigest(),
        "source_features": source.hexdigest(),
        "days": len(dates) - start,
        "symbols": len(symbols),
        "files": {name: sha(out / name) for name in FILES},
    }
    (out / "manifest.json").write_bytes(encoded(manifest))
    return sha(out / "manifest.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("qlib", "classifications", "weights", "out"):
        parser.add_argument("--" + field, type=Path, required=True)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    print(freeze(args.qlib, args.classifications, args.weights, args.revision, args.out))


if __name__ == "__main__":
    os.umask(0o077)
    main()
