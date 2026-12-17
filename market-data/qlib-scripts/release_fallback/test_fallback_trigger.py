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
