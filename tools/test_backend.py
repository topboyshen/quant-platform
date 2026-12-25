"""Run one local pytest suite using a private cluster that stops when pytest exits."""

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=["backend", "assets"])
    parser.add_argument(
        "tests", nargs="*", help="Optional pytest selectors relative to app/backend"
    )
    args = parser.parse_args()

    for key in list(os.environ):
        if key.startswith(("QP_", "PG", "PYTEST_")):
            del os.environ[key]

    import pgserver

    backend = Path(__file__).resolve().parents[1] / "app/backend"
    command = [sys.executable, "-m", "pytest", "-q"]
    command += (
        ["--run-assets", "-m", "assets"]
        if args.suite == "assets"
        else ["-m", "not assets"]
    )
    command.extend(args.tests)
    with tempfile.TemporaryDirectory(prefix="qp-pytest-") as tmp:
        pgdata = Path(tmp) / "pgdata"
        os.environ.update(
            QP_TEST_PGDATA=str(pgdata),
            QP_DATABASE_URL=f"postgresql+psycopg://postgres@/unused?host={pgdata}",
        )
        with pgserver.get_server(pgdata, cleanup_mode="stop"):
            return subprocess.run(command, cwd=backend, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
