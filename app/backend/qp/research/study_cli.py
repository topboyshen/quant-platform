"""Run an offline stock study against pinned upstream files."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections.abc import Callable
from decimal import InvalidOperation
from pathlib import Path

from qp.research.freeze import FreezeError
from qp.research.industry.members import Stocks
from qp.research.industry.signals import inputs
from qp.research.leaders.tape import Tape
from qp.research.study_report import StudyData


def invoke[S: StudyData](
    description: str | None,
    build_study: Callable[..., S],
    writer: Callable[[S, Path, bool], str],
    label: str,
    *,
    extra_pins: tuple[str, ...] = ("trades",),
) -> int:
    parser = argparse.ArgumentParser(description=description)
    for k in ("dataset", "stocks", "trading", "parent", "out"):
        parser.add_argument("--" + k, required=True, type=Path)
    for k in ("manifest-sha256", "stocks-sha256", "trading-sha256", "signal-root", "parent-sha256"):
        parser.add_argument("--" + k, required=True)
    for name in extra_pins:
        parser.add_argument(f"--{name}-sha256", required=True)
    parser.add_argument("--fixed-name", action="store_true")
    args = parser.parse_args()
    try:
        # Protect adjacent CSVs when the study also consumes its parent's trades.
        upstream = args.parent.parent if "trades" in extra_pins else args.parent
        if (
            args.out.exists()
            or args.out.is_symlink()
            or any(
                args.out.resolve().is_relative_to(p.resolve())
                for p in (args.dataset, args.stocks, args.trading, upstream)
            )
        ):
            raise ValueError("choose a new output outside the inputs")
        stocks = Stocks.read(args.stocks, args.stocks_sha256)
        market, source = inputs(args.dataset, args.manifest_sha256, stocks)
        tape = Tape.read(args.trading, args.trading_sha256, stocks, market)
        pins = [getattr(args, f"{name}_sha256") for name in extra_pins]
        study = build_study(tape, source, args.signal_root, args.parent, args.parent_sha256, *pins)
        filename = writer(study, args.out, args.fixed_name)
        print(json.dumps(dict(report=filename, status=study.report["verdict"]["status"], promotion_allowed=False)))
        return 0
    except (
        FreezeError,
        EOFError,
        AttributeError,
        OSError,
        csv.Error,
        InvalidOperation,
        ArithmeticError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
    ) as err:
        print(
            f"{label} replay rejected ({type(err).__name__}). Check the frozen inputs, clock and ledger.",
            file=sys.stderr,
        )
        return 2
