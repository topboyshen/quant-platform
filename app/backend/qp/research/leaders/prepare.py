"""Freeze executable raw price inputs independently of all post-signal returns."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from pathlib import Path

from qp.research.industry.prepare import FILES as STOCK_FILES
from qp.research.industry.prepare import START, STOCK, STOP, series, sha
from qp.research.personal.report import encoded

from . import PROTOCOL

FEATURES = ("open", "close", "factor", "volume")
FILES = ("market.bin", "names.csv", "actions.csv")


def freeze(qlib: Path, stocks: Path, pin: str, names: Path, actions: Path, out: Path) -> str:
    if out.exists() or any(out.resolve().is_relative_to(p.resolve()) for p in (qlib, stocks)):
        raise ValueError("choose a new private directory outside the sources")
    if sha(stocks / "manifest.json") != pin:
        raise ValueError("unverified parent tape")
    meta = json.loads((stocks / "manifest.json").read_bytes())
    if meta["files"] != {f: sha(stocks / f) for f in STOCK_FILES}:
        raise ValueError("parent inputs changed")
    receipt = qlib / ".qlib-dolt-incremental.json"
    identity = sha(receipt)
    token = json.loads(receipt.read_bytes())
    days = (qlib / "calendars/day.txt").read_text(encoding="ascii").splitlines()
    dates = (stocks / "calendar.txt").read_text(encoding="ascii").splitlines()
    codes = (stocks / "symbols.txt").read_text(encoding="ascii").splitlines()
    if (
        identity != meta["qlib_receipt"]
        or token["sourceCommit"] != meta["revision"]
        or token["status"] != "validated"
        or token["targetDate"] != STOP
        or not re.fullmatch("[a-z0-9]{32}", token["sourceCommit"])
        or not dates
        or not codes
        or dates != sorted(set(dates))
        or days != sorted(set(days))
        or codes != sorted(set(codes))
        or any(not STOCK.fullmatch(c) for c in codes)
        or (dates[0], dates[-1]) != (START, STOP)
        or days[-len(dates) :] != dates
        or (len(dates), len(codes)) != (meta["days"], meta["symbols"])
    ):
        raise ValueError("execution tape must match the stock tape")
    sources = {"names.csv": names, "actions.csv": actions}
    expected = {key: sha(p) for key, p in sources.items()}
    out.mkdir(mode=0o700, parents=True)
    for name, p in sources.items():
        (out / name).write_bytes(p.read_bytes())
    digest = hashlib.sha256()
    with (out / "market.bin").open("xb") as f:
        for code in codes:
            prefix = "sh" if code.startswith("6") else "sz"
            for field in FEATURES:
                source = qlib / "features" / (prefix + code) / (field + ".day.bin")
                if source.is_symlink() or source.parent.is_symlink():
                    raise ValueError("indirect Qlib feature")
                raw = source.read_bytes()
                digest.update(code.encode() + field.encode() + hashlib.sha256(raw).digest())
                f.write(series(raw, len(days) - len(dates), len(days), len(days)))
    if (
        sha(receipt) != identity
        or sha(stocks / "manifest.json") != pin
        or any(sha(out / n) != s or sha(sources[n]) != s for n, s in expected.items())
    ):
        raise ValueError("source changed during extraction")
    manifest = dict(
        format="qp.leaders.inputs.v1",
        protocol=PROTOCOL,
        stocks=pin,
        revision=token["sourceCommit"],
        features=FEATURES,
        days=len(dates),
        symbols=len(codes),
        source_features=digest.hexdigest(),
        files={key: sha(out / key) for key in FILES},
    )
    (out / "manifest.json").write_bytes(encoded(manifest))
    return sha(out / "manifest.json")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("qlib", "stocks", "names", "actions", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--stocks-sha256", required=True)
    a = parser.parse_args()
    print(freeze(a.qlib, a.stocks, a.stocks_sha256, a.names, a.actions, a.out))
