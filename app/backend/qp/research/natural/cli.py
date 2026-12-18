"""Command line entry point for the natural daily freeze pipeline."""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path

from sqlalchemy.orm import Session

from .builder import DEFAULT_CALENDAR_START, DEFAULT_WINDOW_START
from .errors import NaturalFreezeError
from .service import build_daily_natural_dataset


def _date(text: str) -> dt.date:
    return dt.date.fromisoformat(text)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Natural daily research freeze pipeline")
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build", help="Build today's verified natural frozen snapshot")
    build.add_argument("--as-of", type=_date, required=True)
    build.add_argument("--root", type=Path, required=True)
    build.add_argument("--window-start", type=_date, default=DEFAULT_WINDOW_START)
    build.add_argument("--calendar-start", type=_date, default=DEFAULT_CALENDAR_START)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "build":
        try:
            from qp.db import get_engine

            with Session(get_engine()) as session:
                result = build_daily_natural_dataset(
                    session=session,
                    as_of=args.as_of,
                    root=args.root,
                    window_start=args.window_start,
                    calendar_start=args.calendar_start,
                )
        except (NaturalFreezeError, ValueError) as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            return 1
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
