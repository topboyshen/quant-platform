"""Top-level documentation guard: the map and the retirement plan stay linked."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

pytestmark = pytest.mark.assets


def root() -> Path:
    return Path(__file__).resolve().parents[3]


def test_architecture_and_roadmap_are_linked():
    readme = (root() / "README.md").read_text(encoding="utf-8")
    assert "ARCHITECTURE.md" in readme
    assert "DECOMMISSION-ROADMAP.md" in readme
    assert "KNOWN-LIMITATIONS.md" in readme
    assert (root() / "ARCHITECTURE.md").is_file()
    assert (root() / "app/deploy/DECOMMISSION-ROADMAP.md").is_file()
    assert (root() / "app/deploy/EVIDENCE-MANIFEST.md").is_file()
    assert (root() / "app/deploy/M9-EXECUTION-CHECKLIST.md").is_file()
    assert (root() / "app/deploy/DEPLOY-LOCK.md").is_file()
    assert (root() / "app/deploy/KNOWN-LIMITATIONS.md").is_file()
    assert (root() / "app/deploy/bin/qp-release-venv").is_file()
    assert (root() / "archive/README.md").is_file()


def test_architecture_keeps_the_daily_chain():
    architecture = (root() / "ARCHITECTURE.md").read_text(encoding="utf-8")
    for marker in ("15:30", "15:55", "16:45", "16:55", "17:40"):
        assert marker in architecture, marker


def test_roadmap_keeps_the_four_phases():
    roadmap = (root() / "app/deploy/DECOMMISSION-ROADMAP.md").read_text(encoding="utf-8")
    for phase in ("Phase 1", "Phase 2", "Phase 3", "Phase 4"):
        assert phase in roadmap, phase
    assert "M9-EXECUTION-CHECKLIST.md" in roadmap
    assert "No prefix batches" in roadmap


def test_known_limitations_records_eastmoney():
    limitations = (root() / "app/deploy/KNOWN-LIMITATIONS.md").read_text(encoding="utf-8")
    assert "KL-001" in limitations
    assert "Eastmoney" in limitations
    assert "accepted" in limitations


def test_m9_archive_does_not_hide_failures():
    runbook = (root() / "app/deploy/M9-DECOMMISSION-RUNBOOK.md").read_text(encoding="utf-8")
    assert "ARCHIVE_FAILED" in runbook
    assert "ARCHIVE_INCOMPLETE" in runbook
    assert "2>/dev/null || true" not in runbook
    assert "禁止按名称前缀批量停服" in runbook


# Limit link checks to maintained project guides. Imported READMEs and dated
# receipts may refer to their original checkouts or host-only evidence.
GUIDES = (
    "README.md",
    "README.zh-CN.md",
    "ARCHITECTURE.md",
    "app/README.md",
    "app/deploy/README.md",
    "research/README.md",
    "research/PERSONAL-ACCOUNT.md",
    "research/RETURN-SOURCES.md",
    "research/RETURN-SOURCES-GUIDE.md",
    "research/FULL-COST.md",
    "research/FULL-COST-GUIDE.md",
    "research/TREND.md",
    "research/TREND-GUIDE.md",
    "research/INDUSTRY.md",
    "research/INDUSTRY-GUIDE.md",
    "research/LEADERS.md",
    "research/LEADERS-GUIDE.md",
    "research/PERSISTENCE.md",
    "research/PERSISTENCE-GUIDE.md",
    "research/ROTATION.md",
    "research/ROTATION-GUIDE.md",
    "research/RESTART.md",
    "research/RESTART-GUIDE.md",
    "research/PRECURSOR.md",
    "research/PRECURSOR-GUIDE.md",
    "research/RELAY.md",
    "research/RELAY-GUIDE.md",
    "research/HORIZON.md",
    "research/HORIZON-GUIDE.md",
    "research/CAPTURE.md",
    "research/CAPTURE-GUIDE.md",
    "research/REBOUND.md",
    "research/REBOUND-GUIDE.md",
    "research/PATIENCE.md",
    "research/PATIENCE-GUIDE.md",
    "research/COMPETITION.md",
    "research/COMPETITION-GUIDE.md",
    "docs/imports.md",
    "docs/history/releases-2026-11-24-to-12-25.md",
)


def _local_links(guide: Path):
    """Resolve the inline links used in the guides, ignoring examples in fenced blocks."""
    text = re.sub(r"^```.*?^```[ \t]*$", "", guide.read_text(encoding="utf-8"), flags=re.M | re.S)
    for href in re.findall(r"\]\(([^\s)]+)\)", text):
        link = urlsplit(href)
        if link.scheme or link.netloc:
            continue
        target = (guide.parent / unquote(link.path)).resolve() if link.path else guide
        yield target, unquote(link.fragment)


@pytest.mark.parametrize("guide", GUIDES)
def test_project_guide_links(guide):
    for path, anchor in _local_links(root() / guide):
        assert path.is_relative_to(root()) and path.exists(), f"{guide} points to {path}"
        if anchor and path.suffix == ".md":
            # These guides use simple, unique ATX headings for cross-links.
            headings = re.findall(r"^#{1,6} (.+)$", path.read_text(encoding="utf-8"), flags=re.M)
            slugs = {re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-") for title in headings}
            assert anchor in slugs, f"{guide} points to missing heading {path}#{anchor}"


def test_deploy_index_covers_runbooks_and_receipts():
    directory = root() / "app/deploy"
    index = directory / "README.md"
    linked = {path for path, _ in _local_links(index)}
    assert not (set(directory.glob("*.md")) - {index} - linked)


def test_research_index_covers_documented_projects():
    directory = root() / "research"
    projects = {doc.parent for doc in directory.glob("*/*.md")}
    linked = {path.parent for path, _ in _local_links(directory / "README.md")}
    assert not (projects - linked)


def test_root_ignore_rules_cover_generated_files_and_allow_sources(tmp_path):
    # Check only the repository rules, without requiring a Git checkout or
    # inheriting a developer's global ignore file.
    (tmp_path / ".gitignore").write_bytes((root() / ".gitignore").read_bytes())
    env = {"PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, env=env, check=True)
    ignored = {
        ".ashare-trend/results/daily.csv",
        "trend-bundle.json.gz",
        "trend.json.gz",
        "trend-expenses.csv",
        "trend-roster.json",
        "ashare-trend.html",
        ".ashare-industry/private-input/quotes.bin",
        "industry-sample.json.gz",
        "industry.json.gz",
        "ashare-industry.html",
        "industry-study-local/coverage.csv",
        "industry-study-local.zip",
        ".ashare-leaders/private-input/market.bin",
        "leaders-example.json.gz",
        "leaders.json.gz",
        "ashare-leaders.html",
        "leaders-study-local/trades.csv",
        "leaders-study-local.zip",
        "leaders-study-local.zip.sha256",
        ".ashare-persistence/parent/leaders.json.gz",
        "persistence-example.json.gz",
        "persistence.json.gz",
        "ashare-persistence.html",
        "persistence-study-local/forecasts.csv",
        "persistence-study-local.zip",
        "persistence-study-local.zip.sha256",
        ".ashare-rotation/persistence/persistence.json.gz",
        "rotation-example.json.gz",
        "rotation.json.gz",
        "ashare-rotation.html",
        "rotation-study-local/forecasts.csv",
        "rotation-study-local.zip",
        "rotation-study-local.zip.sha256",
        ".ashare-restart/rotation/rotation.json.gz",
        "restart-example.json.gz",
        "restart.json.gz",
        "ashare-restart.html",
        "restart-study-local/forecasts.csv",
        "restart-study-local.zip",
        "restart-study-local.zip.sha256",
        ".ashare-precursor/restart/restart.json.gz",
        "precursor-example.json.gz",
        "precursor.json.gz",
        "ashare-precursor.html",
        "precursor-study-local/forecasts.csv",
        "precursor-study-local.zip",
        "precursor-study-local.zip.sha256",
        "web/workbench/.env",
        "web/workbench/private.key",
        "web/workbench/example.db",
        "app/backend/local.env",
        "app/backend/backup.dump",
        "app/backend/build/lib/qp/__init__.py",
        "app/backend/.coverage.test",
        "app/frontend/dist/index.html",
        "app/frontend/test-results/screen.png",
        ".return-sources/records/day.json",
        "sources-example.json.gz",
        "sources.json.gz",
        "return-sources-test.html",
        ".full-cost/review.csv",
        "costs-test.json.gz",
        "costs.json.gz",
        "full-cost-expenses.csv",
        "full-cost-actions.json",
        "full-cost-report.html",
        "observer-example.json",
    }
    tracked = {
        "app/deploy/qp.env.example",
        "web/workbench/index.html",
        "app/frontend/src/main.ts",
        "app/frontend/src/views/research/persistence.ts",
        "app/backend/qp/research/persistence/study.py",
        "app/frontend/src/views/research/rotation.ts",
        "app/backend/qp/research/rotation/study.py",
        "app/frontend/src/views/research/restart.ts",
        "app/backend/qp/research/restart/study.py",
        "app/frontend/src/views/research/precursor.ts",
        "app/backend/qp/research/precursor/study.py",
    }
    result = subprocess.run(
        ["git", "-c", "core.excludesFile=/dev/null", "check-ignore", "--no-index", "--stdin"],
        cwd=tmp_path,
        env=env,
        input="\n".join(sorted(ignored | tracked)) + "\n",
        text=True,
        capture_output=True,
        check=True,
    )
    assert set(result.stdout.splitlines()) == ignored
