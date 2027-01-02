"""Rebuild the private study from a pinned input directory. The published file only contains aggregates."""

import argparse
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .capture import LEVELS, coverage, giveback, opportunity_tables
from .engine import BOOKS, RULES, STRESS, check, replay
from .outcomes import changes, outcome
from .sources import check_baseline, digest, inputs


def write_csv(path, data):
    keys = list(dict.fromkeys(key for row in data for key in row))
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, keys, lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)


def archive(folder, account):
    head = f"{account.book}.{account.stress}.{account.rule}."
    for key in ("daily", "events", "legs"):
        write_csv(folder / (head + key + ".csv"), getattr(account, key))
    write_csv(
        folder / (head + "trades.csv"),
        [
            {
                "id": key,
                "asset": "stock" if p.item.stock else "etf",
                "start": p.start,
                "end": p.end,
                "cost": p.cost,
                "horizon": p.horizon,
                "trigger": p.trigger,
                "reason": p.reason,
                "blocked": p.blocked,
                "profit": p.profit,
                "accrued": p.cashflow,
                "held": p.units if p.end is None else 0,
            }
            for key, p in account.trades.items()
        ],
    )


def cases(tape, book, base, folder):
    study = {}
    for stress in STRESS:
        result = []
        reference = (
            base if stress == "standard" else replay(*tape, book, "fixed", stress)
        )
        for rule in RULES:
            account = (
                reference if rule == "fixed" else replay(*tape, book, rule, stress)
            )
            archive(folder, account)
            values, info = outcome(account)
            impact = changes(reference, account)
            result.append({"result": values, "info": info, "impact": impact})
        study[stress] = result
    return study


def build(folder, dest):
    tape, original, start, files = inputs(folder)
    rows = tape[0]
    reference = digest(files["allocation.json"].rstrip(b"\n"))
    doc = {
        "version": 1,
        "reference": reference,
        "dates": original["periods"][0]["dates"],
        "eligible": rows[start]["date"],
        "books": {},
    }
    for name in BOOKS:
        base = replay(*tape, name, "fixed")
        print(name, check_baseline(base, files, original), flush=True)
        windows, signals = opportunity_tables(rows, start, base)
        profits, paths, fades = giveback(base)
        for table, data in (
            ("windows", windows),
            ("signals", signals),
            ("peaks", paths),
            ("turns", fades),
        ):
            write_csv(dest / f"{name}.{table}.csv", data)
        waves = [coverage(windows, signals, k) for k in LEVELS]
        trials = cases(tape, name, base, dest)
        doc["books"][name] = {"waves": waves, "profits": profits, "trials": trials}
    raw = json.dumps(
        doc, allow_nan=False, ensure_ascii=False, separators=(",", ":")
    ).encode()
    (dest / "etf.json").write_bytes(raw)
    print(digest(raw), "etf.json", len(raw), "bytes")
    (dest / "SHA256SUMS").write_text(
        "".join(
            f"{digest(f.read_bytes())}  {f.name}\n" for f in sorted(dest.iterdir())
        ),
        encoding="utf-8",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    check(not args.output.exists() and not args.output.is_symlink(), "use new output")
    with TemporaryDirectory(dir=args.output.parent) as tmp:
        work = Path(tmp) / "replay"
        work.mkdir(mode=0o700)
        build(args.inputs, work)
        work.rename(args.output)


if __name__ == "__main__":
    main()
