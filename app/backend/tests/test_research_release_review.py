"""Exercise the research release gate against fake API and observer results."""

from __future__ import annotations

import datetime as dt
import io
import json
import runpy
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.assets

DEPLOY_BIN = Path(__file__).resolve().parents[3] / "app" / "deploy" / "bin"
OLD_DIGEST = "1" * 64
NEW_DIGEST = "2" * 64
OTHER_DIGEST = "3" * 64
HEALTH_URL = "http://127.0.0.1:1/api/health"
TRADE_DATE = "2026-12-29"
CALENDAR = [
    "2026-12-23",
    "2026-12-24",
    "2026-12-25",
    "2026-12-28",
    TRADE_DATE,
    "2026-12-30",
    "2026-12-31",
    "2027-01-04",
    "2027-01-05",
    "2027-01-06",
]


@pytest.fixture
def reviewer():
    return runpy.run_path(str(DEPLOY_BIN.parent / "observation" / "review.py"))


@pytest.fixture
def release_review(tmp_path, monkeypatch):
    releases = tmp_path / "releases"
    release = releases / f"candidate-{NEW_DIGEST[:12]}"
    previous = releases / f"previous-{OLD_DIGEST[:12]}"
    release.mkdir(parents=True)
    previous.mkdir()
    (release / "RELEASE_SHA").write_text(NEW_DIGEST + "\n")
    (release / "RELEASE_NAME").write_text(release.name + "\n")
    current = tmp_path / "current"
    current.symlink_to(release)

    observer = tmp_path / "observer"
    records = observer / "records"
    records.mkdir(parents=True)
    binding = observer / "release-sha256"
    binding.write_text(OLD_DIGEST + "\n")
    verify_and_bind = runpy.run_path(str(DEPLOY_BIN / "qp-research-review-on-release"))["verify_and_bind"]
    state = SimpleNamespace(
        binding=binding,
        records=records,
        release=release,
        previous=previous,
        current=current,
        calls=[],
        returncode=0,
        health={"status": "ok", "db": True, "version": release.name},
        on_review=None,
        report={
            "scope": "release",
            "status": "DAY_VERIFIED",
            "issues": [],
            "evidence_through": TRADE_DATE,
            "research_window": {
                "ok": True,
                "archive_verified": True,
                "release_sha256": NEW_DIGEST,
                "release": release.name,
                "evaluated_through": TRADE_DATE,
            },
            "daily_check": {
                "as_of": TRADE_DATE,
                "release": release.name,
                "content": NEW_DIGEST[:12],
                "issues": [],
                "pending": [],
            },
        },
    )

    def check_api(url, *, timeout):
        assert url == HEALTH_URL and timeout > 0
        state.calls.append("health")
        return io.BytesIO(json.dumps(state.health).encode())

    def run_check(command, **kwargs):
        assert kwargs["timeout"] > 0
        assert binding.read_text() == OLD_DIGEST + "\n"
        if command[0] == str(DEPLOY_BIN / "qp-verify-release"):
            assert command[1:] == [str(release)] and kwargs["check"]
            state.calls.append("manifest")
            return subprocess.CompletedProcess(command, 0)
        assert command[1:] == ["-I", "-B", str(observer / "review.py"), "--for-release", NEW_DIGEST]
        state.calls.append("review")
        if state.on_review is not None:
            state.on_review()
        return subprocess.CompletedProcess(command, state.returncode, json.dumps(state.report))

    monkeypatch.setitem(verify_and_bind.__globals__, "CURRENT", current)
    monkeypatch.setitem(verify_and_bind.__globals__, "urlopen", check_api)
    monkeypatch.setitem(verify_and_bind.__globals__, "subprocess", SimpleNamespace(run=run_check))
    state.verify = lambda: verify_and_bind(observer, release, HEALTH_URL)
    return state


def test_release_gate_replaces_binding_after_verification(release_review):
    previous_inode = release_review.binding.stat().st_ino
    release_review.verify()

    assert release_review.calls == ["health", "manifest", "review", "health"]
    assert release_review.binding.read_text() == NEW_DIGEST + "\n"
    assert release_review.binding.stat().st_ino != previous_inode
    assert not list(release_review.binding.parent.glob(".release-sha256-*"))
    (record,) = release_review.records.glob("release-review-*.json")
    receipt = json.loads(record.read_text())
    assert receipt["verified"] is True
    assert receipt["sha256"] == NEW_DIGEST
    assert receipt["previous_sha256"] == OLD_DIGEST


@pytest.mark.parametrize(
    ("section", "key", "bad_value"),
    [
        ("process", "returncode", 1),
        ("report", "scope", "observation"),
        ("report", "status", "WAITING"),
        ("report", "issues", ["release_changed_review_required"]),
        ("research_window", "release", "other-release"),
        ("daily_check", "content", OLD_DIGEST[:12]),
        ("research_window", "release_sha256", NEW_DIGEST[:-1] + "0"),
        ("research_window", "archive_verified", False),
        ("daily_check", "as_of", "2026-12-28"),
        ("daily_check", "issues", ["engine_mismatch"]),
        ("daily_check", "pending", ["dual_engine"]),
    ],
)
def test_release_gate_keeps_binding_if_evidence_fails(release_review, section, key, bad_value):
    if section == "process":
        setattr(release_review, key, bad_value)
    else:
        report = release_review.report if section == "report" else release_review.report[section]
        report[key] = bad_value

    with pytest.raises(ValueError, match="research evidence did not pass"):
        release_review.verify()

    assert release_review.calls == ["health", "manifest", "review"]
    assert release_review.binding.read_text() == OLD_DIGEST + "\n"
    (record,) = release_review.records.glob("release-review-*.json")
    assert json.loads(record.read_text())["verified"] is False


@pytest.mark.parametrize(
    ("changed", "message"),
    [
        ("api", "API is not serving the healthy candidate release"),
        ("current", "candidate is not the active release"),
        ("binding", "active release or binding changed during review"),
    ],
)
def test_release_gate_keeps_binding_if_release_changes_during_review(release_review, changed, message):
    def change():
        if changed == "api":
            release_review.health["version"] = release_review.previous.name
        elif changed == "current":
            release_review.current.unlink()
            release_review.current.symlink_to(release_review.previous)
        else:
            release_review.binding.write_text(OTHER_DIGEST + "\n")

    release_review.on_review = change
    with pytest.raises(ValueError, match=message):
        release_review.verify()

    expected = OTHER_DIGEST if changed == "binding" else OLD_DIGEST
    assert release_review.binding.read_text() == expected + "\n"
    assert not list(release_review.binding.parent.glob(".release-sha256-*"))

    (record,) = release_review.records.glob("release-review-*.json")
    assert json.loads(record.read_text())["verified"] is False


def test_release_gate_failed_binding_write_retains_previous_pin(release_review, monkeypatch):
    original = Path.replace

    def refuse_binding(path, target):
        if target == release_review.binding:
            raise OSError("binding not writable")
        return original(path, target)

    monkeypatch.setattr(Path, "replace", refuse_binding)
    with pytest.raises(OSError, match="binding not writable"):
        release_review.verify()
    assert release_review.binding.read_text() == OLD_DIGEST + "\n"
    assert not list(release_review.binding.parent.glob(".release-sha256-*"))
    (record,) = release_review.records.glob("release-review-*.json")
    assert json.loads(record.read_text())["verified"] is False


def test_release_gate_rejects_symlink_binding(release_review):
    binding = release_review.binding
    outside = binding.rename(binding.with_name("other-file"))
    binding.symlink_to(outside)
    with pytest.raises(ValueError, match="binding file"):
        release_review.verify()
    assert release_review.calls == []
    assert binding.is_symlink() and outside.read_text() == OLD_DIGEST + "\n"


@pytest.mark.parametrize(
    ("name", "code", "payload", "status"),
    [
        ("check_compare.py", 1, {"status": "PASS"}, "ERROR"),
        ("check_compare.py", 2, {"status": "PENDING"}, "PENDING"),
        ("check_window.py", 2, {"status": "complete", "ok": True}, "ERROR"),
    ],
)
def test_checker_exit_must_agree_with_success(reviewer, monkeypatch, name, code, payload, status):
    invoke = reviewer["invoke"]

    def run(command, **kwargs):
        assert Path(command[-1]).name == name
        return subprocess.CompletedProcess(command, code, json.dumps(payload))

    monkeypatch.setitem(invoke.__globals__, "subprocess", SimpleNamespace(run=run))
    assert invoke(name)["status"] == status


@pytest.fixture
def observation(reviewer, monkeypatch):
    review = reviewer["review"]
    state = SimpleNamespace(calendar=CALENDAR.copy(), window={}, comparison={}, comparisons=[], daily_days=[])

    def invoke(name, *args):
        if name == "check_window.py":
            state.as_of = args[1] if args else TRADE_DATE
            if args:
                assert args[0] == "--as-of"
            due = [day for day in state.calendar if day <= state.as_of]
            complete = len(due) == 10
            return {
                "scope": "observation",
                "start": CALENDAR[0],
                "as_of": state.as_of,
                "ok": True,
                "issues": [],
                "waiting": [],
                "archive_verified": True,
                "calendar": {"open_days": state.calendar, "gaps": []},
                "evaluated_through": due[-1],
                "release_sha256": NEW_DIGEST,
                "status": "complete" if complete else "pending" if state.as_of == due[-1] else "closed",
                "complete": complete,
                "progress": f"{len(due)}/10",
                "days": [
                    {"date": day, "verified": True, "dual": {"id": idx}, "freeze": {"rows": {"universe": 40}}}
                    for idx, day in enumerate(due, start=1)
                ],
                **state.window,
            }
        assert name == "check_compare.py" and len(args) == 2 and args[0] == "--date"
        day = args[1]
        state.comparisons.append(day)
        result = {"status": "PASS", "date": day, "job": "research.compare", "timer_count": 1, "issues": []}
        if day == TRADE_DATE:
            result.update(state.comparison)
        return result

    def verify_daily(day, window, expected_release):
        state.daily_days.append(day)
        assert expected_release == NEW_DIGEST
        return {"as_of": day}, []

    monkeypatch.setitem(review.__globals__, "invoke", invoke)
    monkeypatch.setitem(review.__globals__, "read_job", lambda _: {})
    monkeypatch.setitem(review.__globals__, "assess_maturity", lambda *_: "PASS")
    monkeypatch.setitem(review.__globals__, "verify_daily", verify_daily)
    state.run = lambda clock, release=True: review(dt.datetime.fromisoformat(clock), NEW_DIGEST, for_release=release)
    return state


@pytest.mark.parametrize(
    ("clock", "as_of", "evidence_through", "status"),
    [
        ("2026-12-29T18:49:59+08:00", "2026-12-28", "2026-12-28", "DAY_VERIFIED"),
        ("2026-12-29T18:50:00+08:00", TRADE_DATE, TRADE_DATE, "REVIEW"),
        ("2026-12-27T20:00:00+08:00", "2026-12-27", "2026-12-25", "CLOSED"),
        ("2027-01-09T08:00:00+08:00", "2027-01-06", "2027-01-06", "WINDOW_COMPLETE"),
    ],
)
def test_release_review_checks_evidence_due_at_cutoff(observation, clock, as_of, evidence_through, status):
    if status == "REVIEW":
        observation.comparison["status"] = "PENDING"
    report = observation.run(clock)
    assert observation.as_of == as_of
    assert observation.comparisons == [day for day in CALENDAR if day <= evidence_through]
    assert observation.daily_days == [evidence_through]
    assert report["status"] == status
    assert report["scope"] == "release"
    assert report["evidence_through"] == evidence_through
    assert report["issues"] == ([TRADE_DATE + ":compare:PENDING"] if status == "REVIEW" else [])


@pytest.mark.parametrize("damage", ["duplicate", "missing", "unordered", "late", "incomplete"])
def test_window_requires_distinct_sessions_and_all_due_evidence(observation, damage):
    if damage == "duplicate":
        observation.calendar[2] = observation.calendar[1]
    elif damage == "missing":
        observation.calendar.pop()
    elif damage == "unordered":
        observation.calendar[2:4] = observation.calendar[2:4][::-1]
    elif damage == "late":
        observation.calendar[-1] = "2027-01-07"
    else:
        observation.window.update(status="pending", complete=False)
    report = observation.run("2027-01-06T19:00:00+08:00")
    assert report["status"] == "REVIEW"
    assert "release_evidence_incomplete" in report["issues"]
    if damage in {"duplicate", "missing", "unordered"}:
        assert not observation.comparisons and not observation.daily_days


@pytest.mark.parametrize(
    ("changed", "issue"),
    [
        ({"date": "2026-12-28"}, "receipt_mismatch"),
        ({"job": "research.freeze_daily"}, "receipt_mismatch"),
        ({"issues": ["mismatch"]}, "receipt_mismatch"),
        ({"timer_count": None}, "timer_count"),
        ({"timer_count": 2}, "timer_count"),
    ],
)
def test_comparison_pass_requires_same_session_and_one_timer(observation, changed, issue):
    observation.comparison.update(changed)
    report = observation.run("2026-12-29T19:00:00+08:00")
    assert report["status"] == "REVIEW"
    assert report["issues"] == [f"{TRADE_DATE}:compare:{issue}"]


def test_evening_observer_keeps_today_pending_without_changing_release_cutoff(observation):
    observation.comparison.update(status="PENDING", timer_count=0)
    report = observation.run("2026-12-29T18:45:00+08:00", release=False)
    assert observation.daily_days == [TRADE_DATE]
    assert report["status"] == "WAITING" and report["issues"] == []
    assert "scope" not in report
