"""CLI for continuous dual-engine natural reconciliation observations."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .common import calendar_from_dataset
from .errors import DualEngineError
from .runner import run_observation
from .store import verify_observations
from .window import evaluate_window


def _emit(payload: Any) -> bool:
    try:
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
    except Exception:
        return False
    print(text)
    return True


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Continuous Python-vs-DuckDB dual-engine reconciliation")
    sub = parser.add_subparsers(dest="command", required=True)
    reconcile = sub.add_parser("reconcile", help="Run both engines on one frozen snapshot and archive it")
    reconcile.add_argument("--dataset", type=Path, required=True)
    reconcile.add_argument("--root", type=Path, required=True)
    reconcile.add_argument("--observed-on", default=None, help="must equal frozen research_window end")
    reconcile.add_argument("--trigger", choices=["natural", "manual"], default="manual")

    window = sub.add_parser("window", help="Evaluate the first 10 open sessions from start")
    window.add_argument("--root", type=Path, required=True)
    window.add_argument("--dataset", type=Path, required=True, help="frozen dataset supplying the tri-state calendar")
    window.add_argument("--start", default=None)
    window.add_argument("--as-of", default=None)

    verify = sub.add_parser("verify", help="Verify every observation snapshot and natural claim")
    verify.add_argument("--root", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "reconcile":
            if args.trigger == "natural":
                raise DualEngineError(
                    "natural observations require verified systemd timer provenance; "
                    "offline CLI reconcile supports --trigger manual only"
                )
            recorded = run_observation(
                args.dataset,
                root=args.root,
                trigger=args.trigger,
                observed_on=args.observed_on,
            )
            status = recorded.get("parameters", {}).get("status")
            payload = {
                "ok": status == "accepted",
                "status": status,
                "experiment_id": recorded.get("experiment_id"),
                "path": recorded.get("path"),
                "observed_on": recorded.get("parameters", {}).get("observed_on"),
                "trigger": recorded.get("parameters", {}).get("trigger"),
                "reports": {
                    key: {
                        "accepted": info.get("accepted"),
                        "n_unexplained": info.get("summary", {}).get("n_unexplained"),
                    }
                    if isinstance(info, dict)
                    else None
                    for key, info in (recorded.get("parameters", {}).get("reports") or {}).items()
                },
                "error": recorded.get("error"),
            }
            code = 0 if payload["ok"] else 2
        elif args.command == "window":
            calendar = calendar_from_dataset(args.dataset)
            report = evaluate_window(
                args.root,
                calendar=calendar,
                start=args.start,
                as_of=args.as_of,
            )
            payload = report
            code = 0 if report.get("complete") else 2
        elif args.command == "verify":
            report = verify_observations(args.root)
            payload = report
            code = 0 if report.get("ok") else 1
        else:
            raise DualEngineError(f"unknown command: {args.command}")
    except (DualEngineError, OSError, ValueError, TypeError, KeyError) as exc:
        _emit({"ok": False, "error": str(exc), "error_type": type(exc).__name__})
        return 1
    except Exception as exc:
        _emit({"ok": False, "error": str(exc), "error_type": type(exc).__name__})
        return 1
    if not _emit(payload):
        _emit({"ok": False, "error": "result is not strict JSON serializable", "error_type": "SerializationError"})
        return 1
    return code


if __name__ == "__main__":
    sys.exit(main())
