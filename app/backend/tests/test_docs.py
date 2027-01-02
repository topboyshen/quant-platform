"""Top-level documentation guard: the map and the retirement plan stay linked."""

from __future__ import annotations

import json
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
    assert documented["qp-market-read.timer"] == ["06:45", "17:00", "23:25"]
    assert documented["qp-market-health.timer"] == ["07:05", "17:20", "23:50"]
    assert documented["qp-signals-eod.timer"] == ["15:30"]
    assert documented["qp-signals-chain-snapshot.timer"] == ["15:55"]
    assert documented["qp-etf-score-daily.timer"] == ["16:45", "17:15"]
    assert documented["qp-research-etf-score.timer"] == ["16:55", "17:25"]
    assert documented["qp-research-etf-shadow.timer"] == ["17:40"]
    assert documented["qp-signals-acceptance.timer"] == ["17:50"]

    units = root() / "app/deploy/systemd"
    host = {"qp-unraid-publish.timer", "qp-research-weekly-publish.timer", "qp-etf-score-daily.timer"}
    # Recurring schedules use ranges and intervals. Link their definitions directly.
    linked = {path.name for path, _ in _local_links(root() / "ARCHITECTURE.md") if path.parent == units}
    packaged = {path.name for path in units.glob("*.timer")}
    assert host <= documented.keys()
    assert not (packaged - documented.keys() - linked)
    for timer, times in documented.items():
        if timer in host:
            continue
        definition = (units / timer).read_text(encoding="utf-8")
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
STAGES = (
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
)

GUIDES = (
    "README.md",
    "README.zh-CN.md",
    "ARCHITECTURE.md",
    "app/README.md",
    "app/deploy/README.md",
    "app/deploy/RELEASE-SCOPE.md",
    "app/deploy/RESEARCH-LIBRARY.md",
    "app/deploy/QLIB-RELEASE-DECISION-2027-01-01.md",
    "app/deploy/M7-FRONTEND-RUNBOOK.md",
    "app/deploy/ETF-510050-RECOVERY-2026-12-03.md",
    "app/deploy/ETF-CORPORATE-ACTION-REHEARSAL-2026-12-06.md",
    "research/README.md",
    "research/PERSONAL-ACCOUNT.md",
    "research/RETURN-SOURCES.md",
    "research/RETURN-SOURCES-GUIDE.md",
    "research/FULL-COST.md",
    "research/FULL-COST-GUIDE.md",
    "research/ATTRIBUTION.md",
    *(f"research/{stage.upper()}{suffix}.md" for stage in STAGES for suffix in ("", "-GUIDE")),
    "research/etf_capture/README.md",
    "research/etf_capture/PROTOCOL.md",
    "research/etf_capture/NOTES.md",
    "research/etf_seats/README.md",
    "research/etf_drivers/README.md",
    "research/etf_drivers/PROTOCOL.md",
    "research/etf_durability/README.md",
    "research/etf_durability/PROTOCOL.md",
    "research/etf_seats/PROTOCOL.md",
    "docs/imports.md",
    "docs/history/releases-2026-11-24-to-12-25.md",
    "docs/history/changes-2026-12-25-to-12-31.md",
    "docs/history/changes-2027-01-01-to-01-02.md",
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


def test_research_stage_links_follow_the_web_directory():
    pages = root() / "app/frontend/src/views/research/reportPages.json"
    studies = json.loads(pages.read_text(encoding="utf-8"))["studies"]
    assert tuple(studies) == STAGES
    index = (root() / "research/README.md").read_text(encoding="utf-8")
    rows = [line for line in index.splitlines() if re.match(r"^\| \d{2} \|", line)]
    assert len(rows) == len(studies)
    for number, (stage, row) in enumerate(zip(studies, rows, strict=True), start=1):
        assert row.startswith(f"| {number:02d} |")
        assert f"[{studies[stage]['label']}]({stage.upper()}.md)" in row
        assert f"({stage.upper()}-GUIDE.md)" in row


def test_project_history_is_linked_and_checked():
    directory = root() / "docs/history"
    linked = {path for path, _ in _local_links(root() / "README.zh-CN.md")}
    for path in directory.glob("*.md"):
        assert path in linked
        assert path.relative_to(root()).as_posix() in GUIDES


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
    for relative in (".gitignore", "signals/signal-bus/.gitignore"):
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((root() / relative).read_bytes())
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
        "project-20270102-1354/checks/account.json",
        "Quant-Platform-研究资料-20270102.zip",
        "项目总览.html",
        "项目总览.pdf",
        "signals/signal-bus/docs/private-note.md",
        "signals/signal-bus/docs/receipts.json",
        "recovery-and-exits-20270102/study/allocation.json",
        "etf-capture-20270102/inputs/recent.base.ledger.csv",
        "etf-seats-20270102/replay/base.standard.wait.tickets.csv",
        "etf-profit-20270102-1819/replay/base.standard.d12.trades.csv",
        "etf-durability-20270102-1918/output/summary.csv",
        "preview-reports/competition.pdf",
        "inputs/recent.etf30.daily.csv",
        "inputs/allocation.json",
        "prior/drivers.json",
        "prior/base.standard.d00.legs.csv",
        "prior/etf21.both.d12.daily.csv",
        "replay/base.standard.fixed.legs.csv",
        "library.json",
        "allocation.json",
        "etf.json",
        "seats.json",
        "drivers.json",
        "durability.json",
        "ETF收益拆解.html",
        "ETF收益拆解-192组历史模拟.csv",
        "ETF收益持续性.html",
        "ETF收益持续性-全部历史情景.csv",
        "ETF收益持续性复算包.zip",
        "ETF收益持续性复算包.zip.sha256",
        "ETF席位竞争与换仓复算包.zip",
        "ETF大行情与利润回吐复算包.zip.sha256",
        "30万元组合结果.html",
        "30万元组合对照与退出试算.xlsx",
        "ETF大行情与利润回吐.html",
        "ETF席位竞争与换仓.html",
    }
    tracked = {
        "app/deploy/qp.env.example",
        "signals/signal-bus/docs/RUN_TESTS.md",
        "web/workbench/index.html",
        "app/frontend/src/main.ts",
        "app/frontend/src/views/research/reportPages.json",
        "app/frontend/src/views/research/SeatStudy.vue",
        "app/frontend/src/views/research/DurabilityStudy.vue",
        "app/deploy/tests/fixtures/seats.json",
        "app/deploy/tests/fixtures/drivers.json",
        "app/deploy/tests/fixtures/durability.json",
        "research/etf_drivers/orders.py",
        "research/etf_durability/study.py",
        "research/etf_durability/README.md",
        "app/deploy/tests/fixtures/replay/ledger.csv",
        "research/etf_capture/engine.py",
        "research/etf_seats/PROTOCOL.md",
    }
    for name in STAGES:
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
        ["git", "-c", "core.excludesFile=/dev/null", "check-ignore", "--no-index", "--stdin", "-z"],
        cwd=tmp_path,
        env=env,
        input="\0".join(sorted(ignored | tracked)) + "\0",
        text=True,
        capture_output=True,
        check=True,
    )
    assert set(result.stdout.removesuffix("\0").split("\0")) == ignored
