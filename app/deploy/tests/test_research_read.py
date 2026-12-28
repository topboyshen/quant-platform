"""Session-brief rules using synthetic records, without a running database."""

import datetime as dt
import runpy
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from qp.signals.chain_base import CST, natural_batch_key

reader = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "reader/qp_research_read.py")
)
calendar = reader["calendar"]
fri, mon, tue = dt.date(2025, 1, 3), dt.date(2025, 1, 6), dt.date(2025, 1, 7)


def row(run, day):
    return {
        "trade_date": day,
        "run_id": run,
        "eligibility_run_id": str(run),
        "batch_key": natural_batch_key(day),
        "run_status": "success",
        "failed_count": 0,
        "decision_state": "allowed",
        "risk_state": "allowed",
        "data_status": "ok",
        "code": "A",
        "verdict": "eligible",
        "signal_state": "triggered",
        "expected_target_count": 1,
        "target_count": 1,
        "evaluated_count": 1,
        "universe_version": "v",
        "batch_universe": "v",
        "raw_trigger_count": 1,
        "raw_signals": [
            {"signal_type": "weekly", "detail": {"data_date": fri.isoformat()}}
        ],
    }


class ReadTest(unittest.TestCase):
    def test_same_weekly_event_is_not_new(self):
        event = {
            "event": ["A", "weekly", fri.isoformat()],
            "state": "pending",
            "expected_maturity_date": None,
        }
        a, b = row(1, fri), row(2, mon)
        watch = reader["watchlist"]
        self.assertEqual(watch([a, b], 2, [event])[0]["first"], fri.isoformat())
        self.assertEqual(watch([b], 2, [event])[0]["first"], mon.isoformat())
        self.assertEqual(watch([a, b], 2, []), [])
        self.assertEqual(watch([a, {**b, "risk_state": "blocked"}], 2, [event]), [])
        self.assertEqual(watch([a, {**b, "target_count": 9}], 2, [event]), [])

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
