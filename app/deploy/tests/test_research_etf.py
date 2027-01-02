"""Synthetic-only regression cases for the offline ETF study and aggregate publisher."""

import hashlib
import json
import runpy
import sys
import tempfile
import unittest
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
with patch.object(sys, "path", [str(ROOT), *sys.path]):
    from research.etf_capture.capture import market, path, trade_path
    from research.etf_capture.engine import (
        BOOKS,
        RULES,
        STRESS,
        fee,
        replay,
        schedule,
    )
    from research.etf_capture.sources import inputs

library = runpy.run_path(str(ROOT / "app/deploy/bin/qp-research-library"))


def tape():
    rows = []
    for i in range(43):
        day = (date(2025, 3, 1) + timedelta(days=i)).isoformat()
        quotes = {code: [D(10), D(12), D(9), D(10), D(10), D(10)] for code in "ABCD"}
        rows.append(
            {
                "date": day,
                "ready": 40,
                "leaders": [],
                "stocks": {},
                "etfs": quotes,
                "signals": {},
                "actions": {},
            }
        )
    rows[0]["signals"] = {"A": rows[0]["date"]}
    above = [{c: True for c in "ABCD"} for _ in rows]
    return rows, above


def run(rows, above, rule, stress="standard"):
    return replay(rows, schedule(rows), above, set(), "etf21", rule, stress)


class StudyTest(unittest.TestCase):
    def test_rejects_unpinned_inputs(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "SHA256SUMS").write_text("")
            with self.assertRaisesRegex(ValueError, "input list"):
                inputs(Path(folder))

    def test_same_week_rejection_is_not_a_later_buy(self):
        rows, above = tape()
        rows[0]["signals"] = {c: rows[0]["date"] for c in "DCBA"}
        rows[20]["signals"] = {"D": rows[0]["date"]}
        rows[21]["signals"] = {"D": rows[21]["date"]}
        a = run(rows, above, "fixed")
        self.assertEqual(
            [(r["code"], r["decision"]) for r in a.events],
            [
                ("A", "buy"),
                ("B", "buy"),
                ("C", "buy"),
                ("D", "etf_slots"),
                ("D", "buy"),
            ],
        )
        self.assertEqual(a.funds()[-1].start, 22)

    def test_first_close_is_not_a_realizable_peak(self):
        rows, above = tape()
        rows[1]["etfs"]["A"][3] = D(12)
        fixed = run(rows, above, "fixed").funds()[0]
        path = trade_path(fixed)
        self.assertEqual((fixed.end, path["peak"], path["back"]), (20, 0, 0))
        self.assertLess(path["loss"], 0)
        self.assertEqual(path["bucket"], "faded")

    def test_confirmation_uses_only_past_closes_and_preserves_opening_cash(self):
        rows, above = tape()
        rows[0]["signals"] = {c: rows[0]["date"] for c in "ABC"}
        rows[2]["etfs"]["A"][3] = D(11)
        above[3]["A"] = above[4]["A"] = False
        rows[4]["signals"] = {"D": rows[4]["date"]}
        rows[5]["etfs"]["A"][0] = D("9.60")
        account = run(rows, above, "weak")
        a = account.funds()[0]
        self.assertEqual((a.trigger, a.end, a.reason), (4, 5, "weak"))
        self.assertEqual(account.events[-1]["decision"], "etf_slots")
        self.assertLess(a.profit, 0)
        rows[5]["etfs"]["A"][3] = D(12)
        self.assertEqual(a.profit, run(rows, above, "weak").funds()[0].profit)
        self.assertEqual(run(rows, above, "weak", "delay").funds()[0].end, 6)
        partial = run(rows[:5], above[:5], "weak")
        self.assertIsNone(partial.funds()[0].end)
        self.assertEqual(partial.daily, account.daily[:4])

    def test_fade_requires_a_profitable_close_above_the_mean(self):
        rows, above = tape()
        above[2]["A"] = above[3]["A"] = False
        rows[2]["etfs"]["A"][3] = D(11)
        self.assertEqual(run(rows, above, "weak").funds()[0].end, 20)

    def test_confirming_on_day_19_cannot_delay_the_original_close(self):
        rows, above = tape()
        rows[17]["etfs"]["A"][3] = D(11)
        above[18]["A"] = above[19]["A"] = False
        x = run(rows, above, "weak", "delay").funds()[0]
        self.assertEqual((x.end, x.reason), (20, "day20"))

    def test_trailing_at_threshold_and_next_open(self):
        rows, above = tape()
        rows[1]["etfs"]["A"][3] = D(11)
        rows[2]["etfs"]["A"][3] = D("10.45")
        rows[3]["etfs"]["A"][0] = D("10.20")
        a = run(rows, above, "trail").funds()[0]
        self.assertEqual((a.trigger, a.end), (2, 3))
        rows[2]["etfs"]["A"][3] = D("10.451")
        self.assertNotEqual(run(rows, above, "trail").funds()[0].end, 3)

    def test_extension_must_be_known_before_the_original_exit(self):
        rows, above = tape()
        rows[20]["etfs"]["A"][3] = D(12)
        self.assertEqual(run(rows, above, "extend").funds()[0].end, 20)
        rows[19]["etfs"]["A"][3] = D(11)
        self.assertEqual(run(rows, above, "extend").funds()[0].end, 40)
        above[20]["A"] = above[21]["A"] = False
        a = run(rows, above, "extend").funds()[0]
        self.assertEqual((a.trigger, a.end, a.reason), (21, 22, "late_weak"))

    def test_splits_dividends_and_overnight_gaps_after_sale(self):
        rows, above = tape()
        rows[1]["actions"]["A"] = ["0.5", "0", "1", "official"]
        rows[2]["actions"]["A"] = ["0.2", "0", "1", "official"]
        for r in rows[2:]:
            r["etfs"]["A"] = [D(6), D(6), D(6), D(6), D(6), D(12)]
        q = run(rows, above, "fixed").funds()[0]
        self.assertEqual(q.cashflow, q.units * D(".1"))
        self.assertEqual(q.history[1].gross, D("1.22"))
        count = Counter({1: 1})
        self.assertEqual(
            path(rows, "A", 1, {1}, set(), (Counter(), count)), (D(".22"), 0, 0)
        )
        self.assertEqual(
            path(rows, "A", 1, {1, 2}, {2}, (Counter({2: 1}), count))[1], D(".22")
        )
        empty = market([], D(".10"), 0)
        self.assertIsNone(empty["capture"])
        self.assertIsNone(empty["neutral"])

    def test_large_opening_gap_does_not_use_later_prices_to_infer_entry(self):
        rows, above = tape()
        rows[1]["etfs"]["A"][0] = D("10.95")
        for low in (D("10.95"), D("9.50")):
            rows[1]["etfs"]["A"][2] = low
            with self.assertRaisesRegex(ValueError, "entry requires"):
                run(rows, above, "fixed")

    def test_locked_exit_does_not_create_cash(self):
        rows, above = tape()
        rows[2]["etfs"]["A"][3] = D(11)
        above[3]["A"] = above[4]["A"] = False
        rows[5]["etfs"]["A"][0] = D(9)
        with self.assertRaisesRegex(ValueError, "liquidity"):
            run(rows, above, "weak")
        self.assertEqual(fee(D(100), False, True, D(".0005")), D("5.05"))


def case(n):
    return {
        "label": "fixed",
        "curve": [300000.0] * n,
        "net": 0,
        "overhead": 0,
        "time_cost": 0,
        "gross": 0,
        "etf_gain": 0,
        "stock_gain": 0,
        "dd": 0,
        "drop": 0,
        "frictions": 0,
        "trades_etf": 0,
        "trades_stock": 0,
    }


class ReportTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dest = Path(folder.name)
        self.dates = [r["date"] for r in tape()[0][:39]]
        x = case(39)
        raw = json.dumps(
            {
                "version": 2,
                "periods": [
                    {
                        "dates": self.dates,
                        "scenarios": [x],
                        "comparison": {"etf21": [x], "etf30": [x]},
                    }
                ],
            }
        ).encode()
        (self.dest / "allocation.json").write_bytes(raw)
        self.anchor = hashlib.sha256(raw).hexdigest()
        empty = {
            "total": 40,
            "big": 0,
            "full": 0,
            "partial": 0,
            "denied": 0,
            "silent": 0,
            "capture": None,
            "neutral": None,
        }
        signals = {
            "total": 0,
            "mature": 0,
            "big": 0,
            "bought": 0,
            "slots": 0,
            "cash": 0,
            "net": 0,
        }
        waves = [
            {
                "threshold": k,
                "windows": [empty.copy() for _ in range(20)],
                "signals": signals.copy(),
            }
            for k in (8, 10, 15)
        ]
        zero = {
            "n": 0,
            "positive": 0,
            "reversed": 0,
            "peak": 0,
            "kept": 0,
            "back": 0,
            "loss": 0,
            "net": 0,
        }
        profits = {
            "all": zero.copy(),
            "groups": {z: zero.copy() for z in ("big", "faded", "other")},
            "open": 0,
            "marked": 0,
            "turn": {
                "n": 0,
                "better": 0,
                "worse": 0,
                "peak": 0,
                "signal": 0,
                "next": 0,
                "final": 0,
                "difference": 0,
            },
        }
        trials = {
            kind: [
                {
                    "result": dict(x, label=k),
                    "info": {
                        "buys": 0,
                        "extended": 0,
                        "signals": 0,
                        "reserve": 0,
                        "top": 0,
                    },
                    "impact": {
                        "common": 0,
                        "added": 0,
                        "displaced": 0,
                        "added_net": 0,
                        "displaced_net": 0,
                    },
                }
                for k in RULES
            ]
            for kind in STRESS
        }
        book = {"waves": waves, "profits": profits, "trials": trials}
        self.doc = {
            "version": 1,
            "dates": self.dates,
            "eligible": self.dates[0],
            "reference": self.anchor,
            "books": {k: json.loads(json.dumps(book)) for k in BOOKS},
        }

    def publish(self, pin=None):
        path = self.dest / "input"
        path.write_text(json.dumps(self.doc))
        cfg = {
            "etf": str(path),
            "etfSha256": pin or hashlib.sha256(path.read_bytes()).hexdigest(),
        }
        return library["etf_report"](cfg, self.dest, self.anchor)

    def test_blank_windows_are_not_zero_returns(self):
        self.assertEqual(
            self.publish(),
            hashlib.sha256((self.dest / "etf.json").read_bytes()).hexdigest(),
        )
        self.assertEqual(json.loads((self.dest / "etf.json").read_bytes()), self.doc)

    def test_resealed_errors_and_private_fields_cannot_be_published(self):
        data = self.doc["books"]["base"]
        a = data["waves"][1]
        b = data["profits"]
        c = data["trials"]["standard"][3]
        for obj, change in [
            (self.doc, {"reference": "a" * 64}),
            (self.doc, {"dates": self.dates[::-1]}),
            (a, {"threshold": 11}),
            (a["signals"], {"total": True}),
            (a["signals"], {"big": 1}),
            (a["windows"][1], {"capture": 0}),
            (a["windows"][2], {"total": 39}),
            (a["windows"][1], {"neutral": 0}),
            (a, {"windows": a["windows"][:-1]}),
            (b["turn"], {"difference": 0.05}),
            (b["all"], {"back": 1}),
            (b["groups"]["big"], {"positions": []}),
            (c["result"], {"gross": 1}),
            (c["result"], {"curve": [1] * 39}),
            (c["result"], {"dd": 0.01}),
            (c["impact"], {"added": 1}),
            (c["info"], {"top": float("nan")}),
            (c["info"], {"orders": []}),
            (data, {"source": "/private/ledger"}),
            (data["trials"], {"delay": []}),
        ]:
            with (
                self.subTest(change=change),
                patch.dict(obj, change),
                self.assertRaises(ValueError),
            ):
                self.publish()
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.publish("0" * 64)
        self.assertFalse((self.dest / "etf.json").exists())
