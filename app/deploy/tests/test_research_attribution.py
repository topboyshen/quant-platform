"""Synthetic observer tests. No service, database, timer or archived records used."""

import datetime as dt
import json
import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

SOURCE = Path(__file__).resolve().parents[1] / "attribution"
with patch.object(sys, "path", sys.path.copy()):
    prepare = runpy.run_path(str(SOURCE / "prepare.py"))
    watch = prepare["watch"]
    reader = runpy.run_path(str(SOURCE / "read.py"))

STAMP = dt.datetime(2027, 1, 5, 18, 5, tzinfo=watch.CST)


def report(stamp):
    return {
        "as_of": stamp.date().isoformat(),
        "source_time": stamp.isoformat(),
        "db_read_only": True,
        "promotion_allowed": False,
        "is_open": True,
        "errors": [],
        "score_coverage": True,
        "scores": [{"horizon": 20, "run_id": 7}, {"horizon": 5, "run_id": 8}],
    }


class ObserverTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.root, self.study = base / "runtime", base / "study"
        self.folder = self.study / "records"
        self.root.mkdir()
        self.folder.mkdir(parents=True)
        self.worker = self.root / "read.py"
        self.worker.write_text("# pinned fixture")
        self.protocol = self.root / "ATTRIBUTION.md"
        self.protocol.write_text("registered protocol")
        launcher = self.study / "watch.py"
        launcher.write_text("# archival launcher")
        self.plan = self.study / "registration.json"
        self.plan.write_text(
            json.dumps(
                {
                    "watch_sha256": watch.digest(launcher),
                    "protocol_sha256": watch.digest(self.protocol),
                    "start": "2027-01-04",
                    "through": "2027-01-22",
                    "python": str(base / "removed-release" / "bin" / "python"),
                    "live_writes": False,
                    "promotion_allowed": False,
                }
            )
        )
        self.pin = watch.digest(self.plan)
        self.old = self.folder / "2027-01-04.json"
        self.new = self.folder / "2027-01-05.json"
        old = report(STAMP - dt.timedelta(days=1))
        old.update(
            preflight=False,
            prior_record_sha256=None,
            registration_sha256=self.pin,
            seal={"id": 11},
            signal_gate={"verdict": "FAIL"},
        )
        self.old.write_text(json.dumps(old))
        self.anchor = watch.digest(self.old)
        manifest = self.root / "runtime.json"
        manifest.write_text(
            json.dumps(
                {
                    "files": watch.inventory(self.root),
                    "registration_sha256": self.pin,
                    "anchor": {"day": old["as_of"], "sha256": self.anchor},
                }
            )
        )
        self.runtime = watch.digest(manifest)
        self.enterContext(
            patch.dict(
                os.environ, QP_STUDY_SHA256=self.pin, QP_OBSERVER_SHA256=self.runtime
            )
        )

    def observe(self, check=False, stamp=STAMP):
        watch.observe(self.study, self.root, stamp, check)

    def test_removed_release_does_not_break_chain_or_copy_historical_verdict(self):
        with patch.object(watch, "reader", return_value=report(STAMP)) as run:
            self.observe()
            self.observe()
            run.assert_called_once_with(
                self.root,
                {
                    "prior": {"2027-01-04": {"id": 11}},
                    "scores": {"2027-01-04": {"horizon": 20, "run_id": 7}},
                },
                False,
            )
        self.assertEqual(watch.digest(self.old), self.anchor)
        row = json.loads(self.new.read_bytes())
        self.assertEqual(row["prior_record_sha256"], self.anchor)
        self.assertEqual(row["runtime_sha256"], self.runtime)
        self.assertNotIn("signal_gate", row)
        self.assertFalse(row["preflight"])
        with self.assertRaises(FileExistsError):
            watch.append(self.new, {"changed": True})
        self.assertEqual(json.loads(self.new.read_bytes()), row)

    def test_readiness_does_not_collect_even_during_window(self):
        proc = SimpleNamespace(returncode=0, stdout='{"db_read_only":true}')
        with patch.object(watch.subprocess, "run", return_value=proc) as run:
            self.observe(check=True)
            command = run.call_args.args[0]
            self.assertEqual(
                command[-4:], ["/usr/bin/python3", "-ISB", str(self.worker), "--check"]
            )
            self.assertIn("PGOPTIONS=-c default_transaction_read_only=on", command)
            self.assertEqual(run.call_args.kwargs["input"], "")
        self.assertFalse(self.new.exists())

    def test_missing_runtime_or_registration_drift_prevents_a_read(self):
        self.worker.rename(self.root / "other.py")
        with patch.object(watch, "reader") as run:
            with self.assertRaisesRegex(ValueError, "runtime"):
                self.observe(check=True)
            self.plan.write_text("{}")
            with self.assertRaisesRegex(ValueError, "registration"):
                self.observe()
            run.assert_not_called()
        self.assertFalse(self.new.exists())

    def test_modified_or_removed_history_is_not_trusted(self):
        self.old.write_text(self.old.read_text() + "\n")
        with patch.object(watch, "reader") as run:
            with self.assertRaisesRegex(ValueError, "historical anchor"):
                self.observe()
            self.old.rename(self.study / "missing")
            with self.assertRaisesRegex(ValueError, "historical anchor"):
                self.observe()
            run.assert_not_called()

    def test_no_catch_up_or_early_run(self):
        for stamp in (
            STAMP.replace(minute=4),
            STAMP.replace(day=9),
            STAMP.replace(day=25),
        ):
            with (
                self.subTest(stamp=stamp),
                self.assertRaisesRegex(ValueError, "window"),
            ):
                self.observe(stamp=stamp)
        self.assertFalse(self.new.exists())

    def test_bad_clock_write_permission_or_retired_fields_cannot_be_credited(self):
        for change in (
            {"as_of": "2027-01-04"},
            {"source_time": "2027-01-05T17:15:00+08:00"},
            {"db_read_only": False},
            {"promotion_allowed": True},
            {"signal_gate": {}},
        ):
            with (
                self.subTest(change=change),
                patch.object(watch, "reader", return_value={**report(STAMP), **change}),
                self.assertRaises(ValueError),
            ):
                self.observe()
            self.assertFalse(self.new.exists())

    def test_failure_is_visible_without_retry_or_partial_sample(self):
        with (
            patch.object(
                watch.subprocess, "run", return_value=SimpleNamespace(returncode=1)
            ),
            self.assertRaises(RuntimeError),
        ):
            self.observe()
        self.assertFalse(self.new.exists())
        bad = {**report(STAMP), "errors": ["no_current_ledger"]}
        with patch.object(watch, "reader", return_value=bad) as run:
            for _ in range(2):
                with self.assertRaisesRegex(RuntimeError, "Incomplete"):
                    self.observe()
            run.assert_called_once()
        self.assertEqual(json.loads(self.new.read_bytes())["errors"], bad["errors"])

    def test_updated_guide_cannot_replace_the_registered_protocol(self):
        new = self.study / "new"
        changed = self.study / "current.md"
        changed.write_text("updated wording")
        with patch.object(watch.dt, "datetime", wraps=dt.datetime) as clock:
            clock.now.return_value = STAMP
            with self.assertRaisesRegex(ValueError, "protocol drift"):
                prepare["prepare"](
                    self.study,
                    self.study,
                    self.study,
                    self.plan,
                    new,
                    self.pin,
                    changed,
                )
        self.assertFalse(new.exists())
        self.assertEqual(watch.digest(self.root / "runtime.json"), self.runtime)

    def test_missing_dependency_does_not_build_or_modify_existing_binding(self):
        lock = self.study / "lock"
        lock.write_text("SQLAlchemy==1\n")
        empty = self.study / "empty"
        empty.mkdir()
        with self.assertRaisesRegex(ValueError, "missing dependencies"):
            prepare["copy_dependencies"](empty, lock, self.study / "vendor")
        with self.assertRaisesRegex(ValueError, "fresh runtime"):
            prepare["prepare"](
                self.study, empty, empty, lock, self.root, self.pin, self.protocol
            )
        self.assertEqual(watch.digest(self.root / "runtime.json"), self.runtime)

    def test_open_day_uses_only_scores_and_frozen_ledger(self):
        session = Mock()
        session.scalar.side_effect = [
            STAMP,
            True,
            "on",
            SimpleNamespace(session_index=1),
        ]
        read = reader["read"]

        def scores(_session, _stamp, horizon):
            return {"horizon": horizon, "rows": 40, "eligible": 40}

        with patch.dict(read.__globals__, score_report=scores):
            row = read(session, {})
        self.assertEqual(row["errors"], [])
        self.assertTrue(row["score_coverage"])
        self.assertEqual(row["session_index"], 1)
        self.assertTrue(row.keys() <= watch.RECORD_FIELDS)
        self.assertNotIn("signal_gate", row)
        self.assertFalse(row["promotion_allowed"])
        self.assertEqual(session.scalar.call_count, 4)
