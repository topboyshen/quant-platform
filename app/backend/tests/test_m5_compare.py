"""M5.6 research comparator pass/fail/blocked behaviour."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session

from qp.cli import main
from qp.jobs.alert_rules import _evaluate_research_job
from qp.models.base import Base
from qp.models.notify import DeliveryAttempt, Outbox
from qp.models.ops import JobRun
from qp.models.research import Forecast, LlmCall
from qp.research.compare import _approved_ops_alert, compare_research, write_report
from qp.research.importer import (
    import_ai,
    import_backtests,
    import_ledger,
    import_phase2,
    import_projects,
)

NOW = dt.datetime(2026, 11, 13, 9, 0, tzinfo=dt.UTC)
BATCH = str(uuid.uuid4())
FORECAST = str(uuid.uuid4())
CHECK_IDS = {"R1", "R2", "R2P", "R3", "R5", "R6", "R7", "R8", "R9", "R10"}


class StubReader:
    def __init__(self, tables: dict[str, list[dict]]):
        self.tables = tables

    def fetch(self, name: str) -> list[dict]:
        return [dict(r) for r in self.tables[name]]

    def count(self, name: str) -> int:
        return len(self.tables[name])

    def close(self) -> None:
        pass

    def read_only(self) -> bool:
        return True

    def scalar(self, sql: str):
        s = sql.lower()
        if "qd_backtest_equity_points" in s:
            return sum(float(r.get("point_value") or 0) for r in self.tables["qd_backtest_equity_points"])
        if "qd_backtest_trades" in s:
            return sum(float(r.get("profit") or 0) for r in self.tables["qd_backtest_trades"])
        if "ai_chat_messages" in s:
            return len({r.get("session_id") for r in self.tables["ai_chat_messages"]})
        if "qd_research_projects" in s:
            return sum(int(r.get("revision") or 0) for r in self.tables["qd_research_projects"])
        raise AssertionError(f"unexpected scalar sql: {sql}")


def source_tables() -> dict[str, list[dict]]:
    return {
        "forecast_protocol": [{"protocol_id": str(uuid.uuid4()), "status": "ACTIVE"}],
        "forecast_batch": [{"batch_id": BATCH, "batch_status": "SEALED"}],
        "forecast": [{"forecast_id": FORECAST, "batch_id": BATCH, "status": "SEALED", "target_key": "600104.SH"}],
        "outcome_observation": [
            {"outcome_id": str(uuid.uuid4()), "forecast_id": FORECAST, "outcome_status": "APPROVED"}
        ],
        "source_record": [{"source_id": str(uuid.uuid4()), "source_type": "FILING"}],
        "audit_event": [{"audit_id": 1, "action": "SEAL"}],
        "calibration_snapshot": [{"calibration_snapshot_id": str(uuid.uuid4()), "metric_type": "BINARY"}],
        "model_artifact": [{"model_artifact_id": str(uuid.uuid4()), "source_system": "astock"}],
        "import_ledger": [{"import_id": str(uuid.uuid4()), "target_object_type": "forecast"}],
        "batch": [{"batch_id": "b1", "status": "SEALED"}],
        "source_snapshot": [{"snapshot_id": "s1", "batch_id": "b1"}],
        "exclusion": [{"exclusion_id": "e1", "batch_id": "b1"}],
        "protocol": [{"protocol_hash": "h" * 64, "protocol_json": '{"v": 1}'}],
        "run_state": [{"name": "state", "value": "ok"}],
        "audit": [{"event_id": "ev1", "payload_json": '{"a": 1}'}],
        "qd_backtest_runs": [{"run_id": 1, "status": "success"}],
        "qd_backtest_equity_points": [{"run_id": 1, "point_index": 0, "point_value": 100.0}],
        "qd_backtest_trades": [{"run_id": 1, "trade_index": 0, "profit": 5.0}],
        "qd_backtest_orders": [{"run_id": 1, "order_seq": 0}],
        "qd_backtest_fills": [{"run_id": 1, "fill_seq": 0}],
        "qd_backtest_account_points": [{"run_id": 1, "point_seq": 0}],
        "qd_analysis_tasks": [{"id": 1, "result_json": '{"a": 1}'}],
        "qd_analysis_memory": [
            {"id": 1, "reasons": "[]", "scores": "{}", "indicators_snapshot": "{}", "raw_result": "{}"}
        ],
        "ai_chat_sessions": [{"id": "s1"}],
        "ai_chat_messages": [{"id": 1, "session_id": "s1"}],
        "qd_research_projects": [{"id": 1, "revision": 2, "subject": "{}"}],
        "qd_research_branches": [{"id": 1, "project_id": 1}],
        "qd_research_admission": [{"id": 1}],
        "qd_research_admission_audit": [{"id": 1, "before": "{}", "after": "{}"}],
        "qd_research_drafts": [{"id": 1, "payload": "{}"}],
    }


def cleanup(engine) -> None:
    with Session(engine) as session:
        for table in reversed(Base.metadata.sorted_tables):
            if table.schema == "research":
                session.execute(table.delete())
        session.execute(delete(Outbox))
        session.execute(delete(DeliveryAttempt))
        session.commit()


def seed(engine, reader: StubReader) -> None:
    import_ledger(engine, reader)
    import_phase2(engine, reader)
    import_backtests(engine, reader)
    import_ai(engine, reader)
    import_projects(engine, reader)


def test_compare_passes_when_mirror_matches(engine):
    cleanup(engine)
    try:
        reader = StubReader(source_tables())
        seed(engine, reader)
        with Session(engine) as session:
            result = compare_research(session, ledger=reader, phase2=reader, qd=reader)
        assert result["overall"] == "PASS", result
        checks = {c["id"]: c for c in result["checks"]}
        assert set(checks) == CHECK_IDS
        assert all(c["status"] == "PASS" for c in result["checks"]), result["checks"]
        assert result["counts"] == {"PASS": 10, "BLOCKED": 0, "FAIL": 0, "WARN": 0}
        assert checks["R3"]["details"]["trade_profit_sum"] == {"source": 5.0, "qp": 5.0}
        assert checks["R8"]["details"]["latest_imports"] == {
            "research_ledger": "succeeded",
            "phase2": "succeeded",
            "quantdinger": "succeeded",
            "quantdinger_ai": "succeeded",
            "quantdinger_projects": "succeeded",
        }
        assert checks["R9"]["details"]["tables_checked"] == len(reader.tables)
    finally:
        cleanup(engine)


def test_compare_fails_on_missing_forecast(engine):
    cleanup(engine)
    try:
        reader = StubReader(source_tables())
        seed(engine, reader)
        with Session(engine) as session:
            session.execute(delete(Forecast).where(Forecast.forecast_id == FORECAST))
            session.commit()
            result = compare_research(session, ledger=reader, phase2=reader, qd=reader)
        assert result["overall"] == "FAIL"
        r1 = next(c for c in result["checks"] if c["id"] == "R1")
        assert r1["status"] == "FAIL" and any("forecast" in d for d in r1["diffs"])
    finally:
        cleanup(engine)


def test_compare_is_blocked_without_sources(engine):
    cleanup(engine)
    try:
        with Session(engine) as session:
            result = compare_research(session)
        assert result["overall"] == "BLOCKED"
        assert {c["id"] for c in result["checks"]} == CHECK_IDS - {"R2P"}
        assert {c["id"] for c in result["checks"] if c["status"] == "BLOCKED"} == {"R1", "R2", "R3", "R5", "R6"}
    finally:
        cleanup(engine)


def test_compare_fails_on_live_notification(engine):
    cleanup(engine)
    try:
        reader = StubReader(source_tables())
        seed(engine, reader)
        with Session(engine) as session:
            session.add(
                Outbox(channel="telegram", recipient="ops", dedup_key="x-1", body="x", mode="live", status="pending")
            )
            session.commit()
            result = compare_research(session, ledger=reader, phase2=reader, qd=reader)
        r10 = next(c for c in result["checks"] if c["id"] == "R10")
        assert r10["status"] == "FAIL"
        assert result["overall"] == "FAIL"
        assert result["business_overall"] == "PASS"
        assert result["notification_overall"] == "FAIL"
    finally:
        cleanup(engine)


def test_compare_allows_approved_live_notification(engine):
    cleanup(engine)
    try:
        reader = StubReader(source_tables())
        seed(engine, reader)
        with Session(engine) as session:
            session.add(
                Outbox(
                    channel="telegram",
                    recipient="signals",
                    dedup_key="watchdog:2027-03-08:daily",
                    body="x",
                    mode="live",
                    status="sent",
                )
            )
            session.commit()
            result = compare_research(session, ledger=reader, phase2=reader, qd=reader)
        r10 = next(c for c in result["checks"] if c["id"] == "R10")
        assert r10["status"] == "PASS", r10
        assert r10["details"]["allowed_live"]
    finally:
        cleanup(engine)


def test_compare_fails_on_live_research_import(engine):
    cleanup(engine)
    try:
        reader = StubReader(source_tables())
        seed(engine, reader)
        with Session(engine) as session:
            source = JobRun(job_name="research.import_ledger", status="succeeded", trigger="test", result={})
            session.add(source)
            session.flush()
            session.add(
                Outbox(
                    channel="telegram",
                    recipient="signals",
                    dedup_key="watchdog:2027-03-08:daily",
                    body="x",
                    mode="live",
                    status="sent",
                    source_job_run_id=source.id,
                )
            )
            session.commit()
            result = compare_research(session, ledger=reader, phase2=reader, qd=reader)
            r10 = next(c for c in result["checks"] if c["id"] == "R10")
            assert r10["status"] == "FAIL"
            assert any("research.import_ledger" in item for item in r10["diffs"])
    finally:
        cleanup(engine)


PRODUCTION_OPS_ALERTS = [
    ("ops.healthcheck", "ops.rule:market_source_failure:20261206T10"),
    ("ops.healthcheck", "ops.rule:market_source_failure:20261206T11"),
    ("ops.healthcheck", "ops.rule:signal_no_allowed:2026-W49"),
    ("ops.healthcheck", "ops.rule:signal_outcomes_stale:2026-W49"),
    ("ops.inventory", "alert:egress:telegram_api:20261206T1730"),
    ("ops.inventory", "alert:egress:telegram_api:20261207T0910"),
    ("ops.healthcheck", "ops.rule:signal_no_allowed:2026-W50"),
    ("ops.healthcheck", "ops.rule:signal_outcomes_stale:2026-W50"),
]


def test_compare_allows_documented_ops_alerts(engine):
    cleanup(engine)
    try:
        reader = StubReader(source_tables())
        seed(engine, reader)
        with Session(engine) as session:
            runs = {
                name: JobRun(job_name=name, status="succeeded", trigger="timer", result={})
                for name in ("ops.healthcheck", "ops.inventory")
            }
            session.add_all(runs.values())
            session.flush()
            for name, key in PRODUCTION_OPS_ALERTS:
                session.add(
                    Outbox(
                        channel="telegram",
                        recipient="ops",
                        dedup_key=key,
                        body="x",
                        mode="live",
                        status="sent",
                        source_job_run_id=runs[name].id,
                    )
                )
            session.commit()
            result = compare_research(session, ledger=reader, phase2=reader, qd=reader)
        r10 = next(c for c in result["checks"] if c["id"] == "R10")
        assert r10["status"] == "PASS", r10
        assert sorted(r10["details"]["approved_ops_alerts"]) == sorted(key for _, key in PRODUCTION_OPS_ALERTS)
        assert r10["details"]["unexpected_live"] == []
        assert result["business_overall"] == result["notification_overall"] == "PASS"
    finally:
        cleanup(engine)


@pytest.mark.parametrize("task", ["research.freeze_daily", "research.dual_engine"])
def test_recovery_key_requires_exact_source_task_and_live_run_pair(task):
    key = f"ops.rule:job_recovered:{task}:runs-10-12-live"
    assert _approved_ops_alert("ops.healthcheck", key)
    for source in ("ops.inventory", "research.import_ledger", task, "signals.watchdog"):
        assert not _approved_ops_alert(source, key)
    for other in ("research.unknown", task + ".extra", "researchXdual_engine", "research.compare"):
        assert not _approved_ops_alert("ops.healthcheck", key.replace(task, other))
    assert not _approved_ops_alert("ops.healthcheck", key.replace("ops.rule:", "alert:"))
    for stamp in (
        "20261222T18",
        "runs-10-12-shadow",
        "runs-10-12-live:extra",
        "runs-10-12-live\n",
        "runs-0-12-live",
        "runs-01-12-live",
        "runs-10-１２-live",
        "runs-10-10-live",
        "runs-12-10-live",
        "runs-10-9223372036854775808-live",
    ):
        assert not _approved_ops_alert("ops.healthcheck", key.replace("runs-10-12-live", stamp))


def test_compare_replays_real_recovery_alerts_and_rejects_spoofs(configured_sources, engine, monkeypatch):
    reader = configured_sources
    monkeypatch.setenv("QP_NOTIFY_MODE", "live")
    with Session(engine) as session:
        source = JobRun(job_name="ops.healthcheck", status="succeeded", trigger="timer", result={})
        watchdog = JobRun(job_name="signals.watchdog", status="succeeded", trigger="timer", result={})
        session.add_all([source, watchdog])
        session.flush()
        recovered = []
        for task in ("research.freeze_daily", "research.dual_engine"):
            runs = [
                JobRun(job_name=task, status=status, trigger="timer", result={"ok": status == "succeeded"})
                for status in ("failed", "blocked", "succeeded")
            ]
            session.add_all(runs)
            session.flush()
            for pair in ([runs[1], runs[0]], [runs[2], runs[1]]):
                _evaluate_research_job(session, task, pair, run_id=source.id, now=NOW, enqueued=[])
            recovered.append(f"ops.rule:job_recovered:{task}:runs-{runs[1].id}-{runs[2].id}-live")

        result = compare_research(session, ledger=reader, phase2=reader, qd=reader)
        assert result["overall"] == result["business_overall"] == result["notification_overall"] == "PASS"
        details = next(c["details"] for c in result["checks"] if c["id"] == "R10")
        assert details["live_rows"] == 4
        assert set(recovered) <= set(details["approved_ops_alerts"])

        # The general live producer allowlist must not bypass the recovery contract.
        for source_id, suffix in (
            (watchdog.id, "research.freeze_daily:runs-10001-10002-live"),
            (source.id, "research.import_ledger:runs-10001-10002-live"),
            (source.id, "research.dual_engine:runs-10001-10002-shadow"),
        ):
            session.add(
                Outbox(
                    channel="telegram",
                    recipient="ops",
                    dedup_key=f"ops.rule:job_recovered:{suffix}",
                    body="x",
                    mode="live",
                    status="sent",
                    source_job_run_id=source_id,
                )
            )
        result = compare_research(session, ledger=reader, phase2=reader, qd=reader)
        assert result["business_overall"] == "PASS"
        assert result["overall"] == result["notification_overall"] == "FAIL"
        assert not result["gate_ok"]
        details = next(c["details"] for c in result["checks"] if c["id"] == "R10")
        assert details["live_rows"] == 7
        assert len(details["unexpected_live"]) == 3
        assert set(recovered) <= set(details["approved_ops_alerts"])


PRODUCTION_MARKET_HEALTH_ALERTS = [
    "alert:market:health:qlib.current:20261207T1550",
    "alert:market:health:snapshot.qp_current:20261207T1550",
    "alert:market:health:macro.data:20261208T1720",
]


def test_compare_allows_documented_market_health_alerts(engine):
    cleanup(engine)
    try:
        reader = StubReader(source_tables())
        seed(engine, reader)
        with Session(engine) as session:
            run = JobRun(job_name="market.health", status="succeeded", trigger="timer", result={})
            session.add(run)
            session.flush()
            for key in PRODUCTION_MARKET_HEALTH_ALERTS:
                session.add(
                    Outbox(
                        channel="telegram",
                        recipient="ops",
                        dedup_key=key,
                        body="x",
                        mode="live",
                        status="sent",
                        source_job_run_id=run.id,
                    )
                )
            session.commit()
            result = compare_research(session, ledger=reader, phase2=reader, qd=reader)
        r10 = next(c for c in result["checks"] if c["id"] == "R10")
        assert r10["status"] == "PASS", r10
        assert sorted(r10["details"]["approved_ops_alerts"]) == sorted(PRODUCTION_MARKET_HEALTH_ALERTS)
        assert r10["details"]["unexpected_live"] == []
    finally:
        cleanup(engine)


PRODUCTION_MARKET_COMPARE_ALERTS = [
    "alert:market:compare:calendar.legacy_vs_qp:20261214T2300",
    "alert:market:compare:calendar.qlib_vs_qp:20261214T2300",
    "alert:market:compare:index_close.legacy_vs_qp:20261214T2300",
    "alert:market:compare:snapshot.core_vs_qp:20261214T2300",
    "alert:market:compare:instruments.qlib_active_vs_names:20261214T2300",
]


def test_compare_allows_documented_market_compare_alerts(engine):
    cleanup(engine)
    try:
        reader = StubReader(source_tables())
        seed(engine, reader)
        with Session(engine) as session:
            run = JobRun(job_name="market.compare", status="succeeded", trigger="timer", result={})
            session.add(run)
            session.flush()
            for key in PRODUCTION_MARKET_COMPARE_ALERTS:
                session.add(
                    Outbox(
                        channel="telegram",
                        recipient="ops",
                        dedup_key=key,
                        body="x",
                        mode="live",
                        status="sent",
                        source_job_run_id=run.id,
                    )
                )
            session.commit()
            result = compare_research(session, ledger=reader, phase2=reader, qd=reader)
        r10 = next(c for c in result["checks"] if c["id"] == "R10")
        assert r10["status"] == "PASS", r10
        assert sorted(r10["details"]["approved_ops_alerts"]) == sorted(PRODUCTION_MARKET_COMPARE_ALERTS)
        assert r10["details"]["unexpected_live"] == []
    finally:
        cleanup(engine)


def test_compare_allows_direct_healthcheck_alert(engine):
    cleanup(engine)
    try:
        reader = StubReader(source_tables())
        seed(engine, reader)
        with Session(engine) as session:
            run = JobRun(job_name="ops.healthcheck", status="failed", trigger="timer", result={})
            session.add(run)
            session.flush()
            session.add(
                Outbox(
                    channel="telegram",
                    recipient="ops",
                    dedup_key="ops.healthcheck:db,api:20261207T10",
                    body="x",
                    mode="live",
                    status="sent",
                    source_job_run_id=run.id,
                )
            )
            session.commit()
            result = compare_research(session, ledger=reader, phase2=reader, qd=reader)
        r10 = next(c for c in result["checks"] if c["id"] == "R10")
        assert r10["status"] == "PASS", r10
        assert r10["details"]["approved_ops_alerts"] == ["ops.healthcheck:db,api:20261207T10"]
    finally:
        cleanup(engine)


@pytest.mark.parametrize(
    ("job_name", "key", "source"),
    [
        ("research.import_ledger", "ops.rule:signal_no_allowed:2026-W50", True),
        ("ops.healthcheck", "ops.rule:unexpected_rule:20261207T10", True),
        ("ops.healthcheck", "ops.healthcheck:db", True),
        ("ops.healthcheck", "ops.healthcheck:db:notatime", True),
        ("ops.healthcheck", "alert:egress:telegram_api:20261207T0910", True),
        ("ops.inventory", "ops.rule:market_source_failure:20261207T10", True),
        ("market.health", "alert:market:health:unknown_check:20261207T1550", True),
        ("market.health", "alert:egress:telegram_api:20261207T0910", True),
        ("market.compare", "alert:market:compare:unknown_item:20261214T2300", True),
        ("market.compare", "alert:egress:telegram_api:20261207T0910", True),
        ("market.compare", "alert:market:health:compare.latest:20261214T2305", True),
        (None, "ops.rule:signal_no_allowed:2026-W50", False),
        (None, "alert:egress:telegram_api:20261207T0910", False),
    ],
)
def test_compare_fails_on_unapproved_ops_alert(engine, job_name, key, source):
    cleanup(engine)
    try:
        reader = StubReader(source_tables())
        seed(engine, reader)
        with Session(engine) as session:
            run_id = None
            if source:
                run = JobRun(job_name=job_name, status="succeeded", trigger="timer", result={})
                session.add(run)
                session.flush()
                run_id = run.id
            session.add(
                Outbox(
                    channel="telegram",
                    recipient="ops",
                    dedup_key=key,
                    body="x",
                    mode="live",
                    status="sent",
                    source_job_run_id=run_id,
                )
            )
            session.commit()
            result = compare_research(session, ledger=reader, phase2=reader, qd=reader)
        r10 = next(c for c in result["checks"] if c["id"] == "R10")
        assert r10["status"] == "FAIL", r10
        assert any(key in item for item in r10["diffs"])
        assert r10["details"]["approved_ops_alerts"] == []
        assert result["business_overall"] == "PASS"
        assert result["notification_overall"] == "FAIL"
    finally:
        cleanup(engine)


def test_compare_fails_on_non_refused_live_llm_call(engine):
    cleanup(engine)
    try:
        reader = StubReader(source_tables())
        seed(engine, reader)
        with Session(engine) as session:
            session.add(LlmCall(request_sha256="0" * 64, mode="live", shadow=False, status="sent"))
            session.commit()
            result = compare_research(session, ledger=reader, phase2=reader, qd=reader)
        r7 = next(c for c in result["checks"] if c["id"] == "R7")
        assert r7["status"] == "FAIL"
    finally:
        cleanup(engine)


def test_compare_allows_weekly_attribution_live_notification(engine):
    cleanup(engine)
    try:
        reader = StubReader(source_tables())
        seed(engine, reader)
        with Session(engine) as session:
            run = JobRun(
                job_name="signals.attribution_weekly",
                status="succeeded",
                trigger="timer",
                started_at=dt.datetime.now(dt.UTC),
                finished_at=dt.datetime.now(dt.UTC),
                result={},
            )
            session.add(run)
            session.flush()
            session.add(
                Outbox(
                    channel="telegram",
                    recipient="signals",
                    dedup_key="attribution-weekly:2026-W48",
                    body="x",
                    mode="live",
                    status="sent",
                    source_job_run_id=run.id,
                )
            )
            session.commit()
            result = compare_research(session, ledger=reader, phase2=reader, qd=reader)
        r10 = next(c for c in result["checks"] if c["id"] == "R10")
        assert r10["status"] == "PASS", r10
    finally:
        cleanup(engine)


@pytest.fixture
def configured_sources(engine, tmp_path, monkeypatch):
    from qp.jobs import research as job
    from qp.research import sources

    reader = StubReader(source_tables())
    phase2 = tmp_path / "phase2.db"
    phase2.touch()
    monkeypatch.setenv("QP_PHASE2_DB", str(phase2))
    monkeypatch.setenv("QP_LEDGER_DSN", "test-ledger")
    monkeypatch.setenv("QP_QD_DSN", "test-qd")
    monkeypatch.setenv("QP_RESEARCH_REPORT_DIR", str(tmp_path))
    for module in (sources, job):
        for name in ("Phase2Reader", "LedgerReader", "QDReader"):
            monkeypatch.setattr(module, name, lambda _: reader)
    cleanup(engine)
    try:
        seed(engine, reader)
        yield reader
    finally:
        cleanup(engine)


def fail_read(reader, operation, table, monkeypatch):
    original = getattr(reader, operation)

    def read(arg):
        source = arg.rsplit("public.", 1)[-1] if operation == "scalar" else arg
        if source == table:
            raise PermissionError("private connection detail")
        return original(arg)

    monkeypatch.setattr(reader, operation, read)


@pytest.mark.parametrize(
    ("cid", "operation", "table"),
    [
        ("R1", "count", "audit_event"),
        ("R2P", "count", "audit"),
        ("R3", "count", "qd_backtest_runs"),
        ("R5", "count", "ai_chat_sessions"),
        ("R6", "count", "qd_research_branches"),
        ("R2", "fetch", "forecast"),
        ("R2", "fetch", "outcome_observation"),
        ("R3", "scalar", "qd_backtest_equity_points"),
        ("R3", "scalar", "qd_backtest_trades"),
        ("R5", "scalar", "ai_chat_messages"),
        ("R6", "scalar", "qd_research_projects"),
    ],
)
def test_source_read_failure_reports(configured_sources, tmp_path, monkeypatch, capsys, cid, operation, table):
    fail_read(configured_sources, operation, table, monkeypatch)
    assert main(["research", "compare", "--out", str(tmp_path)]) == 2
    cli = json.loads(capsys.readouterr().out)
    files = [Path(p) for p in cli["files"]]
    jpath = next(p for p in files if p.name.endswith(".research-compare.json"))
    mpath = next(p for p in files if p.name.endswith(".research-compare.md"))
    report = json.loads(jpath.read_text(encoding="utf-8"))
    markdown = mpath.read_text(encoding="utf-8")
    assert report["overall"] == cli["overall"] == "BLOCKED"
    assert report["gate_ok"] is False
    assert report["business_overall"] == "BLOCKED"
    assert report["notification_overall"] == "PASS"
    assert report["counts"] == cli["counts"] == {"PASS": 9, "BLOCKED": 1, "FAIL": 0, "WARN": 0}
    checks = {c["id"]: c for c in report["checks"]}
    assert set(checks) == CHECK_IDS
    for check_id, check in checks.items():
        expected = "BLOCKED" if check_id == cid else "PASS"
        assert check["status"] == expected
        assert f"| {check_id} | {expected} |" in markdown
    assert checks[cid]["diffs"] == [f"{table}: source_error PermissionError"]
    assert f"- {cid}: {table}: source_error PermissionError" in markdown
    assert "private connection detail" not in markdown + json.dumps(report)


def test_job_persists_blocked_report(configured_sources, tmp_path, monkeypatch, capsys):
    fail_read(configured_sources, "count", "audit_event", monkeypatch)
    monkeypatch.setenv("QP_TRIGGER", "timer")
    assert main(["job", "run", "research.compare"]) == 0
    job = json.loads(capsys.readouterr().out)
    assert job["status"] == "succeeded"
    result = job["result"]
    assert result["business_overall"] == "BLOCKED"
    assert result["notification_overall"] == "PASS"
    files = [Path(p) for p in result["files"]]
    assert {p.parent for p in files} == {tmp_path}
    jpath = next(p for p in files if p.name.endswith(".research-compare.json"))
    mpath = next(p for p in files if p.name.endswith(".research-compare.md"))
    report = json.loads(jpath.read_text(encoding="utf-8"))
    assert report["overall"] == result["overall"] == "BLOCKED"
    assert report["counts"] == result["counts"] == {"PASS": 9, "BLOCKED": 1, "FAIL": 0, "WARN": 0}
    assert report["run_id"] == job["id"]
    assert report["trigger"] == "timer"
    assert f"作业：{job['id']}" in mpath.read_text(encoding="utf-8")
    assert "audit_event: source_error PermissionError" in mpath.read_text(encoding="utf-8")
    index = json.loads(next(tmp_path.glob("*.research-compare.index.json")).read_text(encoding="utf-8"))
    assert index["first_run"]["run_id"] == job["id"]
    assert index["first_scheduled"]["run_id"] == job["id"]
    assert index["latest_run"]["run_id"] == job["id"]
    assert index["first_run"]["trigger"] == "timer"
    assert index["first_run"]["overall"] == "BLOCKED"
    assert index["first_run"]["business_overall"] == "BLOCKED"
    assert index["first_run"]["notification_overall"] == "PASS"


def test_independent_failure_outranks_blocked_source(configured_sources, engine, monkeypatch, capsys):
    fail_read(configured_sources, "count", "audit", monkeypatch)
    with Session(engine) as session:
        session.execute(delete(Forecast).where(Forecast.forecast_id == FORECAST))
        session.commit()
    assert main(["research", "compare"]) == 1
    cli = json.loads(capsys.readouterr().out)
    assert cli["overall"] == "FAIL" and cli["gate_ok"] is False
    states = {c["id"]: c["status"] for c in cli["checks"]}
    assert states["R2P"] == "BLOCKED"
    assert states["R1"] == states["R2"] == "FAIL"


def report_result(run_id, overall, generated_at, trigger="timer"):
    if overall == "FAIL":
        counts = {"PASS": 9, "WARN": 0, "BLOCKED": 0, "FAIL": 1}
        checks = [{"id": "R10", "status": "FAIL", "summary": "live notifications", "diffs": ["x-1"]}]
    else:
        counts = {"PASS": 10, "WARN": 0, "BLOCKED": 0, "FAIL": 0}
        checks = [{"id": "R10", "status": "PASS", "summary": "live notifications", "diffs": []}]
    return {
        "schema_version": 1,
        "generated_at": generated_at,
        "overall": overall,
        "gate_ok": overall in ("PASS", "WARN"),
        "counts": counts,
        "checks": checks,
        "run_id": run_id,
        "trigger": trigger,
    }


def test_write_report_keeps_first_run_separate_from_latest(tmp_path):
    first = report_result(13934, "FAIL", "2026-11-24T10:10:02+00:00")
    rerun = report_result(13971, "PASS", "2026-11-24T10:52:16+00:00")
    write_report(first, tmp_path)
    write_report(rerun, tmp_path)

    first_json = tmp_path / "2026-11-24.research-compare.run-13934.json"
    first_md = tmp_path / "2026-11-24.research-compare.run-13934.md"
    assert json.loads(first_json.read_text(encoding="utf-8"))["overall"] == "FAIL"
    assert "FAIL" in first_md.read_text(encoding="utf-8")
    assert json.loads((tmp_path / "2026-11-24.research-compare.run-13971.json").read_text())["overall"] == "PASS"
    assert json.loads((tmp_path / "2026-11-24.research-compare.json").read_text())["run_id"] == 13971

    index = json.loads((tmp_path / "2026-11-24.research-compare.index.json").read_text(encoding="utf-8"))
    assert [run["run_id"] for run in index["runs"]] == [13934, 13971]
    assert index["first_run"]["run_id"] == 13934
    assert index["first_run"]["overall"] == "FAIL"
    assert index["first_scheduled"]["run_id"] == 13934
    assert index["latest_run"]["run_id"] == 13971
    assert index["latest_run"]["overall"] == "PASS"
    assert index["latest_run"]["files"] == [
        str(tmp_path / "2026-11-24.research-compare.run-13971.json"),
        str(tmp_path / "2026-11-24.research-compare.run-13971.md"),
    ]


def test_write_report_concurrent_runs_keep_both_and_latest_wins(tmp_path):
    older = report_result(1, "FAIL", "2026-11-24T10:10:02+00:00")
    newer = report_result(2, "PASS", "2026-11-24T10:52:16+00:00")
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda result: write_report(result, tmp_path), (newer, older)))

    assert (tmp_path / "2026-11-24.research-compare.run-1.json").exists()
    assert (tmp_path / "2026-11-24.research-compare.run-2.json").exists()
    index = json.loads((tmp_path / "2026-11-24.research-compare.index.json").read_text(encoding="utf-8"))
    assert [run["run_id"] for run in index["runs"]] == [1, 2]
    assert index["latest_run"]["run_id"] == 2
    assert json.loads((tmp_path / "2026-11-24.research-compare.json").read_text())["run_id"] == 2


def test_write_report_rebuilds_index_from_archives(tmp_path):
    write_report(report_result(1, "FAIL", "2026-11-24T10:10:02+00:00"), tmp_path)
    (tmp_path / "2026-11-24.research-compare.index.json").write_text("{broken", encoding="utf-8")
    write_report(report_result(2, "PASS", "2026-11-24T10:52:16+00:00"), tmp_path)
    index = json.loads((tmp_path / "2026-11-24.research-compare.index.json").read_text(encoding="utf-8"))
    assert [run["run_id"] for run in index["runs"]] == [1, 2]
    assert index["first_run"]["overall"] == "FAIL"
