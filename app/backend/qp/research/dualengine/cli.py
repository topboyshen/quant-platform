"""On-demand reconciliation and read-only archive verification."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .errors import DualEngineError
from .runner import run_observation
from .store import verify_observations


def _emit(payload: Any) -> bool:
    try:
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
    except Exception:
        return False
    print(text)
    return True


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="On-demand Python-vs-DuckDB reconciliation")
    sub = parser.add_subparsers(dest="command", required=True)
    reconcile = sub.add_parser("reconcile", help="Run both engines on one frozen snapshot and archive it")
    reconcile.add_argument("--dataset", type=Path, required=True)
    reconcile.add_argument("--root", type=Path, required=True)
    reconcile.add_argument("--observed-on", default=None, help="must equal frozen research_window end")
    # Old callers may pass --trigger manual. Reject other modes at the
    # runner boundary, including stale invocations from retired timers.
    reconcile.add_argument("--trigger", default="manual", help=argparse.SUPPRESS)

    verify = sub.add_parser("verify", help="Verify archived reports and historical claims without writing")
    verify.add_argument("--root", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "reconcile":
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
