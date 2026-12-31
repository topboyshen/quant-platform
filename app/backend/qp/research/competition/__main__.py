"""Compare sector choices and full-cost capital paths in private, offline history."""

import os
from pathlib import Path

from qp.research.precursor.study import Study
from qp.research.study_cli import invoke
from qp.research.study_report import export

from .study import build
from .validation import verify


def write_report(study: Study, out: Path, fixed_name: bool = False) -> str:
    verify(study)
    return export(study, out, fixed_name, "competition")


def main() -> int:
    return invoke(__doc__, build, write_report, "Competition")


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main())
