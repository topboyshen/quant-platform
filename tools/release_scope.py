"""Report Git, rebuilt web assets, installed Python and host units against a qp release."""

import argparse
import hashlib
import io
import json
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERIFIER = ROOT / "app/deploy/bin/qp-verify-release"
RESEARCH_ROOTS = {
    "phase2-longhistory-20261209",
    "phase3-quality-20261210",
    "phase4-profit-candidates-20261210",
    "phase5-rotation-20261210",
}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=ROOT)


def checkout_files(tree: str, manifest: dict[str, str]) -> dict[str, str]:
    # Read the selected tree, never the caller's working files or ignored private inputs.
    research = sorted(
        {"/".join(k.split("/")[:2]) for k in manifest if k.startswith("research/")}
    )
    raw = git("archive", tree, "--", "app/backend", "app/deploy", *research)
    sources = {}
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        for item in archive:
            if item.isfile():
                sources[item.name.removeprefix("app/")] = digest(
                    archive.extractfile(item).read()
                )
    return sources


def files(directory: Path, pattern: str) -> dict[str, str]:
    if not directory.is_dir():
        raise ValueError(f"missing directory {directory}")
    return {
        p.relative_to(directory).as_posix(): digest(p.read_bytes())
        for p in sorted(directory.glob(pattern))
        if p.is_file()
    }


def differences(left: dict, right: dict) -> dict:
    return {
        name: [left.get(name), right.get(name)]
        for name in sorted(left.keys() | right.keys())
        if left.get(name) != right.get(name)
    }


def host_units(directory: Path, manifest: dict) -> dict:
    # The market-read drop-in has a different installation path.
    packaged = {
        k.removeprefix("deploy/systemd/"): value
        for k, value in manifest.items()
        if k.startswith("deploy/systemd/")
    }
    if "qp-market-read-decision.conf" in packaged:
        packaged["qp-market-read.service.d/decision.conf"] = packaged.pop(
            "qp-market-read-decision.conf"
        )
    host = {
        k: v
        for k, v in files(directory, "qp-*.*").items()
        if k.endswith((".service", ".timer", ".path"))
    }
    host.update(files(directory, "qp-*.d/*.conf"))
    return {"installed": host, "release_to_host": differences(packaged, host)}


def check_changes(current: dict, baseline: dict) -> None:
    # Each pre-existing exception pins BOTH sides. Updating either side of an
    # inherited difference needs review, even if the path itself was known.
    changed = [
        k
        for k, pair in current.items()
        if baseline.get(k) != pair or k.startswith("frontend/")
    ]
    if changed:
        raise ValueError(f"unexplained source/release differences: {changed[:8]}")
    resolved = sorted(
        k for k in baseline.keys() - current.keys() if k.startswith("backend/qp/")
    )
    if resolved:
        raise ValueError(
            f"review changes to pinned Python files before updating the baseline: {resolved[:8]}"
        )


def compare(args) -> dict:
    release = args.release.resolve(strict=True)
    command = [sys.executable, "-IB", str(VERIFIER), str(release)]
    if args.baseline or args.exact:
        command.append("--candidate")
    subprocess.run(command, check=True, stdout=sys.stderr)
    manifest = json.loads((release / "CONTENT.sha256.json").read_bytes())
    revision = (
        git("rev-parse", "--verify", "--end-of-options", args.revision + "^{commit}")
        .decode()
        .strip()
    )
    tree = git("rev-parse", revision + "^{tree}").decode().strip()
    source = checkout_files(tree, manifest)
    source.update({"frontend/" + k: v for k, v in files(args.dist, "**/*").items()})
    diff = differences(source, manifest)
    units = host_units(args.units, manifest) if args.units else None
    if args.exact:
        if diff:
            raise ValueError(f"source/release differences: {list(diff)[:8]}")
        folders = {p.split("/")[1] for p in manifest if p.startswith("research/")}
        if folders != RESEARCH_ROOTS:
            raise ValueError(f"unexpected research scope: {sorted(folders)}")
        if (release / "requirements.lock").read_bytes() != (
            release / "backend/requirements-runtime.lock"
        ).read_bytes():
            raise ValueError("installed lock differs from release")
    if args.baseline:
        prior = json.loads(args.baseline.read_bytes())
        check_changes(diff, prior["source_to_release"])
        if prior["host_units"] and (
            not units or prior["host_units"]["installed"] != units["installed"]
        ):
            raise ValueError("host units changed or missing since baseline")
    packaged = {
        k[8:]: v
        for k, v in manifest.items()
        if k.startswith("backend/qp/") and k.endswith(".py")
    }
    python = args.site_packages or release / "venv/lib/python3.12/site-packages"
    installed = {"qp/" + k: v for k, v in files(python / "qp", "**/*.py").items()}
    mismatch = differences(packaged, installed)
    if not installed or mismatch:
        raise ValueError(f"installed Python differs from release: {list(mismatch)[:8]}")
    return {
        "revision": revision,
        "tree": tree,
        "release": (release / "RELEASE_NAME").read_text().strip(),
        "release_sha256": (release / "RELEASE_SHA").read_text().strip(),
        "manifest_count": len(manifest),
        "installed_python_count": len(installed),
        "frontend_count": sum(k.startswith("frontend/") for k in manifest),
        "source_to_release": diff,
        "host_units": units,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "release", type=Path, help="installed release or staging directory"
    )
    parser.add_argument("--revision", default="HEAD", help="Git revision to compare")
    parser.add_argument(
        "--exact",
        action="store_true",
        help="Require all Git sources, rebuilt frontend, research directories and runtime lock to match",
    )
    parser.add_argument("--dist", type=Path, default=ROOT / "app/frontend/dist")
    parser.add_argument(
        "--site-packages", type=Path, help="Python installation to check"
    )
    parser.add_argument(
        "--units", type=Path, help="host systemd directory to inventory by digest only"
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        help="compare a new candidate against a reviewed JSON receipt",
    )
    try:
        print(json.dumps(compare(parser.parse_args()), indent=2, sort_keys=True))
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Release comparison failed: {exc}")
