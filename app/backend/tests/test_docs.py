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
    documented: dict[str, list[str]] = {}
    for line in architecture.splitlines():
        if line.startswith("|") and (match := re.search(r"`(qp-[\w-]+\.timer)`", line)):
            times = line.split("|")[1].strip().split(" / ")
            documented.setdefault(match[1], []).extend(times)

    # Protect the key handoffs even if a row or an entire timer disappears.
    assert documented["qp-signals-eod.timer"] == ["15:30"]
    assert documented["qp-signals-chain-snapshot.timer"] == ["15:55"]
    assert documented["qp-etf-score-daily.timer"] == ["16:45", "17:15"]
    assert documented["qp-research-etf-score.timer"] == ["16:55", "17:25"]
    assert documented["qp-research-etf-shadow.timer"] == ["17:40"]
    assert documented["qp-signals-acceptance.timer"] == ["17:50"]

    for timer, times in documented.items():
        if timer in {"qp-unraid-publish.timer", "qp-etf-score-daily.timer"}:
            continue  # Host-managed, outside the application release.
        definition = (root() / "app/deploy/systemd" / timer).read_text(encoding="utf-8")
        slots = re.findall(r"^OnCalendar=.*? (\d\d:\d\d):00 Asia/Shanghai$", definition, re.M)
        assert sorted(times) == sorted(slots), timer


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
    "app/deploy/RELEASE-SCOPE.md",
    "app/deploy/M7-FRONTEND-RUNBOOK.md",
    "app/deploy/ETF-510050-RECOVERY-2026-12-03.md",
    "app/deploy/ETF-CORPORATE-ACTION-REHEARSAL-2026-12-06.md",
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
    "docs/history/changes-2026-12-25-to-12-31.md",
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


def test_imported_documentation_uses_shared_images():
    directory = root() / "execution/quantdinger"
    shared = root() / "signals/trading-radar/QuantDinger/docs/screenshots"
    guides = [directory / "README.md", *(directory / "docs").glob("README_*.md")]
    guides.extend((directory / "docs").glob("NOTIFICATION_TELEGRAM_CONFIG_*.md"))
    for guide in guides:
        images = re.findall(r'<img\s+src="([^"]*screenshots/[^"]+)"', guide.read_text(encoding="utf-8"))
        assert images, guide
        for image in images:
            target = (guide.parent / image).resolve()
            assert target.parent == shared and target.is_file(), image


def test_root_ignore_rules_cover_generated_files_and_allow_sources(tmp_path):
    # Check only the repository rules, without requiring a Git checkout or
    # inheriting a developer's global ignore file.
    (tmp_path / ".gitignore").write_bytes((root() / ".gitignore").read_bytes())
    env = {"PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, env=env, check=True)
    ignored = {
        "trend-expenses.csv",
        "trend-roster.json",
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
        "app/frontend/src/views/research/reportPages.json",
    }
    for name in (
        "trend",
        "industry",
        "leaders",
        "persistence",
        "rotation",
        "restart",
        "precursor",
        "relay",
        "horizon",
        "capture",
        "rebound",
        "patience",
        "competition",
    ):
        ignored.update(
            {
                f".ashare-{name}/private-input/day.csv",
                f"{name}-bundle.json.gz",
                f"{name}.json.gz",
                f"ashare-{name}.html",
                f"{name}-study-local/forecasts.csv",
                f"{name}-study-local.zip",
                f"{name}-study-local.zip.sha256",
            }
        )
        tracked.update(
            {
                f"app/frontend/src/views/research/{name}.ts",
                f"app/backend/qp/research/{name}/study.py",
                f"research/{name.upper()}-GUIDE.md",
            }
        )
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
