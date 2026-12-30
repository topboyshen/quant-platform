"""Build a new pinned observer directory. Never edit the current binding or study."""

import argparse
import base64
import datetime as dt
import hashlib
import importlib.metadata
import json
import shutil
import sys
import tempfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
sys.path.insert(0, str(SOURCE))
import watch

# Only the research and market dependencies used by read.py, including the
# rotation facade imported lazily. No CLI, job runner or notification code.
MODULES = [
    "__init__",
    "config",
    "db",
    "market/__init__",
    "market/http",
    "market/kline",
    "market/trading_calendar",
    "models/*",
    "research/__init__",
    "research/etf_score",
    "research/rotation_snapshot",
    "research/rotation_study",
    "research/freeze/*",
    "research/recompute/*",
    "research/statistics/*",
    "research/validation/*",
    "signals/__init__",
    "signals/audit",
    "signals/chain_base",
    "signals/eod",
    "signals/indicators",
    "signals/macro",
    "signals/return_convention",
    "signals/risk",
    "signals/rotation_shadow",
    "signals/rotation_shadow_data",
    "signals/rotation_shadow_plan",
    "signals/rotation_shadow_replay",
    "signals/universe",
]
PACKAGES = {
    "duckdb",
    "greenlet",
    "psycopg",
    "psycopg-binary",
    "pyarrow",
    "sqlalchemy",
    "typing-extensions",
}


def copy_sources(src, plan, output):
    if (
        not src.is_dir()
        or src.is_symlink()
        or any(p.is_symlink() for p in src.rglob("*"))
    ):
        raise ValueError("missing or linked source")
    actual = {p.relative_to(src).as_posix(): watch.digest(p) for p in src.rglob("*.py")}
    if actual != plan["sources"]:
        raise ValueError("registered source drift")
    for module in MODULES:
        paths = list(src.glob(f"qp/{module}.py"))
        if not paths:
            raise ValueError(f"missing registered module: {module}")
        for path in paths:
            target = output / path.relative_to(src)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
            if watch.digest(target) != actual[path.relative_to(src).as_posix()]:
                raise ValueError(f"copy failed: {path.name}")


def copy_dependencies(site, lock, dest):
    """Copy installed wheel files by RECORD, without symlinks or absolute paths."""
    expected = {}
    for line in lock.read_text().splitlines():
        name, _, version = line.partition("==")
        expected[name.lower().replace("_", "-")] = version
    copied = set()
    for dist in importlib.metadata.distributions(path=[str(site)]):
        name = dist.name.lower().replace("_", "-")
        if name not in PACKAGES:
            continue
        if dist.version != expected.get(name) or not dist.files or name in copied:
            raise ValueError(f"wrong or ambiguous dependency: {name}")
        copied.add(name)
        for file in dist.files:
            # Development headers such as greenlet.h live outside site-packages.
            if file.suffix in (".pyc", ".h") or file.name == "RECORD":
                continue
            if file.is_absolute() or ".." in file.parts or file.suffix == ".pth":
                raise ValueError(f"unexpected dependency path: {file}")
            src = site / file
            if not src.resolve(strict=True).is_relative_to(site) or src.is_symlink():
                raise ValueError(f"linked dependency: {file}")
            data = src.read_bytes()
            encoded = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(
                b"="
            )
            if (
                not file.hash
                or file.hash.mode != "sha256"
                or file.hash.value != encoded.decode()
            ):
                raise ValueError(f"dependency digest mismatch: {file}")
            out = dest / file
            out.parent.mkdir(parents=True, exist_ok=True)
            with out.open("xb") as stream:
                stream.write(data)
    if copied != PACKAGES:
        raise ValueError(f"missing dependencies: {sorted(PACKAGES - copied)}")


def prepare(study, sources, site, lock, dest, registration, protocol):
    if dest.exists() or dest.is_symlink():
        raise ValueError("use a fresh runtime directory")
    plan = watch.verified(study / "registration.json", registration)
    if watch.digest(study / "watch.py") != plan["watch_sha256"]:
        raise ValueError("original launcher drift")
    today = dt.datetime.now(watch.CST).date().isoformat()
    anchor, _ = watch.read_records(study / "records", today, registration)
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        root = Path(temp) / "bundle"
        root.mkdir()
        # The current guide can change after a study is registered. Its prose
        # is not interchangeable with the bytes used by the offline auditors.
        document = root / "ATTRIBUTION.md"
        shutil.copyfile(protocol, document)
        if watch.digest(document) != plan["protocol_sha256"]:
            raise ValueError("registered protocol drift")
        copy_sources(sources, plan, root)
        copy_dependencies(site.resolve(strict=True), lock, root / "vendor")
        for name in ("watch.py", "read.py"):
            shutil.copyfile(SOURCE / name, root / name)
        data = {
            "registration_sha256": registration,
            "anchor": anchor,
            "files": watch.inventory(root),
        }
        manifest = root / "runtime.json"
        manifest.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
        digest = watch.digest(manifest)
        root.rename(dest)
    return digest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("study", "sources", "site", "lock", "dest"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--registration", required=True)
    parser.add_argument("--protocol", required=True, type=Path)
    print(prepare(**vars(parser.parse_args())))
