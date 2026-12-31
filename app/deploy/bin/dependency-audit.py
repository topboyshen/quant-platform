#!/usr/bin/env python3
"""Enforce the dependency-audit policy.

Policy:
- every Python advisory is blocking unless an unexpired exception matches it;
- npm advisories rated low or higher block both production and development
  dependencies unless an unexpired exception matches the package.

The exception file is ``app/backend/dependency-exceptions.json``.  An exception
must carry ``id`` (advisory id or npm package), optional ``package``, ``expires``
(YYYY-MM-DD) and ``reason``.  An expired exception is itself a blocking failure.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / "app" / "backend"
FRONTEND = ROOT / "app" / "frontend"
EXCEPTIONS = BACKEND / "dependency-exceptions.json"


def _load_exceptions() -> list[dict[str, Any]]:
    if not EXCEPTIONS.is_file():
        return []
    data = json.loads(EXCEPTIONS.read_text(encoding="utf-8"))
    return list(data.get("exceptions") or [])


def _active_exception(
    entries: list[dict[str, Any]], *, advisory: str, package: str
) -> str | None:
    today = dt.date.today()
    for entry in entries:
        ids = {str(entry.get("id") or ""), str(entry.get("package") or "")}
        if advisory not in ids and package not in ids:
            continue
        try:
            expires = dt.date.fromisoformat(str(entry.get("expires") or ""))
        except ValueError:
            return f"exception {advisory}/{package} has invalid expiry"
        if expires < today:
            return f"exception {advisory}/{package} expired {expires.isoformat()}"
        return None
    return None


def _run(cmd: list[str], cwd: Path | None = None) -> tuple[int, str]:
    proc = subprocess.run(
        cmd, check=False, cwd=str(cwd) if cwd else None, capture_output=True, text=True
    )
    return proc.returncode, proc.stdout


def _json_after_prefix(text: str) -> dict[str, Any] | None:
    """npm may print a banner before JSON; find the first JSON object."""
    start = text.find("{")
    if start < 0:
        return None
    try:
        report = json.loads(text[start:])
    except json.JSONDecodeError:
        return None
    return report if isinstance(report, dict) and "error" not in report else None


def _complete_python_report(audit: dict, code: int, lock: Path) -> bool:
    """Require every locked package and version, including clean results."""
    deps = audit.get("dependencies")
    if code not in (0, 1) or not isinstance(deps, list) or not deps:
        return False

    def pin(name: str, version: str) -> str:
        return re.sub(r"[-_.]+", "-", name.lower()) + "==" + version

    expected = set()
    for line in lock.read_text(encoding="utf-8").splitlines():
        item = line.split("#", 1)[0].strip()
        if item:
            name, separator, version = item.partition("==")
            if not separator or not name.strip() or not version.strip():
                return False
            expected.add(pin(name.strip(), version.strip()))
    checked = set()
    for dep in deps:
        if (
            not isinstance(dep, dict)
            or "skip_reason" in dep
            or not isinstance(dep.get("vulns"), list)
        ):
            return False
        if not isinstance(dep.get("name"), str) or not isinstance(
            dep.get("version"), str
        ):
            return False
        if any(not isinstance(v, dict) or not v.get("id") for v in dep["vulns"]):
            return False
        checked.add(pin(dep["name"], dep["version"]))
    return (
        bool(expected)
        and expected <= checked
        and (code == 0 or any(d["vulns"] for d in deps))
    )


def _complete_npm_report(audit: dict, code: int) -> bool:
    """Reject API error documents and summaries that disagree with the findings."""
    issues = audit.get("vulnerabilities")
    metadata = audit.get("metadata")
    if (
        code not in (0, 1)
        or not isinstance(issues, dict)
        or not isinstance(metadata, dict)
    ):
        return False
    counts = metadata.get("vulnerabilities")
    deps = metadata.get("dependencies")
    if (
        not isinstance(counts, dict)
        or not isinstance(deps, dict)
        or type(deps.get("total")) is not int
        or deps["total"] <= 0
        or type(deps.get("dev")) is not int
        or not 0 < deps["dev"] <= deps["total"]
    ):
        return False
    levels = ("info", "low", "moderate", "high", "critical")
    if any(
        not isinstance(issue, dict) or issue.get("severity") not in levels
        for issue in issues.values()
    ):
        return False
    found = Counter(issue["severity"] for issue in issues.values())
    return (
        (code == 0 or bool(issues))
        and all(type(counts.get(level)) is int for level in (*levels, "total"))
        and counts["total"] == len(issues)
        and all(counts.get(level) == found[level] for level in levels)
    )


def main() -> int:
    entries = _load_exceptions()
    blocked: list[str] = []
    excepted: list[str] = []
    investigate: list[str] = []

    lock = BACKEND / "requirements.lock"
    code, raw = _run(
        [
            sys.executable,
            "-m",
            "pip_audit",
            "--strict",
            "-r",
            str(lock),
            "--format",
            "json",
        ]
    )
    audit = _json_after_prefix(raw)
    if audit is None or not _complete_python_report(audit, code, lock):
        blocked.append(
            f"pip-audit failed or did not cover all locked versions (exit {code})"
        )
    else:
        python_vulns = 0
        for dep in audit.get("dependencies", []):
            package = str(dep.get("name") or "")
            for vuln in dep.get("vulns", []):
                advisory = str(vuln.get("id") or "unknown")
                python_vulns += 1
                reason = _active_exception(entries, advisory=advisory, package=package)
                target = f"{package} {advisory}"
                if reason:
                    blocked.append(reason)
                elif any(
                    advisory
                    in {str(entry.get("id") or ""), str(entry.get("package") or "")}
                    or package
                    in {str(entry.get("id") or ""), str(entry.get("package") or "")}
                    for entry in entries
                ):
                    excepted.append(target)
                else:
                    blocked.append(target)
        print(
            f"python: dependencies={len(audit.get('dependencies', []))} advisories={python_vulns}"
        )

    code, raw = _run(
        ["npm", "audit", "--include=dev", "--audit-level=low", "--json"], cwd=FRONTEND
    )
    npm = _json_after_prefix(raw)
    if npm is None or not _complete_npm_report(npm, code):
        blocked.append(
            f"npm audit failed or returned an incomplete report (exit {code})"
        )
    else:
        vulnerabilities = npm.get("vulnerabilities") or {}
        for package, item in vulnerabilities.items():
            severity = str(item.get("severity") or "")
            if severity == "info":
                investigate.append(f"{package} ({severity})")
                continue
            reason = _active_exception(entries, advisory=package, package=package)
            target = f"{package} ({severity})"
            if reason:
                blocked.append(reason)
            elif any(
                package in {str(entry.get("id") or ""), str(entry.get("package") or "")}
                for entry in entries
            ):
                excepted.append(target)
            else:
                blocked.append(target)
        counts = npm["metadata"]["vulnerabilities"]
        levels = ("low", "moderate", "high", "critical")
        print("npm:", *(f"{level}={counts[level]}" for level in levels))

    if excepted:
        print("excepted (time-boxed):")
        for item in excepted:
            print(f"  - {item}")
    if investigate:
        print("investigate (non-blocking):")
        for item in investigate:
            print(f"  - {item}")
    if blocked:
        print("BLOCKED:")
        for item in blocked:
            print(f"  - {item}")
        return 1
    print("dependency audit: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
