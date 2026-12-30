"""Exercise calendar-file selection and the real writer/audit contracts offline."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

import calendar_evidence as reader
import core_contract as contract
import core_market as core
import daily_snapshot as full
import data_health as health
import snapshot_contract
from test_core_market_contract import qlib
import test_data_health as audit_tests
import test_historical_calendar_gaps as historical_tests


NOW = dt.datetime.fromisoformat("2026-09-04T22:30:00+08:00")
SOURCE = "akshare.tool_trade_date_hist_sina"
ENV = "RESEARCH_DATA_CALENDAR_FILE"
# Synthetic timestamps preserve the archived format and ordering.
LEGACY_NOW = dt.datetime.fromisoformat("2026-12-07T22:30:01.123456+08:00")
LEGACY_GENERATED = "2026-12-07T21:50:00+08:00"


def fixture(now, *, closed=False, **changes):
    start = now.date() - dt.timedelta(days=180)
    days = [start + dt.timedelta(days=i) for i in range(300)]
    dates = [d.isoformat() for d in days if d.weekday() < 5 and not (closed and d == now.date())]
    return {"schema_version": 1, "source": SOURCE,
            "generated_at": (now - dt.timedelta(days=2)).isoformat(),
            "count": len(dates), "min_date": dates[0], "max_date": dates[-1],
            "trading_dates": dates, **changes}


class CalendarFileEvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.path = self.root / "calendar.json"
        self.enterContext(mock.patch.dict(os.environ, {ENV: str(self.path)}))

    def write(self, now=NOW, **kwargs):
        self.path.write_text(json.dumps(fixture(now, **kwargs)))

    def test_file_is_bound_to_source_date_and_original_bytes(self):
        self.write()
        evidence = core.load_calendar_evidence(self.root, NOW)
        doc = contract.validate_calendar_evidence(evidence, NOW)
        self.assertEqual(doc["sourceIds"], [SOURCE, "akshare:sina:trade-calendar"])
        self.assertEqual(doc["status"], "open")
        self.assertEqual(doc["targetDate"], "2026-09-04")
        self.assertEqual(doc["previousTradingDate"], "2026-09-03")
        self.assertEqual(doc["nextTradingDate"], "2026-09-07")
        self.assertEqual(doc["observedAt"], "2026-09-02T22:30:00+08:00")
        binding = evidence["binding"]
        self.assertEqual(binding["kind"], "validated_calendar_file")
        self.assertEqual(binding["sourcePath"], str(self.path))
        self.assertEqual(binding["fileSha256"], hashlib.sha256(self.path.read_bytes()).hexdigest())

    def legacy_record(self, now, source, generated):
        day = now.date().isoformat()
        self.write(now, generated_at=generated)
        evidence = core.load_calendar_evidence(self.root, now)
        record = core.build_core({**qlib(), "date": day}, run_id="sample", generated_at=now.isoformat(),
                                 calendar_evidence=evidence)
        self.write(now, source=source, generated_at=generated)
        with self.assertRaises(full.SnapshotDeferredError):
            core.load_calendar_evidence(self.root, now)
        # Reproduce an old row, including its assembly-time observation and
        # source label. The historical reader cannot authorize a fresh write.
        evidence["document"]["sourceIds"][0] = source
        evidence["document"]["observedAt"] = evidence["binding"]["cutoffInstant"] = now.isoformat()
        evidence["binding"]["fileSha256"] = hashlib.sha256(self.path.read_bytes()).hexdigest()
        evidence["sha256"] = contract.digest({k: v for k, v in evidence.items() if k != "sha256"})
        record["calendarEvidence"] = evidence
        return record

    def check_archive_only(self, now, source, generated):
        record = self.legacy_record(now, source, generated)
        day, evidence = record["date"], record["calendarEvidence"]
        db = self.root / "core.db"
        with self.assertRaises(ValueError):
            core.build_core(record["qlib"], run_id="new", generated_at=now.isoformat(), calendar_evidence=evidence)
        with self.assertRaises(ValueError):
            core.store_core(record, db)
        with mock.patch.object(core, "qlib_market", side_effect=AssertionError("scan")), \
                self.assertRaises(full.SnapshotDeferredError):
            core.run_core(db_path=db, now=now.isoformat(), calendar_evidence=evidence)
        self.assertFalse(db.exists())
        conn = sqlite3.connect(db)
        try:
            conn.execute("CREATE TABLE core_market(date TEXT, schema TEXT, payload TEXT, payload_sha256 TEXT)")
            conn.execute("INSERT INTO core_market VALUES (?,?,?,?)",
                         (day, core.SCHEMA, core.encode(record), contract.digest(record)))
            conn.commit()
        finally:
            conn.close()
        before = db.read_bytes()
        self.assertEqual(core.read_core(day, db), record)
        snapshot_contract.assert_core_history({"activeContract": core.SCHEMA, "effectiveTradeDate": day}, db)
        rows, status = health.core_market_rows(db, now + dt.timedelta(days=30))
        self.assertEqual(status, "checked")
        self.assertEqual(rows[day]["state"], "valid")
        self.assertEqual(db.read_bytes(), before)

    def test_derived_file_proof_only_supports_existing_archives(self):
        self.check_archive_only(NOW, SOURCE + "+derived", "2026-09-02T22:30:00+08:00")

    def test_legacy_state_council_calendar_is_read_only(self):
        self.check_archive_only(LEGACY_NOW, SOURCE + "+derived.state_council_2027", LEGACY_GENERATED)

    def test_legacy_calendar_rejects_unknown_suffix_and_tampering(self):
        now = LEGACY_NOW
        label = SOURCE + "+derived.state_council_2027"
        generated = LEGACY_GENERATED
        for unknown in (label + ".other", SOURCE + "+derived.state_council_2028", SOURCE + "+derived."):
            with self.subTest(label=unknown):
                record = self.legacy_record(now, unknown, generated)
                with self.assertRaisesRegex(ValueError, "invalid calendar file binding"):
                    contract.validate_core(record)
        for section, key, replacement in (("document", "observedAt", generated),
                                           ("binding", "sourceGeneratedAt", "2026-11-29T00:00:00+08:00"),
                                           ("binding", "sourceGeneratedAt", "2026-12-07T22:31:00+08:00"),
                                           ("binding", "fileSha256", "x" * 64)):
            with self.subTest(key=key, replacement=replacement):
                record = self.legacy_record(now, label, generated)
                evidence = record["calendarEvidence"]
                evidence[section][key] = replacement
                evidence["sha256"] = contract.digest({k: v for k, v in evidence.items() if k != "sha256"})
                with self.assertRaises(ValueError):
                    contract.validate_core(record)
        record = self.legacy_record(now, label, generated)
        record["calendarEvidence"]["binding"]["fileSha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "calendar evidence hash mismatch"):
            contract.validate_core(record)

    def test_weekday_closure_and_shanghai_day_boundary(self):
        self.write(closed=True)
        when = dt.datetime.fromisoformat("2026-09-03T16:00:00+00:00")
        day = reader.load_calendar_file_evidence(self.path, when)["document"]
        self.assertEqual(day["status"], "closed")
        self.assertEqual(day["targetDate"], "2026-09-04")
        self.assertEqual(day["previousTradingDate"], "2026-09-03")
        self.assertEqual(day["nextTradingDate"], "2026-09-07")

    def test_legacy_file_observation_time_keeps_original_age_limit(self):
        self.write()
        evidence = reader.load_calendar_file_evidence(self.path, NOW)
        evidence["document"]["observedAt"] = evidence["binding"]["cutoffInstant"] = NOW.isoformat()
        evidence["sha256"] = contract.digest({k: v for k, v in evidence.items() if k != "sha256"})
        contract.validate_calendar_evidence(evidence, NOW)
        evidence["binding"]["sourceGeneratedAt"] = (NOW - dt.timedelta(days=8)).isoformat()
        evidence["sha256"] = contract.digest({k: v for k, v in evidence.items() if k != "sha256"})
        with self.assertRaises(ValueError):
            contract.validate_calendar_evidence(evidence, NOW)

    def test_seven_day_expiry_and_future_rejection(self):
        self.write(generated_at=(NOW - dt.timedelta(days=7)).isoformat())
        proof = reader.load_calendar_file_evidence(self.path, NOW)
        late = NOW + dt.timedelta(microseconds=1)
        with self.assertRaises(ValueError):
            contract.validate_calendar_evidence(proof, late)
        with self.assertRaises(ValueError):
            reader.load_calendar_file_evidence(self.path, late)
        self.write(generated_at=late.isoformat())
        with self.assertRaises(ValueError):
            reader.load_calendar_file_evidence(self.path, NOW)

    def test_invalid_calendar_cannot_prove_a_holiday(self):
        valid = fixture(NOW)
        dates = valid["trading_dates"]
        gap = [d for d in dates if not "2026-08-20" <= d <= "2026-09-20"]
        for changes in ({"count": 0}, {"min_date": "2026-01-01"}, {"max_date": "2026-09-04"},
                        {"source": "unrecognized"}, {"schema_version": True},
                        {"generated_at": "2026-09-04T06:00:00"},
                        {"trading_dates": dates[:10] + [dates[9]] + dates[11:]},
                        {"trading_dates": gap, "count": len(gap)}):
            with self.subTest(fields=list(changes)), self.assertRaises(ValueError):
                self.write(**changes)
                reader.load_calendar_file_evidence(self.path, NOW)
        self.write(NOW - dt.timedelta(days=120))
        with self.assertRaisesRegex(ValueError, "bracket"):
            reader.load_calendar_file_evidence(self.path, NOW)

    def test_sessions_beyond_the_density_window_cannot_hide_a_missing_neighbor(self):
        dates = fixture(NOW)["trading_dates"]
        for start, end in (("2026-09-04", "2026-11-03"), ("2026-07-06", "2026-09-04"),
                           ("2026-09-05", "2026-11-03"), ("2026-07-06", "2026-09-03")):
            # Both the open and closed cases retain enough sessions on one
            # side of the gap to pass a simple +/-60 day density check.
            current = [d for d in dates if not start <= d <= end]
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                self.write(trading_dates=current, count=len(current))
                reader.load_calendar_file_evidence(self.path, NOW)

    def test_missing_bad_or_replaced_file_never_falls_back(self):
        with mock.patch.object(reader, "load_calendar_evidence", side_effect=AssertionError("fallback")):
            with self.assertRaises(full.SnapshotDeferredError):
                core.load_calendar_evidence(self.root, NOW)
            self.path.write_text('{"source":"other","source":"duplicate"}')
            with self.assertRaisesRegex(ValueError, "duplicate"):
                reader.load_configured_calendar_evidence(self.root, NOW)
            self.write()
            with mock.patch.object(reader, "_optional_file", side_effect=[self.path.read_bytes(), b"{}"]):
                with self.assertRaisesRegex(ValueError, "changed"):
                    reader.load_configured_calendar_evidence(self.root, NOW)
            link = self.root / "alias"
            link.symlink_to(self.root, target_is_directory=True)
            with self.assertRaises(ValueError):
                reader.load_calendar_file_evidence(link / self.path.name, NOW)

    def test_project_reader_is_preserved_when_not_configured(self):
        with mock.patch.object(reader, "load_calendar_evidence") as original:
            for override in ("", None):
                if override is None:
                    os.environ.pop(ENV)
                else:
                    os.environ[ENV] = override
                self.assertIs(reader.load_configured_calendar_evidence(self.root, NOW), original.return_value)
                original.assert_called_with(self.root, NOW)

    def test_full_entry_rejects_core_policy_before_calendar_or_collection(self):
        policy = self.root / "policy.json"
        policy.write_text(json.dumps({"activeContract": core.SCHEMA, "effectiveTradeDate": "2026-09-01"}))
        clock = mock.Mock(wraps=dt.datetime)
        clock.now.return_value = NOW
        with mock.patch.object(full.datetime, "datetime", clock), mock.patch("sys.argv", ["daily_snapshot.py"]), \
                mock.patch.dict(os.environ, {"RESEARCH_DATA_CORE_POLICY_PATH": str(policy),
                                             "RESEARCH_DATA_CORE_DB_PATH": str(self.root / "core.db")}), \
                mock.patch.object(reader, "load_configured_calendar_evidence") as calendar, \
                mock.patch.object(full, "run_snapshot") as collect, mock.patch.object(full, "emit_status") as emit:
            with self.assertRaisesRegex(full.SnapshotDeferredError, "^full_contract_not_active$"):
                full.run_current_day("d" * 32, time.monotonic())
        calendar.assert_not_called()
        collect.assert_not_called()
        emit.assert_not_called()

    def test_retry_preserves_identity_but_rejects_file_replacement(self):
        self.write()
        before = core.load_calendar_evidence(self.root, NOW)
        later = NOW + dt.timedelta(seconds=30)
        after = core.load_calendar_evidence(self.root, later)
        self.assertEqual(before, after)
        self.path.write_bytes(self.path.read_bytes() + b"\n")
        changed = core.load_calendar_evidence(self.root, later)
        with mock.patch.dict(os.environ, {"RESEARCH_DATA_RETRY_CORE_DAY": "2026-09-04",
                "RESEARCH_DATA_RETRY_CORE_CALENDAR_SHA256": before["sha256"]}), mock.patch.object(core, "qlib_market") as scan:
            with self.assertRaisesRegex(full.SnapshotDeferredError, "retry_calendar_missing_or_changed"):
                core.run_core(db_path=self.root / "test.db", calendar_evidence=changed, now=later.isoformat())
            scan.assert_not_called()

    def test_closed_day_binds_full_core_and_later_audit_to_the_same_file(self):
        weekend = NOW + dt.timedelta(days=1)
        self.write(weekend)
        evidence = core.load_calendar_evidence(self.root, weekend)
        self.assertEqual(evidence["document"]["status"], "closed")
        core_db = self.root / "core.db"
        with mock.patch.object(core, "qlib_market", side_effect=AssertionError("scan")):
            result = core.run_core(db_path=core_db, now=weekend.isoformat(), calendar_evidence=evidence)
        self.assertEqual(result["status"], "skipped_non_trading")
        self.assertFalse(core_db.exists())
        clock = mock.Mock(wraps=dt.datetime)
        clock.now.return_value = weekend
        with mock.patch.dict(os.environ, {"RESEARCH_DATA_CORE_POLICY_PATH": str(self.root / "missing"),
                                         "RESEARCH_DATA_CORE_DB_PATH": str(core_db)}), \
                mock.patch.object(full.datetime, "datetime", clock), mock.patch("sys.argv", ["daily_snapshot.py"]), \
                mock.patch.object(full, "run_snapshot", side_effect=AssertionError("writer")), \
                mock.patch.object(full, "emit_status") as emitted:
            self.assertEqual(full.run_current_day("c" * 32, time.monotonic()), 0)
        self.assertEqual(emitted.call_args.args[0]["calendarEvidence"], evidence)
        audit = audit_tests.AuditTests(methodName="runTest")
        audit.setUp()
        self.addCleanup(audit.doCleanups)
        audit.now = weekend + dt.timedelta(minutes=30)
        audit.last.write_text(json.dumps({**emitted.call_args.args[0], "startedAt": weekend.isoformat(),
                                          "timestamp": (weekend + dt.timedelta(seconds=1)).isoformat()}))
        verdict = audit.run_audit(calendar_project=self.root)["activeRunDecision"]
        self.assertEqual(verdict["verification"]["status"], "not_required")
        self.assertEqual(verdict["calendar"]["sourceEvidenceSha256"], evidence["sha256"])

    def test_current_file_does_not_replace_historical_archive_checks(self):
        audit = historical_tests.HistoricalCalendarGapTests(methodName="runTest")
        audit.setUp()
        self.addCleanup(audit.doCleanups)
        self.write(audit.f.now)
        result = audit.audit()
        self.assertIn("2026-10-14", result["historicalCalendarEvidence"]["openDays"])
        (audit.project / "work/report-archives/2026-10-14/input.sha256").write_text("0" * 64)
        with self.assertRaisesRegex(health.EvidenceError, "historical_calendar_evidence_unavailable"):
            audit.audit()
