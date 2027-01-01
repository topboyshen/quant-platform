"""A scoped upgrade must account for the actual package as well as the source tree."""

import hashlib
import json
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.assets
ROOT = Path(__file__).resolve().parents[3]
SCOPE = ROOT / "tools/release_scope.py"
VERIFY = ROOT / "app/deploy/bin/qp-verify-release"


def _release(root, extra):
    manifest = {}
    for key, content in {
        "backend/qp/app.py": "x = 0",
        "deploy/unit.md": "doc",
        "research/archive/replay.py": "audit",
        "frontend/index.html": "app",
        **extra,
    }.items():
        path = root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        manifest[key] = hashlib.sha256(path.read_bytes()).hexdigest()
    raw = json.dumps(manifest, sort_keys=True, separators=(",", ":"))
    (root / "CONTENT.sha256.json").write_text(raw)
    (root / "RELEASE_SHA").write_text(hashlib.sha256(raw.encode()).hexdigest())
    (root / "RELEASE_NAME").write_text(root.name)


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("deploy/bin/qp-offsite-push", "disabled"),
        ("deploy/systemd/qp-offsite-push.timer", "disabled"),
        ("deploy/systemd/qp-offsite-push.service", "disabled"),
        ("deploy/systemd/other.service.d/extra.conf", "OnSuccess=qp-offsite-push.service"),
    ],
)
def test_resealed_legacy_copy_is_readable_but_not_a_new_candidate(tmp_path, filename, content):
    _release(tmp_path, {filename: content})
    cmd = [sys.executable, str(VERIFY), str(tmp_path)]
    subprocess.run(cmd, check=True)
    result = subprocess.run([*cmd, "--candidate"], capture_output=True, text=True)
    assert result.returncode and "retired backup sender" in result.stderr


def test_scope_pins_both_sides_and_rejects_hidden_python_replacements():
    check = runpy.run_path(str(SCOPE))["check_changes"]
    known = {"backend/qp/old.py": ["new", "old"], "deploy/doc": [None, "old"]}
    check({"backend/qp/old.py": ["new", "old"]}, known)
    for changed in (
        {},
        {"backend/qp/old.py": ["edited", "old"]},
        {"backend/qp/old.py": ["new", "modified"]},
        {**known, "deploy/new": ["new", None]},
    ):
        with pytest.raises(ValueError):
            check(changed, known)
    with pytest.raises(ValueError):
        check({"frontend/app": [None, "old"]}, {"frontend/app": [None, "old"]})


def test_compare_includes_installed_code_and_real_unit_files(tmp_path, monkeypatch):
    scope = runpy.run_path(str(SCOPE))
    release = tmp_path / "candidate"
    _release(release, {"deploy/systemd/qp-test.timer": "same"})
    site = tmp_path / "installed/qp"
    site.mkdir(parents=True)
    module = site / "app.py"
    module.write_text("x = 0")
    units = tmp_path / "units"
    units.mkdir()
    (units / "qp-test.timer").write_text("same")
    (units / "qp-extra.timer").write_text("host-only")
    compare = scope["compare"]
    monkeypatch.setitem(compare.__globals__, "git", lambda *_: b"hash")
    monkeypatch.setitem(
        compare.__globals__,
        "checkout_files",
        lambda _, manifest: {k: v for k, v in manifest.items() if not k.startswith("frontend/")},
    )
    from argparse import Namespace

    args = Namespace(
        release=release,
        revision="HEAD",
        site_packages=site.parent,
        units=units,
        dist=release / "frontend",
        baseline=None,
        exact=False,
    )
    result = compare(args)
    assert result["source_to_release"] == {}
    assert set(result["host_units"]["release_to_host"]) == {"qp-extra.timer"}
    args.exact = True
    with pytest.raises(ValueError, match="research scope"):
        compare(args)
    monkeypatch.setitem(compare.__globals__, "RESEARCH_ROOTS", {"archive"})
    _release(release, {"deploy/systemd/qp-test.timer": "same", "backend/requirements-runtime.lock": "pinned"})
    (release / "requirements.lock").write_text("different")
    with pytest.raises(ValueError, match="installed lock"):
        compare(args)
    (release / "requirements.lock").write_text("pinned")
    assert compare(args)["source_to_release"] == {}
    args.dist = tmp_path / "rebuilt"
    args.dist.mkdir()
    (args.dist / "index.html").write_text("unexpected")
    with pytest.raises(ValueError, match="frontend/index.html"):
        compare(args)
    args.dist = release / "frontend"
    args.exact = False
    args.baseline = tmp_path / "before.json"
    args.baseline.write_text(json.dumps(result))
    assert compare(args)["installed_python_count"] == 1
    (units / "qp-test.timer").write_text("drift")
    with pytest.raises(ValueError, match="host units changed"):
        compare(args)
    (units / "qp-test.timer").write_text("same")
    module.write_text("x = 42")
    with pytest.raises(ValueError, match="installed Python"):
        compare(args)
