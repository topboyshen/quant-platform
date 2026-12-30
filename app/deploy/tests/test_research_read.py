"""Session-brief rules using synthetic records, without a running database."""

import datetime as dt
import runpy
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from qp.signals.chain_base import CST

reader = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "reader/qp_research_read.py")
)
calendar = reader["calendar"]
fri, mon, tue = dt.date(2025, 1, 3), dt.date(2025, 1, 6), dt.date(2025, 1, 7)


def row(day=mon, state="allowed", name="甲", code="A"):
    return SimpleNamespace(
        decision_date=day,
        run_id=12,
        code=code,
        name=name,
        data_status="ok",
        decision_state=state,
        risk_action=state,
        raw_trigger_count=1,
        raw_signals=[
            {"signal_type": "weekly", "detail": {"data_date": fri.isoformat()}}
        ],
    )


def completed_run():
    return SimpleNamespace(
        run_id=12,
        decision_date=mon,
        data_date=mon,
        status="success",
        target_count=1,
        evaluated_count=1,
        failed_count=0,
        signal_count=1,
        allowed_signal_count=1,
        blocked_signal_count=0,
        finished_at=dt.datetime(2025, 1, 6, 15, 31, tzinfo=CST),
    )


class ReadTest(unittest.TestCase):
    def test_fresh_repeated_and_blocked_history(self):
        watch = reader["watchlist"]
        current = reader["closing_signals"](completed_run(), [row()], {"A"})[0]
        self.assertEqual(watch(current, mon, [row(fri)])[0]["first"], fri.isoformat())
        self.assertEqual(
            watch(current, mon, [row(fri, "blocked")])[0]["first"], mon.isoformat()
        )
        self.assertEqual(
            watch(current, mon, []),
            [
                {
                    "name": "甲",
                    "code": "A",
                    "kind": "weekly",
                    "source": fri.isoformat(),
                    "first": mon.isoformat(),
                }
            ],
        )

    def test_stale_daily_bars_and_conflicting_dates_are_not_new_events(self):
        signal = row()
        raw = signal.raw_signals[0]
        raw["signal_type"] = "volume_breakout_ma60"
        select = reader["closing_signals"]
        self.assertIsNone(select(completed_run(), [signal], {"A"}))
        raw["data_date"] = mon.isoformat()
        self.assertIsNone(select(completed_run(), [signal], {"A"}))
        raw["detail"]["data_date"] = mon.isoformat()
        self.assertEqual(
            select(completed_run(), [signal], {"A"})[0],
            {
                ("A", "volume_breakout_ma60", mon): "甲",
            },
        )
        raw.pop("detail")
        raw.update(period="D", signal_type="other", data_date=fri.isoformat())
        self.assertIsNone(select(completed_run(), [signal], {"A"}))

    def test_same_attempt_state_must_match_before_display(self):
        db, run = Mock(), completed_run()
        now = run.finished_at
        db.get.return_value = SimpleNamespace(
            source="timer",
            trade_date=mon,
            expected_target_count=1,
            created_at=now,
            universe_version="pool",
            batch_key="batch",
        )
        db.scalars.return_value = ["A"]

        def matches(target, risk="allowed", data="complete", signal="triggered"):
            db.execute.return_value = [(target, data, signal, risk)]
            return reader["current_rows"](db, run, now)[0]

        self.assertTrue(matches(row()))
        self.assertTrue(matches(row(state="blocked"), risk="blocked"))
        self.assertFalse(matches(row(), risk="blocked"))
        self.assertFalse(matches(row(), risk=None))
        self.assertFalse(matches(row(), data="missing"))
        self.assertFalse(matches(row(), signal="not_triggered"))
        untouched = row(state="no_trigger")
        untouched.raw_trigger_count, untouched.risk_action = 0, "not_applicable"
        self.assertTrue(matches(untouched, signal="not_triggered"))

    def test_preserves_risk_and_requires_complete_source(self):
        select = reader["closing_signals"]
        run = completed_run()
        self.assertIsNone(select(run, [], {"A"}))
        self.assertIsNone(select(run, [row()], {"B"}))
        self.assertIsNone(select(run, [row(fri)], {"A"}))
        for broken in (
            {"raw_trigger_count": 2},
            {"raw_signals": [None]},
            {"risk_action": "blocked"},
            {"data_status": "failed"},
            {"raw_signals": [{"signal_type": "weekly", "data_date": tue.isoformat()}]},
        ):
            bad = row()
            vars(bad).update(broken)
            self.assertIsNone(select(run, [bad], {"A"}))
        run.blocked_signal_count, run.allowed_signal_count = 1, 0
        self.assertEqual(select(run, [row(state="blocked")], {"A"}), ({}, 1))

    def test_multiple_types_per_code_and_repeated_weekly_bars(self):
        run, signal = completed_run(), row()
        signal.raw_signals.append(
            {"signal_type": "daily", "data_date": mon.isoformat()}
        )
        signal.raw_trigger_count = 2
        run.allowed_signal_count = run.signal_count = 2
        out, _ = reader["closing_signals"](run, [signal], {"A"})
        self.assertEqual(
            [r["kind"] for r in reader["watchlist"](out, mon, [row(fri)])],
            ["daily", "weekly"],
        )
        run.allowed_signal_count = run.signal_count = (
            0  # Already notified on a previous day.
        )
        repeated, _ = reader["closing_signals"](run, [row()], {"A"})
        self.assertEqual(
            reader["watchlist"](repeated, mon, [row(fri)])[0]["first"], fri.isoformat()
        )

    def test_audit_is_independent_of_visibility(self):
        now = dt.datetime(2025, 1, 6, 15, 32, tzinfo=CST)
        f, run, db = reader["brief"], completed_run(), Mock()
        with patch.dict(
            f.__globals__,
            {
                "session_dates": lambda *args: (mon, tue),
                "scheduled_run": lambda *args, **kwargs: run,
                "current_rows": lambda *args: ([row()], {"A"}),
                "missing_macro": lambda *args: [],
                "prior_signals": lambda *args: [],
            },
        ):
            db.scalar.side_effect = [object()]
            before = f(db, now)
            self.assertEqual(before["state"], "ready")
            self.assertEqual(before["quality"], "pending")
            self.assertEqual(len(before["watch"]), 1)
            self.assertEqual(
                set(before),
                {
                    "state",
                    "quality",
                    "watch",
                    "for_day",
                    "close_day",
                    "as_of",
                    "scanned",
                    "run_id",
                    "blocked_count",
                },
            )
            self.assertEqual(
                db.scalar.call_count, 1
            )  # No formal audit query before 17:50.
            db.scalar.side_effect = [object(), None]
            after = f(db, now.replace(hour=18))
            self.assertEqual(after["watch"], before["watch"])
            self.assertEqual(after["quality"], "warning")
            db.scalar.side_effect = [None]
            self.assertEqual(f(db, now)["state"], "unverified")
            run.status = "failed"
            self.assertEqual(f(db, now)["watch"], [])
            run.finished_at = None
            self.assertEqual(f(db, now)["state"], "waiting")

    def test_invalid_daily_source_is_reported_before_the_independent_audit(self):
        f, run, db, bad = reader["brief"], completed_run(), Mock(), row()
        bad.raw_signals[0]["signal_type"] = "volume_breakout_ma60"
        db.scalar.side_effect = [object()]
        with patch.dict(
            f.__globals__,
            {
                "session_dates": lambda *args: (mon, tue),
                "scheduled_run": lambda *args, **kwargs: run,
                "current_rows": lambda *args: ([bad], {"A"}),
                "missing_macro": lambda *args: [],
            },
        ):
            result = f(db, run.finished_at)
        self.assertEqual(result["state"], "unverified")
        self.assertEqual(result["issue"], "signal_source")
        self.assertEqual(result["watch"], [])

    def test_only_matching_scheduled_audit_gets_ok(self):
        f, run, db = reader["quality_status"], completed_run(), Mock()
        now = dt.datetime(2025, 1, 6, 17, 51, tzinfo=CST)
        db.scalar.return_value = SimpleNamespace(status="succeeded", finished_at=now)
        with patch.dict(
            f.__globals__, {"accepted_timer_run": lambda r, audit: r.run_id == 12}
        ):
            self.assertEqual(f(db, run, now), "ok")
            run.run_id = 13
            self.assertEqual(f(db, run, now), "warning")

    def test_prior_day_expires_at_close_even_if_new_run_is_missing(self):
        date_rule = reader["session_dates"]
        with (
            patch.object(
                calendar,
                "day_status",
                return_value=SimpleNamespace(is_known=True, is_open=True),
            ),
            patch.object(calendar, "previous_open_day", return_value=fri),
            patch.object(
                calendar,
                "next_open_days",
                side_effect=lambda _, d, _n: [mon if d == fri else tue],
            ),
            patch.object(calendar, "weekday_gaps", return_value=[]) as gaps,
        ):
            self.assertEqual(
                date_rule(None, dt.datetime(2025, 1, 6, 14, 59, tzinfo=CST)), (fri, mon)
            )
            self.assertEqual(
                date_rule(None, dt.datetime(2025, 1, 6, 15, 0, tzinfo=CST)), (mon, tue)
            )
            gaps.return_value = [mon]
            self.assertIsNone(
                date_rule(None, dt.datetime(2025, 1, 6, 17, 50, tzinfo=CST))
            )

    def test_missing_calendar_never_exposes_an_older_signal(self):
        with patch.object(
            calendar, "day_status", return_value=SimpleNamespace(is_known=False)
        ):
            b = reader["brief"](None, dt.datetime(2025, 1, 7, 10, tzinfo=CST))
        self.assertEqual(b["state"], "calendar")
        self.assertEqual(b["watch"], [])
