"""Reproduce one offline stock study and export its verified, self-contained HTML."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STAGES = [
    "leaders",
    "persistence",
    "rotation",
    "restart",
    "precursor",
    "relay",
    "horizon",
    "capture",
    "rebound",
    "patience",
    "competition",
]


def arguments(stage, env):
    if stage not in STAGES:
        raise SystemExit("Choose STAGE from " + ", ".join(STAGES))
    args = {
        "dataset": "FROZEN",
        "manifest-sha256": "PIN",
        "stocks": "STOCKS",
        "stocks-sha256": "STOCK_PIN",
        "trading": "TRADING",
        "trading-sha256": "TRADING_PIN",
        "signal-root": "INDUSTRY_ROOT",
        "out": "OUT",
    }
    if stage != "leaders":
        args.update({"parent": "PARENT", "parent-sha256": "PARENT_PIN"})
    if stage == "rotation":
        args["leaders-sha256"] = "LEADERS_PIN"
    if stage not in ("leaders", "persistence"):
        args["trades-sha256"] = "TRADES_PIN"
    missing = [name for name in (*args.values(), "HTML") if not env.get(name)]
    if missing:
        raise SystemExit("Missing study inputs: " + ", ".join(missing))
    folders = [Path(env[name]) for name in ("FROZEN", "STOCKS", "TRADING")]
    if stage != "leaders":
        folders.append(Path(env["PARENT"]).parent)
    if any(not folder.is_absolute() for folder in folders):
        raise SystemExit("Use absolute paths for study inputs.")

    out, html = Path(env["OUT"]), Path(env["HTML"])
    protected = [ROOT, *(folder.resolve() for folder in folders)]
    for target in (out, html):
        if not target.is_absolute() or target.exists() or target.is_symlink():
            raise SystemExit("Use new absolute paths for OUT and HTML.")
        if any(target.resolve().is_relative_to(folder) for folder in protected):
            raise SystemExit(
                "Store OUT and HTML outside the checkout and study inputs."
            )
    if (
        html.resolve() == out.resolve()
        or html.suffix != ".html"
        or (html.parent.resolve() != out.resolve() and not html.parent.is_dir())
    ):
        raise SystemExit("Choose an HTML file in OUT or an existing directory.")
    return [item for key, name in args.items() for item in ("--" + key, env[name])]


def main():
    os.umask(0o077)
    stage = os.environ.get("STAGE")
    flags = arguments(stage, os.environ)
    out, html = Path(os.environ["OUT"]), Path(os.environ["HTML"])
    cmd = [sys.executable, "-B", "-m", "qp.research." + stage, *flags]
    subprocess.run(cmd, cwd=ROOT / "app/backend", check=True)
    subprocess.run(
        ["sha256sum", "--check", "--quiet", "SHA256SUMS"], cwd=out, check=True
    )
    reports = list(out.glob(stage + "-*.json.gz"))
    if len(reports) != 1:
        raise SystemExit("Expected exactly one checksummed report.")
    report = reports[0]
    subprocess.run(
        ["npm", "run", "export:" + stage, "--", report, html],
        cwd=ROOT / "app/frontend",
        check=True,
    )


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)
