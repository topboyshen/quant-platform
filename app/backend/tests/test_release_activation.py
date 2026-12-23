"""Deploy health gate: dry-run and static safety checks."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.assets

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "app" / "deploy" / "bin" / "qp-release-activate"
VERIFY = SCRIPT.with_name("qp-verify-release")


def _fake_release(path: Path) -> None:
    (path / "venv" / "bin").mkdir(parents=True)
    qp = path / "venv" / "bin" / "qp"
    qp.write_text("#!/usr/bin/env bash\nexit 0\n")
    qp.chmod(0o755)


def test_dry_run_preserves_current_symlink(tmp_path):
    previous = tmp_path / "prev"
    release = tmp_path / "next"
    _fake_release(previous)
    _fake_release(release)
    current = tmp_path / "current"
    current.symlink_to(previous)
    result = subprocess.run(
        [str(SCRIPT), "--release", str(release), "--previous", str(previous), "--current", str(current), "--dry-run"],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "DRY_RUN OK" in result.stdout
    assert current.resolve() == previous.resolve()


def test_script_has_atomic_switch_health_and_rollback():
    text = SCRIPT.read_text(encoding="utf-8")
    assert os.access(SCRIPT, os.X_OK)
    assert "mv -T" in text and "$CURRENT.tmp" in text
    assert "health_ok" in text and "ROLLBACK_OK" in text
    assert "systemctl restart" in text
    assert "qp-release-activate" in text
    assert "DB_CHECK_FAILED" in text and "DB_CHECK_OK" in text
    assert text.index("DB_CHECK_FAILED") < text.index('echo "ACTIVATE_START')


def test_verify_release_checks_contents_and_rebuilt_sources(tmp_path):
    release, checkout = tmp_path / "release", tmp_path / "checkout"
    manifest = {}
    for name, origin in [
        ("backend/qp.py", "app/backend/qp.py"),
        ("deploy/units.md", "app/deploy/units.md"),
        ("research/replay.py", "research/replay.py"),
        ("frontend/index.html", "app/frontend/dist/index.html"),
    ]:
        for path in (release / name, checkout / origin):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name)
        manifest[name] = hashlib.sha256(name.encode()).hexdigest()
    (release / "CONTENT.sha256.json").write_text(json.dumps(manifest, indent=2))
    digest = hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    (release / "RELEASE_SHA").write_text(digest + "\n")

    def check(error=None):
        result = subprocess.run([VERIFY, release, "--checkout", checkout], text=True, capture_output=True)
        if error is None:
            assert result.returncode == 0 and "Verified 4 files" in result.stdout
        else:
            assert result.returncode != 0 and error in result.stderr

    check()
    extra = release / "backend/extra.py"
    extra.write_text("extra")
    check("file list differs")
    extra.unlink()
    (checkout / "app/frontend/dist/index.html").write_text("different build")
    check("checkout mismatch")
    (release / "backend/qp.py").write_text("drift")
    check("release mismatch")
    (release / "RELEASE_SHA").write_text("wrong digest")
    check("manifest digest differs")
