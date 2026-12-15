"""Command line entry points for the research freeze layer."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from .builder import build_frozen_dataset
from .errors import FreezeError
from .reader import verify_frozen_dataset


def _date(text: str) -> dt.date:
    return dt.date.fromisoformat(text)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Frozen research data layer")
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build", help="Build an immutable frozen dataset from approved sources")
    build.add_argument("--snapshot", type=Path, required=True)
    build.add_argument("--weekly-events", type=Path)
    build.add_argument("--daily-events", type=Path)
    build.add_argument("--calendar-file", type=Path)
    build.add_argument("--out", type=Path, required=True)
    build.add_argument("--start", type=_date, default=dt.date(2020, 1, 2))
    build.add_argument("--end", type=_date, default=dt.date(2026, 11, 13))
    build.add_argument("--name", default="research")
    build.add_argument("--git-commit")
    verify = sub.add_parser("verify", help="Verify a frozen dataset manifest and table hashes")
    verify.add_argument("--dataset", type=Path, required=True)
    verify.add_argument("--json", action="store_true", dest="as_json")
    show = sub.add_parser("show", help="Print a frozen dataset manifest")
    show.add_argument("--dataset", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "build":
        try:
            dataset = build_frozen_dataset(
                snapshot=args.snapshot,
                weekly_events=args.weekly_events,
                daily_events=args.daily_events,
                calendar_file=args.calendar_file,
                out_dir=args.out,
                research_start=args.start,
                research_end=args.end,
                dataset_name=args.name,
                code_version={"git_commit": args.git_commit} if args.git_commit else None,
            )
        except FreezeError as exc:
            print(json.dumps({"ok": False, "error": str(exc), "codes": list(exc.codes)}, ensure_ascii=False))
            return 1
        summary = {
            "ok": True,
            "dataset_id": dataset.manifest["dataset_id"],
            "content_sha256": dataset.manifest["content_sha256"],
            "manifest_sha256": dataset.manifest_sha256,
            "path": str(dataset.path),
            "tables": {name: info.rows for name, info in dataset.tables.items()},
            "warnings": [item["code"] for item in dataset.manifest["checks"]["warnings"]],
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    if args.command == "verify":
        report = verify_frozen_dataset(args.dataset)
        if args.as_json:
            print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
        else:
            print(f"ok: {report['ok']}")
            print(f"dataset: {args.dataset}")
            print(f"manifest_sha256: {report['manifest_sha256']}")
            for error in report["errors"]:
                print(f"ERROR {error['code']}: {error['message']}", file=sys.stderr)
        return 0 if report["ok"] else 1
    if args.command == "show":
        manifest = json.loads((args.dataset / "manifest.json").read_text(encoding="utf-8"))
        print(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
