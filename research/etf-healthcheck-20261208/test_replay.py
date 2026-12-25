"""Small offline tests with synthetic dates, price bars and score values."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import replay_healthcheck as study
import snapshot_inputs


class HealthCheck(unittest.TestCase):
    def setUp(self):
        self.days = [(date(2026, 11, 16) + timedelta(days=i)).isoformat() for i in range(16)]
        self.rows = [{"code": str(i), "score": 10 - i} for i in range(10)]
        self.scores = {(5, day): self.rows for day in self.days}
        self.prices = {
            (day, str(i)): [100, 110 - i, 100, 110, 99, 110 - i] for day in self.days for i in range(10)
        }

    def result(self):
        return study.summarize(self.days, self.scores, self.prices, self.days[-1], 5)

    def test_missing_score_never_moves_original_anchor(self):
        del self.scores[5, self.days[0]]
        del self.scores[5, self.days[10]]
        result = self.result()
        self.assertEqual([p["score_date"] for p in result["periods"]], self.days[::5])
        self.assertEqual(
            [p["status"] for p in result["periods"]],
            ["missing_score", "complete", "missing_score", "pending"],
        )
        self.assertEqual(result["n_complete_nonoverlap"], 1)
        self.assertIn("single_period_degenerate_interval", result["reasons"])
        self.assertEqual(result["conclusion"], "不足以判断")

    def test_inclusive_exit_and_minimum_pool(self):
        self.scores[5, self.days[5]] = self.rows[:9]
        first, second, *_ = self.result()["periods"]
        self.assertEqual((first["entry_date"], first["exit_date"]), (self.days[1], self.days[5]))
        self.assertEqual(first["n_high"], 2)
        self.assertAlmostEqual(first["ic"], 1.0)
        self.assertEqual(second["status"], "too_few_eligible")

    def test_cutoff_excludes_future_prices_even_when_loaded(self):
        result = study.summarize(self.days, self.scores, self.prices, self.days[4], 5)
        self.assertEqual(result["rank_ic"]["ci95"], [None, None])
        self.assertEqual(result["periods"][0]["status"], "pending")

    def test_unapproved_calendar_digest_stops_before_reading_scores(self):
        with self.assertRaisesRegex(ValueError, "calendar is not the frozen one"):
            study.read_inputs({"through": study.BASELINE, "calendar": "2026-11-16\tt\n"})

    def test_incomplete_or_nonfinite_bar_is_not_an_observation(self):
        self.prices[self.days[1], "7"][0] = float("nan")
        self.prices[self.days[5], "8"][1] = None
        del self.prices[self.days[4], "9"]
        first = self.result()["periods"][0]
        self.assertEqual(first["missing"], ["7", "8", "9"])
        self.assertNotIn("ic", first)

    def test_flat_returns_have_no_information_coefficient(self):
        for row in self.rows:
            bar = self.prices[self.days[5], row["code"]]
            bar[1] = bar[-1] = 101
        self.assertEqual(self.result()["periods"][0]["status"], "undefined_rank_ic")

    def test_both_adjusted_prices_must_match_same_day_raw_prices(self):
        for day in (self.days[1], self.days[5]):
            for side in (0, 1):
                bar = self.prices[day, "0"]
                original = bar[side]
                for invalid in (original / 2, 0, -1, float("inf"), float("nan"), None):
                    with self.subTest(day=day, side=side, invalid=invalid):
                        bar[side] = invalid
                        first = self.result()["periods"][0]
                        self.assertEqual(first["status"], "incomplete_prices")
                        self.assertEqual(first["missing"], ["0"])
                        self.assertNotIn("net_excess", first)
                bar[side] = original

    def test_consistent_adjustments_can_change_between_sessions(self):
        self.prices[self.days[1], "0"][:2] = [120, 132.0000000001]
        self.prices[self.days[5], "0"][:2] = [140, 154]
        self.assertEqual(self.result()["periods"][0]["status"], "complete")

    def test_one_tick_rule_uses_raw_not_adjusted_prices(self):
        prev = [100, 100, 100, 100, 100, 100]
        self.assertEqual(study.tradability([99, 99, 110, 110, 110, 110], prev), (True, False))
        self.assertEqual(study.tradability([99, 99, 90, 90, 90, 90], prev), (True, True))

    def test_unfilled_budget_stays_in_cash_and_retained_positions_have_no_sell_cost(self):
        rows = [("A", 10, 40, True, False), ("B", 10, 9, False, True)]
        actual = study.portfolio(rows, study.RULES["costs"]["primary"])
        self.assertEqual((actual["n_unfilled"], actual["n_retained"], actual["sell_fee"]), (1, 1, 0))
        self.assertGreaterEqual(actual["cash"], 500_000)
        self.assertEqual(actual["retained_value"], actual["per_code"][1]["shares"] * 9)

    def test_archive_rejects_model_rank_and_time_drift(self):
        model = study.MODELS[5]
        day = self.days[0]
        payload = dict(
            model,
            universe=study.RULES["universe"]["fixed_pool"],
            generated_at=day + "T17:00:00+08:00",
            scores=[
                {"code": code, "eligible": True, "rank": i, "score": -i}
                for i, code in enumerate(model["eligible_codes"], 1)
            ],
        )
        self.assertEqual(len(study.score_rows(payload, 5, day)), 40)
        with self.assertRaises(ValueError):
            study.score_rows(dict(payload, model_sha256="x"), 5, day)
        with self.assertRaises(ValueError):
            study.score_rows(dict(payload, generated_at=self.days[1] + "T00:00:00+08:00"), 5, day)
        payload["scores"][2]["rank"] = 1
        with self.assertRaises(ValueError):
            study.score_rows(payload, 5, day)

    def test_bounded_readonly_capture_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db, calendar = root / "src.sqlite", root / "calendar.tsv"
            calendar.write_text("2026-11-16\tt\n")
            with closing(sqlite3.connect(db)) as conn:
                conn.executescript("""
                    CREATE TABLE adjust_factor(date,code,adj_open,adj_close);
                    CREATE TABLE bar(date,code,open,high,low,close);
                    INSERT INTO adjust_factor VALUES('2026-11-16','A',1,1), ('2026-11-17','A',1,2);
                """)
            original = db.read_bytes()
            dataset = snapshot_inputs.capture(db, root, calendar, study.ANCHOR)
            self.assertEqual(len(dataset["prices"]), 1)
            self.assertEqual(db.read_bytes(), original)
            (root / "src.sqlite-wal").touch()
            with self.assertRaisesRegex(ValueError, "sidecar"):
                snapshot_inputs.capture(db, root, calendar, study.ANCHOR)
            with self.assertRaises(FileExistsError):
                study.write_reports(root, {}, {})


if __name__ == "__main__":
    unittest.main()
