"""Exercise the CI policy offline with both complete reports and failed scans."""

import importlib.util
import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.assets


@pytest.fixture
def policy(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[2] / "deploy/bin/dependency-audit.py"
    spec = importlib.util.spec_from_file_location("dependency_audit", path)
    audit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(audit)
    (tmp_path / "requirements.lock").write_text("Example_Package==1.0\n", encoding="utf-8")
    monkeypatch.setattr(audit, "BACKEND", tmp_path)
    monkeypatch.setattr(audit, "_load_exceptions", lambda: [])
    return audit


def python_report(version="1.0", vulns=()):
    return {"dependencies": [{"name": "example-package", "version": version, "vulns": list(vulns)}]}


def npm_report(severity=None):
    levels = {level: int(level == severity) for level in ("info", "low", "moderate", "high", "critical")}
    return {
        "vulnerabilities": {"example": {"severity": severity}} if severity else {},
        "metadata": {
            "dependencies": {"total": 2, "dev": 1},
            "vulnerabilities": {**levels, "total": int(bool(severity))},
        },
    }


def check(policy, python=None, npm=None):
    def simulate(command, cwd=None):
        if command[0] == "npm":
            assert "--include=dev" in command and "--omit=dev" not in command
            assert "--audit-level=low" in command
            code, data = npm or (0, npm_report())
            return code, "npm notice\n" + json.dumps(data)
        assert "--strict" in command
        code, data = python or (0, python_report())
        return code, json.dumps(data)

    policy._run = simulate
    return policy.main()


def test_complete_reports_obey_severity_policy(policy):
    assert check(policy) == 0
    assert check(policy, npm=(0, npm_report("info"))) == 0
    assert check(policy, python=(1, python_report(vulns=[{"id": "example-advisory"}]))) == 1


@pytest.mark.parametrize("severity", ["low", "moderate", "high", "critical"])
def test_npm_findings_block_even_when_cli_returns_zero(policy, severity):
    for code in (0, 1):
        assert check(policy, npm=(code, npm_report(severity))) == 1


@pytest.mark.parametrize("count", [None, 0, True, 3])
def test_frontend_audit_requires_development_coverage(policy, count):
    report = npm_report()
    report["metadata"]["dependencies"]["dev"] = count
    assert check(policy, npm=(0, report)) == 1


@pytest.mark.parametrize("source", ["python", "npm"])
def test_error_documents_and_nonzero_empty_scans_block_ci(policy, source):
    assert check(policy, **{source: (1, {"error": {"code": "ETIMEDOUT"}})}) == 1
    clean = python_report() if source == "python" else npm_report()
    assert check(policy, **{source: (1, clean)}) == 1
    assert check(policy, **{source: (0, {})}) == 1


def test_missing_wrong_version_and_skipped_pins_block_ci(policy):
    assert check(policy, python=(0, {"dependencies": []})) == 1
    assert check(policy, python=(0, python_report(version="0.9"))) == 1
    skipped = python_report()
    skipped["dependencies"][0]["skip_reason"] = "unresolved"
    assert check(policy, python=(0, skipped)) == 1


def test_inconsistent_npm_severities_block_ci(policy):
    partial = npm_report("moderate")
    partial["metadata"]["vulnerabilities"].update(moderate=0, high=1)
    assert check(policy, npm=(1, partial)) == 1
    assert check(policy, npm=(1, npm_report("unknown"))) == 1
