"""M6 report module: timers removed on 2026-11-13, jobs stay manual-only."""

from __future__ import annotations

from pathlib import Path

import pytest

from qp.jobs.registry import JOBS

pytestmark = pytest.mark.assets

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


def test_report_timers_are_removed_from_repo():
    assert not list((DEPLOY / "systemd").glob("qp-reports-*.timer"))


def test_only_manual_archive_jobs_are_registered():
    assert {name for name in JOBS if name.startswith("reports.")} == {
        "reports.import_daily",
        "reports.import_research_digest",
        "reports.import_execution_digest",
        "reports.import_morning_chain",
        "reports.shadow_deliver",
        "reports.compare",
    }


def test_runbook_documents_removed_timers_and_manual_operation():
    text = (DEPLOY / "M6-SHADOW-RUNBOOK.md").read_text(encoding="utf-8")
    assert "setfacl" in text and "daily-research-summary" in text
    assert "S1" in text and "S8" in text
    assert "回滚" in text and "qp reports compare" in text
    assert "真实 Telegram" in text
    assert "QP_LEGACY_DAILY_DIR" in text
    assert "已删除" in text and "手工" in text


def test_env_example_lists_m6_keys():
    text = (DEPLOY / "qp.env.example").read_text(encoding="utf-8")
    for key in (
        "QP_LEGACY_DAILY_DIR",
        "QP_RESEARCH_DIGEST_JSON",
        "QP_REPORTS_REPORT_DIR",
    ):
        assert f"{key}=" in text, key
    assert "QP_HERMES_" not in text
