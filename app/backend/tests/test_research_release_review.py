"""Release identity and rollback signals using isolated files and a simulated API."""

from __future__ import annotations

import hashlib
import io
import json
import runpy
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.assets

DEPLOY_BIN = Path(__file__).resolve().parents[3] / "app" / "deploy" / "bin"
REVIEW = DEPLOY_BIN / "qp-research-review-on-release"
HEALTH_URL = "http://127.0.0.1:1/api/health"


@pytest.fixture
def review(tmp_path, monkeypatch):
    content = b"candidate"
    manifest = {"backend/module.py": hashlib.sha256(content).hexdigest()}
    raw = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(raw).hexdigest()
    releases = tmp_path / "releases"
    release = releases / f"candidate-{digest[:12]}"
    for part in ("backend", "deploy", "frontend", "research"):
        (release / part).mkdir(parents=True)
    (release / "backend/module.py").write_bytes(content)
    (release / "CONTENT.sha256.json").write_bytes(raw)
    (release / "RELEASE_SHA").write_text(digest + "\n")
    (release / "RELEASE_NAME").write_text(release.name + "\n")
    current = tmp_path / "current"
    current.symlink_to(release)
    main = runpy.run_path(str(REVIEW))["main"]
    state = SimpleNamespace(
        release=release,
        digest=digest,
        current=current,
        health={"status": "ok", "db": True, "version": release.name},
        calls=[],
        after_manifest=None,
    )

    def read_api(url, *, timeout):
        assert url == HEALTH_URL and timeout > 0
        state.calls.append("health")
        return io.BytesIO(json.dumps(state.health).encode())

    def run_verifier(command, **kwargs):
        assert command == [str(DEPLOY_BIN / "qp-verify-release"), str(release)]
        assert kwargs["check"] and kwargs["timeout"] > 0
        state.calls.append("manifest")
        result = subprocess.run(command, **kwargs)
        if state.after_manifest is not None:
            state.after_manifest()
        return result

    def invoke(*prefix):
        monkeypatch.setattr(sys, "argv", [str(REVIEW), *map(str, prefix), str(release), HEALTH_URL])
        return main()

    monkeypatch.setitem(main.__globals__, "CURRENT", current)
    monkeypatch.setitem(main.__globals__, "urlopen", read_api)
    monkeypatch.setitem(
        main.__globals__, "subprocess", SimpleNamespace(run=run_verifier, SubprocessError=subprocess.SubprocessError)
    )
    state.invoke = invoke
    return state


@pytest.mark.parametrize("wrapper", ["current", "legacy-missing", "legacy-invalid"])
def test_only_release_health_and_files_are_required(review, tmp_path, wrapper, capsys):
    retired = tmp_path / "retired"
    if wrapper == "legacy-invalid":
        retired.mkdir()
        (retired / "release-sha256").write_text("invalid")
        (retired / "review.py").write_text("raise AssertionError")
    args = [] if wrapper == "current" else [retired]
    assert review.invoke(*args) == 0
    assert review.digest in capsys.readouterr().out
    assert review.calls == ["health", "manifest", "health"]
    if wrapper == "legacy-invalid":
        assert (retired / "release-sha256").read_text() == "invalid"
        assert sorted(p.name for p in retired.iterdir()) == ["release-sha256", "review.py"]
    else:
        assert not retired.exists()


@pytest.mark.parametrize("field", ["db", "status", "version", "malformed"])
@pytest.mark.parametrize("when", ["before", "after"])
def test_unhealthy_or_wrong_api_signals_rollback(review, field, when, capsys):
    def change():
        if field == "malformed":
            review.health = []
        else:
            review.health[field] = {"db": False, "status": "error", "version": "other"}[field]

    if when == "before":
        change()
    else:
        review.after_manifest = change
    assert review.invoke() == 1
    assert "healthy candidate" in capsys.readouterr().err
    assert review.calls == (["health"] if when == "before" else ["health", "manifest", "health"])


@pytest.mark.parametrize("problem", ["missing", "changed", "extra"])
def test_manifest_mismatch_signals_rollback(review, problem):
    source = review.release / "backend/module.py"
    if problem == "missing":
        source.unlink()
    elif problem == "changed":
        source.write_bytes(b"tampered")
    else:
        (review.release / "frontend/extra").touch()
    assert review.invoke() == 1
    assert review.calls == ["health", "manifest"]


@pytest.mark.parametrize("field", ["RELEASE_SHA", "RELEASE_NAME"])
def test_invalid_release_identity_fails_before_health(review, field, capsys):
    (review.release / field).write_text("invalid")
    assert review.invoke() == 1
    assert "invalid candidate identity" in capsys.readouterr().err
    assert review.calls == []


@pytest.mark.parametrize("changed", ["current", "digest"])
def test_release_change_during_manifest_check_signals_rollback(review, changed, tmp_path, capsys):
    def change():
        if changed == "current":
            review.current.unlink()
            review.current.symlink_to(tmp_path)
        else:
            # The directory suffix alone cannot detect a change in the remaining digest.
            (review.release / "RELEASE_SHA").write_text(review.digest[:12] + "0" * 52)

    review.after_manifest = change
    assert review.invoke() == 1
    assert ("active release" if changed == "current" else "digest changed") in capsys.readouterr().err


def test_development_checks_use_offline_evidence_contracts():
    suites = runpy.run_path(str(DEPLOY_BIN / "qp-verify-development"))["SUITES"]
    assert suites["C"][0] == "test_validation_evidence_contract"
    for module, _, _ in suites.values():
        assert Path(__file__).with_name(module + ".py").is_file()
