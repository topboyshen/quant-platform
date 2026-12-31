"""M7.6 frontend package: router coverage, shared state usage, runbook."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.assets

APP = Path(__file__).resolve().parents[2]
FRONTEND = APP / "frontend"
DEPLOY = APP / "deploy"


def test_router_covers_all_nav_sections():
    src = FRONTEND / "src"
    router = (src / "router.ts").read_text(encoding="utf-8")
    nav = (src / "navigation.ts").read_text(encoding="utf-8")
    directory = (src / "views" / "Directory.vue").read_text(encoding="utf-8")
    primary = nav.split("export const mainLinks = [", 1)[1].split("]", 1)[0]
    assert re.findall(r"name: '([^']+)', label: '([^']+)'", primary) == [
        ("research-decision", "交易决策"),
        ("research-ledger", "模拟账户"),
        ("research-results", "研究"),
        ("more", "更多"),
    ]
    assert "Placeholder" not in router
    for route in ("overview", "more", "research", "signals", "reports", "settings", "market", "ops"):
        assert f"path: '{route}'" in router, route
    for group in ("market", "signals", "reports", "ops"):
        assert f"tools.{group}" in directory and f"section: '{group}'" in router
    for route in ("overview", "settings"):
        assert f"name: '{route}'" in directory


def test_all_data_pages_use_shared_async_state():
    views = list((FRONTEND / "src" / "views").rglob("*.vue"))
    users = [p for p in views if "AsyncState" in p.read_text(encoding="utf-8")]
    assert len(users) >= 12, [p.name for p in views if "AsyncState" in p.read_text(encoding="utf-8")]


def test_build_script_typechecks():
    package = (FRONTEND / "package.json").read_text(encoding="utf-8")
    assert "vue-tsc --noEmit" in package and "vite build" in package


def test_runbook_documents_build_release_and_rollback():
    text = (DEPLOY / "M7-FRONTEND-RUNBOOK.md").read_text(encoding="utf-8")
    assert "npm ci" in text and "npm run build" in text
    assert "/opt/qp/current/frontend" in text
    assert "逐页验收" in text and "回滚" in text
    assert "node_modules" in text and "sourcemap" in text
    assert "/next/settings" in text
    for page in ("overview", "more", "research/decision", "research/ledger", "research/results"):
        assert f"`/next/{page}`" in text


def test_layout_keeps_primary_navigation_visible_on_narrow_screens():
    text = (FRONTEND / "src" / "views" / "Layout.vue").read_text(encoding="utf-8")
    assert 'aria-label="主导航"' in text and 'v-for="link in mainLinks"' in text
    mobile = re.search(r"@media\s*\(max-width:\s*\d+px\)(.*)", text, re.S)
    assert mobile
    nav = re.search(r"\.nav\s*\{([^}]+)\}", mobile[1])
    assert nav and re.search(r"display:\s*grid", nav[1])
    assert "grid-template-columns" in nav[1]


def test_mobile_styles_keep_tables_scrollable():
    css = (FRONTEND / "src" / "styles.css").read_text(encoding="utf-8")
    assert "@media (max-width: 860px)" in css
    assert "n-data-table-base-table-body" in css and "overflow-x: auto" in css
    assert "n-data-table-table" in css and "min-width" in css
    assert "white-space: nowrap" in css
    assert ".n-drawer" in css and "max-width: 100vw" in css
    main = (FRONTEND / "src" / "main.ts").read_text(encoding="utf-8")
    assert "styles.css" in main


def test_restore_drill_is_guarded_and_self_verifying():
    path = DEPLOY / "bin" / "qp-restore-drill"
    assert path.exists() and os.access(path, os.X_OK)
    script = path.read_text(encoding="utf-8")
    assert "refusing: scratch db == live db" in script
    assert "--exit-on-error" in script and "--no-owner" in script
    assert "drop database if exists $DB" in script
    assert "db upgrade" in script and "signals acceptance" in script
    assert "drop database $DB" in script


def test_restore_drill_runs_quarterly_as_root():
    service = (DEPLOY / "systemd" / "qp-restore-drill.service").read_text(encoding="utf-8")
    assert "User=root" in service
    assert "/usr/local/sbin/qp-restore-drill" in service
    assert "/var/lib/qp/restore-drills" in service
    timer = (DEPLOY / "systemd" / "qp-restore-drill.timer").read_text(encoding="utf-8")
    assert "*-01,04,07,10-01 04:30:00" in timer
    assert "Persistent=true" in timer and "qp-restore-drill.service" in timer


def test_daily_backup_timer_runs_only_the_local_job():
    timer = (DEPLOY / "systemd" / "qp-backup.timer").read_text(encoding="utf-8")
    assert "OnCalendar=*-*-* 03:50:00 Asia/Shanghai" in timer
    assert [line for line in timer.splitlines() if line.startswith("Unit=")] == ["Unit=qp-job@ops.backup.service"]


def test_retired_backup_sender_is_absent_from_release_assets():
    for directory in (DEPLOY / "bin", DEPLOY / "systemd"):
        assert not list(directory.glob("qp-offsite-push*"))
    for unit in (DEPLOY / "systemd").glob("qp-*"):
        if unit.is_file():
            assert "qp-offsite-push" not in unit.read_text(encoding="utf-8"), unit.name


def test_release_prune_keeps_current_and_newest():
    script = (DEPLOY / "bin" / "qp-release-prune").read_text(encoding="utf-8")
    assert "QP_RELEASE_KEEP" in script and "--dry-run" in script
    assert "readlink -f /opt/qp/current" in script
    assert '"$name" = "$current_name"' in script
    assert "sort -V" in script
    service = (DEPLOY / "systemd" / "qp-release-prune.service").read_text(encoding="utf-8")
    assert "QP_RELEASE_KEEP=5" in service and "/usr/local/sbin/qp-release-prune" in service
    timer = (DEPLOY / "systemd" / "qp-release-prune.timer").read_text(encoding="utf-8")
    assert "04:10" in timer and "Persistent=false" in timer and "Asia/Shanghai" in timer
