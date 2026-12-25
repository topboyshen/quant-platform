import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parents[0]
sys.path.insert(0, str(HERE))

import fallback_trigger as ft  # noqa: E402

CST = ZoneInfo("Asia/Shanghai")
TARGET = "2026-12-16"
RUN_ID = "007c12eb-5e72-47f1-8bcd-f32cf0040a26"
NOW = datetime(2026, 12, 16, 22, 12, 10, tzinfo=CST)
STARTED = datetime(2026, 12, 16, 14, 0, 0, tzinfo=CST)


def status_document(**overrides):
    document = {
        "schemaVersion": 1,
        "runId": RUN_ID,
        "generation": RUN_ID,
        "mode": "production",
        "dataRoot": "/home/ubuntu/qlib/data",
        "plannedDate": TARGET,
        "status": "failed",
        "event": "failed",
        "failureStage": "price_conversion",
        "error": "overlap_mismatch:2026-12-14:close",
        "time": "2026-12-16T22:12:05.726688+08:00",
    }
    document.update(overrides)
    return document


class FakeInvoke:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, target):
        self.calls.append(target)
        return self.responses.pop(0)


class TransportRetryTests(unittest.TestCase):
    def test_nightly_binds_release_and_morning_to_the_last_sql_attempt(self):
        retry_id = "3e78d899-dbeb-4699-9c1d-114772490c88"
        for final_id, parent, accepted in ((RUN_ID, None, True), (retry_id, RUN_ID, True),
                                           (retry_id, None, False), (retry_id, "malformed", False)):
            with self.subTest(final_id=final_id, parent=parent), tempfile.TemporaryDirectory() as temp:
                status = Path(temp) / "status.json"
                state = Path(temp) / "state.json"
                doc = status_document(runId=final_id, generation=final_id,
                                      failureStage="market_fetch", error="query_transient")
                if parent:
                    doc["retryOf"] = parent
                status.write_text(json.dumps(doc))
                invoke = FakeInvoke([(3, {"error": "release_not_published"}), (0, {"status": "published"})])
                result = ft.nightly(now=NOW, run_started_at=STARTED, run_rc=124, nightly_run_id=RUN_ID,
                                    status_path=status, state_path=state, invoke=invoke,
                                    calendar_lookup=lambda now: ("open", TARGET, "2026-12-15"))
                if not accepted:
                    self.assertEqual(result["reason"], "failure_identity_changed")
                    self.assertFalse(state.exists())
                    self.assertEqual(invoke.calls, [])
                    continue
                self.assertEqual(result["state"], "pending_retry")
                self.assertEqual(json.loads(state.read_text())["sourceFailureRunId"], final_id)
                morning = ft.morning(now=datetime(2026, 12, 17, 6, 30, tzinfo=CST),
                                     status_path=status, state_path=state, invoke=invoke)
                self.assertEqual(morning["state"], "completed")
                self.assertEqual(invoke.calls, [TARGET, TARGET])

    def test_transport_failure_schedules_morning_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            status = root / "update-status.json"
            state_path = root / "state.json"
            status.write_text(json.dumps(status_document()), encoding="utf-8")
            invoke = FakeInvoke([(1, {"status": "failed", "error": "release_transport_failed"})])
            result = ft.nightly(
                now=NOW, run_started_at=STARTED, run_rc=1,
                status_path=status, state_path=state_path,
                calendar_lookup=lambda now: ("open", TARGET, "2026-12-15"),
                invoke=invoke)
            self.assertEqual(result["result"], "transport_failed")
            self.assertEqual(result["error"], "release_transport_failed")
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["status"], "pending_retry")
            self.assertEqual(state["target"], TARGET)
            self.assertEqual(invoke.calls, [TARGET])

    def test_morning_retry_completes_after_transport_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            status = root / "update-status.json"
            state_path = root / "state.json"
            status.write_text(json.dumps(status_document()), encoding="utf-8")
            ft.nightly(
                now=NOW, run_started_at=STARTED, run_rc=1,
                status_path=status, state_path=state_path,
                calendar_lookup=lambda now: ("open", TARGET, "2026-12-15"),
                invoke=FakeInvoke([(1, {"status": "failed", "error": "release_transport_failed"})]))
            morning = ft.morning(
                now=datetime(2026, 12, 17, 6, 30, 1, tzinfo=CST),
                status_path=status, state_path=state_path,
                invoke=FakeInvoke([(0, {"status": "published"})]))
            self.assertEqual(morning["result"], "completed")
            self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["status"], "completed")

    def test_permanent_release_validation_failure_is_not_retried(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            status = root / "update-status.json"
            state_path = root / "state.json"
            status.write_text(json.dumps(status_document()), encoding="utf-8")
            result = ft.nightly(
                now=NOW, run_started_at=STARTED, run_rc=1,
                status_path=status, state_path=state_path,
                calendar_lookup=lambda now: ("open", TARGET, "2026-12-15"),
                invoke=FakeInvoke([(1, {"status": "failed", "error": "release_archive_hash_invalid"})]))
            self.assertEqual(result["result"], "failed")
            self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["status"], "failed")


if __name__ == "__main__":
    unittest.main()
