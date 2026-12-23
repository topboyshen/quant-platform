"""Check the signal timers, registered jobs and retired export entry points."""

from __future__ import annotations

from importlib.util import find_spec
from pathlib import Path

import pytest

from qp.jobs.registry import JOBS

pytestmark = pytest.mark.assets

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"
TIMERS = {
    "qp-signals-eod.timer": ("qp-job@signals.eod.service", "15:30"),
    "qp-signals-eod-retry.timer": ("qp-job@signals.eod_retry.service", "15:48"),
    "qp-signals-watchdog.timer": ("qp-job@signals.watchdog.service", "15:40"),
    "qp-signals-repair.timer": ("qp-job@signals.total_amount_repair.service", "15:47"),
    "qp-signals-outcomes.timer": ("qp-job@signals.outcomes.service", "16:10"),
    "qp-signals-chain-snapshot.timer": ("qp-job@signals.chain_snapshot.service", "15:55"),
    "qp-signals-acceptance.timer": ("qp-job@signals.acceptance.service", "17:50"),
}


def _read(name: str) -> str:
    return (DEPLOY / "systemd" / name).read_text(encoding="utf-8")


def test_job_timers_target_registered_signal_jobs():
    for name, (unit, clock) in TIMERS.items():
        text = _read(name)
        assert f"Unit={unit}" in text, name
        assert clock in text, name
        assert "Asia/Shanghai" in text and "Persistent=false" in text, name
        job = unit.split("@", 1)[1].removesuffix(".service")
        assert job in JOBS and job.startswith("signals."), job


def test_digest_timer_is_removed():
    # 2026-11-13: the report/auto-generation chain was deleted. The digest job
    # remains registered for manual runs, but no timer may schedule it.
    assert not (DEPLOY / "systemd" / "qp-signals-digest.timer").exists()
    assert "signals.execution_digest" in JOBS
    for name in TIMERS:
        assert "OnCalendar=Mon..Fri *-*-*" in _read(name), name


def test_retired_signal_export_is_unavailable():
    assert not list((DEPLOY / "systemd").glob("qp-signals-export*"))
    assert find_spec("qp.collect.signals") is None


def test_retired_signal_comparison_command_is_unavailable():
    from qp.cli import main

    with pytest.raises(SystemExit) as exit_info:
        main(["shadow", "compare", "--help"])
    assert exit_info.value.code == 2


def test_signal_timers_do_not_replay_missed_runs():
    for name in TIMERS:
        text = _read(name)
        assert "Persistent=true" not in text, name


def test_runbook_keeps_the_m3_gate_and_rollback():
    text = (DEPLOY / "M4-SHADOW-RUNBOOK.md").read_text(encoding="utf-8")
    assert "M3 影子验收 PASS" in text
    assert "signals.eod_retry" in text and "15:48" in text
    assert "回滚" in text and "delivery_attempt" in text
    # The runbook must never embed a secret value placeholder that implies one is committed.
    assert "openssl rand -hex 32" in text
