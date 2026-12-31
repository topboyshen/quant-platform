"""Create a checksummed historical persistence report. No trading or service connections."""

from __future__ import annotations

import os
from pathlib import Path

from qp.research.study_cli import invoke
from qp.research.study_report import export

from .study import TABLES, Study, build
from .validation import verify


def write_report(study: Study, out: Path, fixed_name: bool = False) -> str:
    verify(study)
    return export(study, out, fixed_name, "persistence", tables=TABLES)


def main() -> int:
    return invoke(__doc__, build, write_report, "Persistence", extra_pins=())


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main())
