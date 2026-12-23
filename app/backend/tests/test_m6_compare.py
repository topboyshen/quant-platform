"""M6.6 S1-S3, S5-S8 report comparator."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path

from sqlalchemy import delete
from sqlalchemy.orm import Session

from qp.cli import main
from qp.jobs.registry import JobContext
from qp.jobs.reports import compare_job
from qp.models.notify import DeliveryAttempt, Outbox
from qp.models.reports import Report, ReportDelivery, ReportReceipt, ReportSource
from qp.models.signals import ExecutionDigest
from qp.reports.archive import record_receipt
from qp.reports.compare import compare_reports
from qp.reports.daily import import_daily_summary
from qp.reports.delivery import shadow_deliver
from qp.reports.digests import import_execution_digest, import_research_digest
from qp.reports.legacy import _projection, digest

DAY = dt.date(2026, 11, 12)


def daily_summary(text: str = "daily body") -> dict:
    details = {
        "accountId": "1",
        "checks": {},
        "etfCoverage": {},
        "notificationCoverage": {},
        "sources": {"profit": {}, "health": {}},
    }
    summary = {
        "accountId": "1",
        "businessDate": DAY.isoformat(),
        "details": details,
        "generatedAt": "2026-11-12T08:20:01+00:00",
        "presentationSchema": "quant.daily-readable.v1",
        "revision": "v1",
        "sourceReferences": [{"accountId": "1", "decisionDate": DAY.isoformat()}],
        "text": text,
        "textSha256": hashlib.sha256(text.encode()).hexdigest(),
        "version": "daily-research-summary.v1",
    }
    projection = _projection(summary, None)
    summary["evidenceBinding"] = {**projection, "sha256": digest(projection)}
    return summary


def cleanup(engine) -> None:
    with Session(engine) as session:
        for model in (ReportReceipt, ReportDelivery, ReportSource, Report):
            session.execute(delete(model))
        session.execute(delete(ExecutionDigest))
        session.execute(delete(Outbox))
        session.execute(delete(DeliveryAttempt))
        session.commit()


def seed(engine, tmp_path: Path) -> dict:
    daily_dir = tmp_path / "daily"
    daily_dir.mkdir()
    summary = daily_summary()
    (daily_dir / f"{DAY.isoformat()}-v1.json").write_text(json.dumps(summary), encoding="utf-8")
    digest_path = tmp_path / "research_digest.json"
    digest_payload = {
        "generated_at": "2026-11-12T16:00:01+08:00",
        "index_close_cache": {"trade_date": DAY.isoformat()},
        "index_closes": [{"symbol": "sh000001", "trade_date": DAY.isoformat(), "close": 3400.0}],
        "macro": {"available": True, "date": DAY.isoformat()},
        "strategies": [{"id": 1, "name": "s"}],
        "note": "local",
    }
    digest_path.write_text(json.dumps(digest_payload), encoding="utf-8")
    with Session(engine) as session:
        import_daily_summary(session, summary, source_path=daily_dir / f"{DAY.isoformat()}-v1.json")
        import_research_digest(
            session,
            digest_payload,
            source_path=digest_path,
            source_sha256=hashlib.sha256(digest_path.read_bytes()).hexdigest(),
        )
        row = ExecutionDigest(
            digest_date=DAY,
            item_count=0,
            accepted=0,
            rejected=0,
            body={"items": []},
            sha256="e" * 64,
            push_state="shadowed",
        )
        session.add(row)
        session.flush()
        import_execution_digest(session, row)
        for report in session.query(Report).all():
            delivery, _ = shadow_deliver(session, report)
            if report.kind == "daily_research_summary":
                record_receipt(session, delivery, status="received", evidence={"source": "relay"})
        session.commit()
    return {"daily_dir": daily_dir, "digest_path": digest_path}


def test_compare_passes_with_consistent_mirror(engine, tmp_path: Path):
    cleanup(engine)
    try:
        paths = seed(engine, tmp_path)
        with Session(engine) as session:
            result = compare_reports(
                session,
                day=DAY,
                daily_dir=paths["daily_dir"],
                digest_path=paths["digest_path"],
            )
        assert result["overall"] == "PASS", result
        checks = {c["id"]: c for c in result["checks"]}
        assert set(checks) == {"S1", "S2", "S3", "S5", "S6", "S7", "S8"}
        assert all(c["status"] == "PASS" for c in checks.values()), checks
        assert checks["S7"]["details"]["receipt_rows"] == 1
        assert checks["S8"]["details"]["checked"] == 1
    finally:
        cleanup(engine)


def test_compare_cli_and_job_need_only_daily_and_digest_files(engine, tmp_path: Path, monkeypatch, capsys):
    cleanup(engine)
    try:
        paths = seed(engine, tmp_path)
        monkeypatch.setenv("QP_REPORT_DATE", DAY.isoformat())
        monkeypatch.setenv("QP_LEGACY_DAILY_DIR", str(paths["daily_dir"]))
        monkeypatch.setenv("QP_RESEARCH_DIGEST_JSON", str(paths["digest_path"]))
        monkeypatch.setenv("QP_REPORTS_REPORT_DIR", str(tmp_path / "out"))
        assert main(["reports", "compare", "--date", DAY.isoformat()]) == 0
        cli = json.loads(capsys.readouterr().out)
        job = compare_job(JobContext(engine=engine, run_id=0, name="reports.compare"))
        assert cli["overall"] == job["overall"] == "PASS"
        assert cli["counts"]["PASS"] == job["counts"]["PASS"] == 7
        assert len(job["files"]) == 2 and all(Path(path).is_file() for path in job["files"])
    finally:
        cleanup(engine)


def test_compare_fails_when_legacy_file_changes(engine, tmp_path: Path):
    cleanup(engine)
    try:
        paths = seed(engine, tmp_path)
        (paths["daily_dir"] / f"{DAY.isoformat()}-v1.json").write_text(json.dumps({"changed": True}), encoding="utf-8")
        with Session(engine) as session:
            result = compare_reports(
                session,
                day=DAY,
                daily_dir=paths["daily_dir"],
                digest_path=paths["digest_path"],
            )
        s1 = next(c for c in result["checks"] if c["id"] == "S1")
        s8 = next(c for c in result["checks"] if c["id"] == "S8")
        assert s1["status"] == "FAIL" and s8["status"] == "FAIL"
    finally:
        cleanup(engine)


def test_compare_fails_on_non_shadow_delivery(engine, tmp_path: Path):
    cleanup(engine)
    try:
        paths = seed(engine, tmp_path)
        with Session(engine) as session:
            delivery = session.query(ReportDelivery).first()
            delivery.mode = "live"
            session.commit()
            result = compare_reports(
                session,
                day=DAY,
                daily_dir=paths["daily_dir"],
                digest_path=paths["digest_path"],
            )
        s6 = next(c for c in result["checks"] if c["id"] == "S6")
        assert s6["status"] == "FAIL"
    finally:
        cleanup(engine)
