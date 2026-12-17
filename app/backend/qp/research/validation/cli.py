"""Command line entry point for research validation reconciliation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .common import ValidationError, normalize_value
from .compare import write_report
from .runner import run_c3_reconciliation


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Independent DuckDB research validation")
    sub = parser.add_subparsers(dest="command", required=True)
    reconcile = sub.add_parser("reconcile", help="Run a Python-vs-DuckDB reconciliation")
    reconcile.add_argument("--case", choices=["c3", "c13", "phase4", "phase3"], required=True)
    reconcile.add_argument("--dataset", type=Path, required=True)
    reconcile.add_argument("--out", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.case == "c3":
            report = run_c3_reconciliation(args.dataset)
        elif args.case == "c13":
            from .runner_c13 import run_c13_reconciliation

            report = run_c13_reconciliation(args.dataset)
        elif args.case == "phase4":
            from .runner_phase4 import run_phase4_reconciliation

            report = run_phase4_reconciliation(args.dataset)
        else:
            from .runner_phase3 import run_phase3_reconciliation

            report = run_phase3_reconciliation(args.dataset)
        write_report(report, args.out)
    except (ValidationError, FileExistsError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    summary = normalize_value(report["summary"])
    print(json.dumps({"ok": True, "out": str(args.out), "summary": summary}, ensure_ascii=False, indent=2))
    return 0 if report["summary"]["accepted"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
