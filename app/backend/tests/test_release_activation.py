"""Exercise release verification and activation with isolated deployment commands."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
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


def _script(path: Path, body: str) -> Path:
    path.write_text("#!/usr/bin/env bash\nset -eu\n" + body.strip() + "\n")
    path.chmod(0o700)
    return path


def test_dry_run_preserves_current_symlink(tmp_path):
    previous = tmp_path / "prev"
    release = tmp_path / "next"
    _fake_release(previous)
    _fake_release(release)
    current = tmp_path / "current"
    current.symlink_to(previous)
    review_ran = tmp_path / "review-ran"
    _script(tmp_path / "research-review-hook", f"touch {shlex.quote(str(review_ran))}")
    result = subprocess.run(
        [str(SCRIPT), "--release", str(release), "--previous", str(previous), "--current", str(current), "--dry-run"],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "DRY_RUN OK" in result.stdout
    assert current.resolve() == previous.resolve()
    assert not review_ran.exists()
    assert not (tmp_path / ".release-activation.lock").exists()


@pytest.fixture
def activation(tmp_path):
    previous = tmp_path / "previous"
    release = tmp_path / "next"
    _fake_release(previous)
    _fake_release(release)
    current = tmp_path / "current"
    current.symlink_to(previous)
    events = tmp_path / "events"
    health_url = "http://127.0.0.1:1/api/health"
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    _script(fake_bin / "id", 'test "$1" = -u\necho 0')
    _script(
        fake_bin / "systemctl",
        """
test "$*" = 'restart qp-test-activation.service'
printf 'restart %s\\n' "$(readlink -f "$QP_TEST_CURRENT")" >> "$QP_TEST_EVENTS"
""",
    )
    _script(
        fake_bin / "curl",
        """
test "${@: -1}" = "$QP_TEST_HEALTH_URL"
printf 'health %s\\n' "$(readlink -f "$QP_TEST_CURRENT")" >> "$QP_TEST_EVENTS"
""",
    )
    smoke = _script(
        tmp_path / "smoke",
        """
printf 'smoke %s\\n' "$(readlink -f "$QP_TEST_CURRENT")" >> "$QP_TEST_EVENTS"
exit "$QP_TEST_SMOKE_STATUS"
""",
    )
    _script(
        tmp_path / "research-review-hook",
        """
test "$#" = 2
test "$1" = "$(readlink -f "$QP_TEST_CURRENT")"
test "$2" = "$QP_TEST_HEALTH_URL"
if flock --shared -n "${QP_TEST_CURRENT%/*}/.release-activation.lock" true; then
    echo "activation lock is not held" >&2
    exit 2
fi
printf 'review %s\\n' "$1" >> "$QP_TEST_EVENTS"
exit "$QP_TEST_REVIEW_STATUS"
""",
    )

    def run(smoke_status=0, review_status=0):
        return subprocess.run(
            [
                SCRIPT,
                "--release",
                str(release) + "/.",
                "--previous",
                previous,
                "--current",
                current,
                "--service",
                "qp-test-activation.service",
                "--health-url",
                health_url,
                "--db-check-cmd",
                "true",
                "--smoke",
                shlex.quote(str(smoke)),
            ],
            env={
                **os.environ,
                "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
                "QP_TEST_CURRENT": str(current),
                "QP_TEST_EVENTS": str(events),
                "QP_TEST_HEALTH_URL": health_url,
                "QP_TEST_SMOKE_STATUS": str(smoke_status),
                "QP_TEST_REVIEW_STATUS": str(review_status),
            },
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )

    return run


@pytest.mark.parametrize(
    ("smoke_status", "review_status", "rollback_reason"),
    [(0, 0, None), (0, 1, "research_review_failed"), (1, 0, "smoke_failed")],
)
def test_activation_gates_research_review(activation, tmp_path, smoke_status, review_status, rollback_reason):
    previous, release = tmp_path / "previous", tmp_path / "next"
    current, events = tmp_path / "current", tmp_path / "events"
    result = activation(smoke_status, review_status)
    expected_events = [f"restart {release}", f"health {release}", f"smoke {release}"]
    if smoke_status == 0:
        expected_events.append(f"review {release}")
    if rollback_reason:
        expected_events.extend((f"restart {previous}", f"health {previous}"))
        assert result.returncode == 1, result.stdout + result.stderr
        assert f"ROLLBACK_START reason={rollback_reason}" in result.stdout
        assert "ROLLBACK_OK" in result.stdout
        assert "ACTIVATE_OK" not in result.stdout
        assert current.resolve() == previous
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        relevant = [
            line.split()[0]
            for line in result.stdout.splitlines()
            if line.startswith(("RESEARCH_REVIEW_", "ACTIVATE_OK"))
        ]
        assert relevant == ["RESEARCH_REVIEW_START", "RESEARCH_REVIEW_OK", "ACTIVATE_OK"]
        assert current.resolve() == release
    assert events.read_text().splitlines() == expected_events, result.stdout + result.stderr


def test_activation_without_optional_hook(activation, tmp_path):
    (tmp_path / "research-review-hook").unlink()
    result = activation()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "RESEARCH_REVIEW" not in result.stdout
    assert (tmp_path / "current").resolve() == tmp_path / "next"


def test_activation_rejects_writable_hook_before_preflight(activation, tmp_path):
    (tmp_path / "research-review-hook").chmod(0o775)
    result = activation()
    assert result.returncode == 2 and "RESEARCH_REVIEW_HOOK_INVALID" in result.stderr
    assert "DB_CHECK_START" not in result.stdout
    assert (tmp_path / "current").resolve() == tmp_path / "previous"


def test_queued_activation_rechecks_current_after_lock(activation, tmp_path):
    # Simulate a concurrent deployment finishing while the exclusive lock is awaited.
    _script(
        tmp_path / "bin" / "flock",
        """
test "$*" = '-x 9'
ln -sfnT "${QP_TEST_CURRENT%/*}/next" "$QP_TEST_CURRENT"
exec /usr/bin/flock "$@"
""",
    )
    result = activation()
    assert result.returncode == 2 and "not the declared previous" in result.stderr
    assert "DB_CHECK_START" not in result.stdout
    assert (tmp_path / "current").resolve() == tmp_path / "next"
    assert not (tmp_path / "events").exists()


def test_bad_switch_path_does_not_write_into_directory(activation, tmp_path):
    staging = tmp_path / "current.tmp"
    staging.mkdir()
    result = activation()
    assert result.returncode == 1 and "reason=switch_failed" in result.stdout
    assert "ROLLBACK_OK" not in result.stdout
    assert (tmp_path / "current").resolve() == tmp_path / "previous"
    assert not list(staging.iterdir())
    assert not (tmp_path / "events").exists()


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
