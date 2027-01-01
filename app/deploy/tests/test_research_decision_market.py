"""Synthetic closing records, in-memory market tables and a temporary stock file."""

import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

with patch.object(
    sys, "path", [str(Path(__file__).resolve().parents[1] / "reader"), *sys.path]
):
    import decision_market as context
    import qp_research_read as reader


DAY = dt.date(2025, 6, 6)
NOW = dt.datetime.combine(DAY, dt.time(16), reader.CST)
DAYS = [
    day
    for i in reversed(range(91))
    if (day := DAY - dt.timedelta(days=i)).weekday() < 5
]
SECTORS = sorted(context.NAMES)


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.db = MagicMock()
        self.db.scalar.return_value = SimpleNamespace(level="normal")
        self.resolve = Mock(return_value=object())
        session = MagicMock()
        session.return_value.__enter__.return_value = self.db
        self.run = SimpleNamespace(
            run_id=7,
            decision_date=DAY,
            data_date=DAY,
            status="success",
            target_count=1,
            evaluated_count=1,
            signal_count=1,
            failed_count=0,
            allowed_signal_count=1,
            blocked_signal_count=0,
            finished_at=NOW,
        )
        signal = SimpleNamespace(
            run_id=7,
            decision_date=DAY,
            data_status="ok",
            code="510300",
            name="样本",
            raw_trigger_count=1,
            decision_state="allowed",
            risk_action="allowed",
            raw_signals=[{"signal_type": "daily", "data_date": str(DAY)}],
        )
        self.enterContext(
            patch.multiple(
                reader,
                Session=session,
                get_engine=Mock(),
                resolve_session=self.resolve,
                get_settings=Mock(return_value=SimpleNamespace(cookie_name="qp")),
                session_dates=Mock(return_value=(DAY, DAY + dt.timedelta(days=3))),
                scheduled_run=Mock(return_value=self.run),
                current_rows=Mock(return_value=([signal], {"510300"})),
                missing_macro=Mock(return_value=["vix"]),
                quality_status=Mock(return_value="pending"),
            )
        )
        self.market = self.enterContext(
            patch.object(context, "market", return_value={"day": str(DAY)})
        )
        self.client = self.enterContext(TestClient(reader.app))
        self.url = "/session?center=true"

    def test_center_uses_private_session_and_same_read_only_transaction(self):
        self.assertEqual(self.client.get(self.url).status_code, 401)
        self.resolve.assert_not_called()
        self.client.cookies.set("qp", "synthetic")
        self.resolve.return_value = None
        self.assertEqual(self.client.get(self.url).status_code, 401)
        self.assertEqual(self.client.post(self.url).status_code, 405)
        self.market.assert_not_called()
        self.resolve.return_value = object()
        self.db.reset_mock()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        self.assertIn(
            "REPEATABLE READ, READ ONLY", str(self.db.execute.call_args.args[0])
        )
        self.db.commit.assert_not_called()
        result = response.json()
        self.assertEqual(result["quality"], "pending")
        self.assertEqual(result["risk"], "normal")
        self.assertTrue(result["macro_incomplete"])
        self.assertEqual(result["market"], {"day": str(DAY)})
        self.market.assert_called_once()
        db, now, day = self.market.call_args.args
        self.assertIs(db, self.db)
        self.assertEqual(
            (now.isoformat(timespec="seconds"), day), (result["as_of"], DAY)
        )

    def test_existing_view_and_failed_or_pending_runs_do_not_load_market(self):
        self.client.cookies.set("qp", "synthetic")
        for url in ("/session", "/session?center=false"):
            result = self.client.get(url).json()
            self.assertEqual(len(result["watch"]), 1)
            self.assertTrue({"market", "risk", "macro_incomplete"}.isdisjoint(result))
        self.run.status = "failed"
        self.assertEqual(self.client.get(self.url).json()["state"], "unverified")
        self.run.finished_at = None
        self.assertEqual(self.client.get(self.url).json()["state"], "waiting")
        self.market.assert_not_called()

    def test_market_failure_preserves_verified_signals(self):
        self.client.cookies.set("qp", "synthetic")
        original = self.client.get("/session").json()
        self.market.side_effect = RuntimeError("missing optional evidence")
        with self.assertLogs(reader.__name__, level="ERROR"):
            answer = self.client.get(self.url).json()
        self.assertIsNone(answer["market"])
        self.assertEqual(answer["state"], "ready")
        self.assertEqual(answer["watch"], original["watch"])


def stock_file():
    picks = [
        {
            "code": f"60000{i}",
            "name": "样本",
            "early": 0.1 - i / 100,
            "late": -0.01,
            "private": "omit",
        }
        for i in range(3)
    ]
    return {
        "version": 1,
        "day": str(DAY),
        "published": str(DAYS[-2]),
        "snapshot": str(DAYS[-6]),
        "revision": "a" * 32,
        "groups": [
            {
                "code": code,
                "members": 10,
                "n": 8,
                "above": 6,
                "eligible": 8 if i == 0 else 0,
                "breadth": 0.75,
                "picks": picks if i == 0 else [],
            }
            for i, code in enumerate(SECTORS)
        ],
    }


class MarketTest(unittest.TestCase):
    def setUp(self):
        self.path = (
            Path(self.enterContext(tempfile.TemporaryDirectory())) / "stocks.json"
        )
        self.enterContext(patch.object(context, "STOCKS", self.path))
        self.path.write_text(json.dumps(stock_file()))
        os.utime(self.path, (NOW.timestamp() - 1, NOW.timestamp() - 1))

    def fixture(self):
        # Run the actual calendar, as-of, volume and origin filters without a server.
        engine = create_engine(
            "sqlite://",
            execution_options={
                "schema_translate_map": {"market": None, "signals": None}
            },
        )
        self.addCleanup(engine.dispose)
        self.db = self.enterContext(Session(engine))
        sql = self.db.connection().exec_driver_sql
        sql("CREATE TABLE trading_day (origin TEXT, date TEXT, is_open INTEGER)")
        sql(
            "CREATE TABLE market_summary (origin TEXT, trade_date TEXT, updated_at TEXT, data TEXT, generated_at TEXT)"
        )
        sql(
            "CREATE TABLE rotation_shadow_bar (code TEXT, trade_date TEXT, updated_at TEXT, close REAL, volume REAL)"
        )
        # One spare session prevents a missing weekday from merely shortening the panel.
        dates = [str(DAYS[0] - dt.timedelta(days=3)), *map(str, DAYS)]
        sql("INSERT INTO trading_day VALUES ('qp', ?, 1)", [(d,) for d in dates])
        sql(
            "INSERT INTO rotation_shadow_bar VALUES (?, ?, ?, 100, 1)",
            [
                (code, d, d)
                for code in [*SECTORS, context.BENCH]
                for d in reversed(dates)
            ],
        )
        self.summary = {
            "ok": True,
            "date": str(DAY),
            "breadth": {"up": 5, "down": 4, "flat": 1, "total": 10},
            "coverage": {"valid": 10, "invalid": 1, "eligible": 11},
        }
        sql(
            "INSERT INTO market_summary VALUES ('qp', ?, ?, ?, ?)",
            (
                str(DAY),
                str(DAY),
                json.dumps(self.summary),
                (NOW - dt.timedelta(seconds=10)).isoformat(),
            ),
        )
        return sql

    def test_last_five_comparisons_use_each_60_day_window_and_require_today(self):
        self.assertEqual(context.BENCH, "510300")
        prices = {k: [100.0] * 65 for k in [*SECTORS, context.BENCH]}
        prices[context.BENCH][-5:] = [101, 103, 102, 104, 105]
        a, b, c = SECTORS[:3]
        prices[a][-5:] = [102, 103, 103, 103, 106]  # strict wins on 1, 3, 5
        prices[b][-5:] = [103, 104, 105, 106, 105]  # four wins but not today
        prices[c][-5:] = [100, 101, 101, 105, 107]  # highest return but two wins
        out = context.compare(prices)
        self.assertAlmostEqual(out["ret"], 0.05)
        self.assertAlmostEqual(out["gap"], 105 / (6015 / 60) - 1)
        self.assertEqual(len(out["sectors"]), 9)
        self.assertEqual(
            [(r["code"], r["days"], r["strong"]) for r in out["sectors"][:3]],
            [(c, 2, False), (a, 3, True), (b, 4, False)],
        )

    def test_calendar_gap_or_missing_close_blocks_all_rankings(self):
        sql = self.fixture()
        complete = context.market(self.db, NOW, DAY)
        self.assertEqual(len(complete["prices"]["sectors"]), 9)
        self.assertEqual(complete["breadth"]["valid"], 10)
        self.assertEqual(complete["stocks"]["groups"][SECTORS[0]]["eligible"], 8)
        for date in (DAYS[-8], DAY):
            sql("DELETE FROM trading_day WHERE date = ?", (str(date),))
            result = context.market(self.db, NOW, DAY)
            self.assertIsNone(result["prices"])
            self.assertIsNone(result["stocks"])
            self.assertEqual(result["breadth"], complete["breadth"])
            sql("INSERT INTO trading_day VALUES ('qp', ?, 1)", (str(date),))
        sql("DELETE FROM trading_day WHERE date < ?", (str(DAYS[1]),))
        self.assertIsNone(context.market(self.db, NOW, DAY)["prices"])

    def test_relative_outperformance_below_moving_average_is_not_strength(self):
        prices = {k: [100.0] * 65 for k in [*SECTORS, context.BENCH]}
        prices[context.BENCH][-5:] = [90] * 5
        prices[SECTORS[0]][-5:] = [95] * 5
        row = next(
            r for r in context.compare(prices)["sectors"] if r["code"] == SECTORS[0]
        )
        self.assertLess(row["gap"], 0)
        self.assertEqual(row["days"], 0)
        self.assertFalse(row["strong"])

    def test_one_invalid_bar_prevents_partial_sector_ranking(self):
        sql = self.fixture()
        for change in ("volume=0", "close=0", "close=49", "updated_at='2025-06-07'"):
            with self.subTest(change=change), self.db.begin_nested() as savepoint:
                sql(
                    f"UPDATE rotation_shadow_bar SET {change} WHERE code=? AND trade_date=?",
                    (SECTORS[-1], str(DAYS[-12])),
                )
                result = context.market(self.db, NOW, DAY)
                self.assertIsNone(result["prices"])
                self.assertIsNone(result["stocks"])
                savepoint.rollback()
        sql(
            "DELETE FROM rotation_shadow_bar WHERE code=? AND trade_date=?",
            (context.BENCH, str(DAY)),
        )
        self.assertIsNone(context.market(self.db, NOW, DAY)["prices"])

    def test_missing_or_misdated_summary_never_unlocks_stocks(self):
        sql = self.fixture()
        for change in (
            "updated_at='2025-06-07'",
            "origin='legacy'",
            "trade_date='2025-06-05'",
        ):
            with self.db.begin_nested() as savepoint:
                sql(f"UPDATE market_summary SET {change}")
                result = context.market(self.db, NOW, DAY)
                self.assertIsNone(result["breadth"])
                self.assertIsNone(result["stocks"])
                self.assertIsNotNone(result["prices"])
                savepoint.rollback()
        summary = self.summary
        self.assertIsNone(context.breadth(["invalid"], DAY))
        for bad in (
            {"date": str(DAYS[-2])},
            {"ok": False},
            {"breadth": summary["breadth"] | {"flat": True}},
            {"breadth": summary["breadth"] | {"total": 11}},
            {"coverage": summary["coverage"] | {"invalid": 0}},
        ):
            self.assertIsNone(context.breadth(summary | bad, DAY))

    def test_earlier_generation_and_future_publications_are_not_current(self):
        self.fixture()
        for delta in (-60, 60):
            ts = NOW.timestamp() + delta
            os.utime(self.path, (ts, ts))
            self.assertIsNone(context.market(self.db, NOW, DAY)["stocks"])

    def test_dated_membership_and_private_fields(self):
        panel = context.stock_panel(self.path, DAYS)
        self.assertEqual(set(panel["groups"]), set(SECTORS))
        self.assertNotIn("revision", panel)
        self.assertNotIn("private", panel["groups"][SECTORS[0]]["picks"][0])
        for override in (
            {"day": str(DAYS[-2])},
            {"published": str(DAY)},
            {"snapshot": str(DAYS[-5])},
            {"snapshot": str(DAY - dt.timedelta(days=76))},
            {"published": str(DAY - dt.timedelta(days=367))},
            {"revision": "invalid"},
            {"revision": str(DAY - dt.timedelta(days=1))},
            {"version": True},
            {"snapshot": DAYS[-6].strftime("%Y%m%d")},
        ):
            with self.subTest(override=override):
                self.path.write_text(json.dumps(stock_file() | override))
                self.assertIsNone(context.stock_panel(self.path, DAYS))
        accepted = stock_file()
        accepted["revision"] = str(DAY)
        self.path.write_text(json.dumps(accepted))
        self.assertEqual(
            set(context.stock_panel(self.path, DAYS)["groups"]), set(SECTORS)
        )
        accepted["revision"] = str(DAY + dt.timedelta(days=2))
        self.path.write_text(json.dumps(accepted))
        self.assertEqual(
            set(context.stock_panel(self.path, DAYS)["groups"]), set(SECTORS)
        )

    def test_bad_files_do_not_remove_valid_market_evidence(self):
        self.fixture()
        source = stock_file()
        link = self.path.with_suffix(".link")
        link.symlink_to(self.path)
        self.assertIsNone(context.stock_panel(link, DAYS))
        with patch.object(Path, "stat", side_effect=PermissionError):
            self.assertIsNone(context.stock_panel(self.path, DAYS))
        self.path.unlink()
        self.assertIsNone(context.stock_panel(self.path, DAYS))
        picks = source["groups"][0]["picks"]
        for override in (
            {"above": 9},
            {"breadth": 0.7},
            {"eligible": 7},
            {"code": SECTORS[1]},
            {"picks": {}},
            {"picks": picks[:2]},
            {"picks": picks[::-1]},
            {"picks": [picks[0]] * 3},
            {"picks": [picks[0] | {"late": float("inf")}, *picks[1:]]},
            {"picks": [picks[0] | {"early": True}, *picks[1:]]},
            {"picks": [picks[0] | {"name": "\ud800"}, *picks[1:]]},
        ):
            doc = stock_file()
            doc["groups"][0].update(override)
            self.path.write_text(json.dumps(doc))
            self.assertIsNone(context.stock_panel(self.path, DAYS), override)
        for damaged in ("{", json.dumps(source) + " " * 32768):
            self.path.write_text(damaged)
            result = context.market(self.db, NOW, DAY)
            self.assertIsNone(result["stocks"])
            self.assertIsNotNone(result["prices"])
            self.assertIsNotNone(result["breadth"])
