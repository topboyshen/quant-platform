"""Read existing observation files and write a separate, local replica report."""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import sys
from pathlib import Path

from qp.research.personal.market import CST
from qp.research.personal.report import Row, encoded
from qp.research.return_sources.forward import _read, audit
from qp.research.rotation_snapshot import require, unpack

from .replica import replay, validate_gate
from .study import PROTOCOL


def _latest(folder: Path, audit_result: Row) -> Row | None:
    # Bind the second pass to the exact bytes verified by the observer audit.
    prior = None
    latest: Row | None = None
    dates = sorted((folder / "records").glob("*.json"))
    require(len(dates) == audit_result["records"], "changed observation count")
    for file in dates:
        raw = _read(file)
        row = json.loads(raw)
        require(row["prior_record_sha256"] == prior and row["as_of"] == file.stem, "changed observation chain")
        prior = hashlib.sha256(raw).hexdigest()
        if "seal" in row:
            data = unpack(row["seal"])
            validate_gate(data["plan"])
            stamp = dt.datetime.fromisoformat(data["sealed_at"])
            source = dt.datetime.fromisoformat(row["source_time"])
            # source_time is the *start* of the read, not its completion.
            require(
                stamp.tzinfo
                and str(stamp.astimezone(CST).date()) == row["as_of"]
                and dt.datetime.fromisoformat(data["plan"]["risk"]["decided_at"]) <= source,
                "wrong observation clock",
            )
        if "study" in row:
            latest = row
    require(prior == audit_result["last_record_sha256"], "altered observation digest")
    return latest


def compile_observation(
    folder: Path,
    pin: str,
    source: Path,
    protocol: Path,
    baseline: Path,
    as_of: dt.date,
    *,
    expenses: Path | None = None,
    actions: tuple[Path, str] | None = None,
    diagnostic_actions: tuple[Path, str] | None = None,
) -> Row:
    result = audit(folder, pin, source, protocol, baseline, as_of)
    require(not result["missing_weekdays"], "missing observer receipts")
    raw = _read(folder / "registration.json")
    require(hashlib.sha256(raw).hexdigest() == pin, "changed registration")
    plan = json.loads(raw)
    source_result = _read(baseline / "result.json")
    snapshot = json.loads(_read(baseline / "inputs.json"))
    require(
        hashlib.sha256(source_result).hexdigest() == plan["baseline_result_sha256"]
        and snapshot["sha256"] == plan["baseline_input"],
        "changed diagnostic",
    )
    old = replay(snapshot, json.loads(source_result), diagnostic=True, actions=diagnostic_actions)
    latest = _latest(folder, result)
    replica = None
    if latest:
        replica = replay(latest["study"], latest["study_result"], diagnostic=False, actions=actions, expenses=expenses)
        require(replica["original_valid_periods"] == result["valid_periods"], "invalid period count")
    else:
        require(expenses is None and actions is None, "no executed sealed decision")
    return {
        "format": "qp.costs.observer.v1",
        "protocol_sha256": PROTOCOL,
        "audit": result,
        "diagnostic": old,
        "replica": replica,
        "status": "reconciliation_only" if replica else "awaiting_sealed_execution",
        "promotion_allowed": False,
        "forward_trials_added": 0,
        "actual_net": None,
    }


def _pair(value: list[str] | None) -> tuple[Path, str] | None:
    return (Path(value[0]), value[1]) if value else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("observations", "source", "protocol", "baseline", "out"):
        parser.add_argument("--" + field, type=Path, required=True)
    parser.add_argument("--as-of", type=dt.date.fromisoformat, required=True)
    parser.add_argument("--registration-sha256", required=True)
    parser.add_argument("--actions", nargs=2, metavar=("JSON", "SHA256"))
    parser.add_argument("--diagnostic-actions", nargs=2, metavar=("JSON", "SHA256"))
    parser.add_argument("--expenses", type=Path)
    args = parser.parse_args()
    try:
        for protected in (args.observations, args.source, args.baseline):
            require(not args.out.resolve().is_relative_to(protected.resolve()), "keep source directories read-only")
        result = compile_observation(
            args.observations,
            args.registration_sha256,
            args.source,
            args.protocol,
            args.baseline,
            args.as_of,
            expenses=args.expenses,
            actions=_pair(args.actions),
            diagnostic_actions=_pair(args.diagnostic_actions),
        )
        with args.out.open("xb") as f:
            f.write(encoded(result) + b"\n")
        print(
            json.dumps(
                {
                    "status": result["status"],
                    "valid_periods": result["audit"]["valid_periods"],
                    "promotion_allowed": False,
                }
            )
        )
        return 0
    except (
        OSError,
        csv.Error,
        ArithmeticError,
        ValueError,
        TypeError,
        KeyError,
        RuntimeError,
        AttributeError,
        IndexError,
    ) as exc:
        print(f"Observation rejected ({type(exc).__name__}). Verify registration, times and chain.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main())
