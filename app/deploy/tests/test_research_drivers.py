"""Synthetic, chronological tests for the offline ETF attribution report."""

import hashlib
import json
import runpy
import sys
import tempfile
import unittest
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
with patch.object(sys, "path", [str(ROOT), *sys.path]):
    from research.etf_capture.engine import BOOKS, Candidate, replay, schedule
    from research.etf_drivers.orders import (
        RANK,
        SCENARIOS,
        TRAIL,
        WAIT,
        Priority,
        first_attempts,
    )
    from research.etf_drivers.study import details

library = runpy.run_path(str(ROOT / "app/deploy/bin/qp-research-library"))


def tape(n):
    return [
        {
            "date": (date(2025, 3, 1) + timedelta(days=t)).isoformat(),
            "signals": {},
            "leaders": [],
            "stocks": {},
            "actions": {},
            "ready": 40,
            "etfs": {c: [D(10)] * 6 for c in "ABCDE"},
        }
        for t in range(n)
    ]


class Orders(unittest.TestCase):
    def test_cross_only_on_fifth_close_and_lag_leaves_stocks_alone(self):
        rows = tape(28)
        queue = [[] for _ in rows]
        fund, stock = Candidate("A", "week", False), Candidate("S", "day", True)
        queue[21] = [fund, stock]
        rows[20]["etfs"]["A"][3] = D(12)  # unadjusted data cannot confirm
        rows[24]["etfs"]["A"][5] = D(11)
        rows[25]["etfs"]["A"][5] = D(12)
        for lag in (0, 1):
            orders, records = first_attempts(rows, queue, True, lag)
            self.assertEqual(orders[21], [stock])
            self.assertEqual(orders[25 + lag], [fund])
            self.assertEqual(
                (records[0]["decision"], records[0]["attempt"]), (24, 25 + lag)
            )
            self.assertEqual(sum(map(len, orders)), 2)
        self.assertEqual(queue[21], [fund, stock])
        rows[24]["etfs"]["A"][5] = D(10)
        orders, records = first_attempts(rows, queue, True, 0)
        self.assertEqual(records[0]["state"], "expired")
        self.assertEqual(sum(map(len, orders)), 1)

    def test_final_window_counts_without_assuming_tomorrows_open(self):
        rows = tape(25)
        rows[20]["signals"] = {"A": rows[20]["date"], "B": rows[20]["date"]}
        rows[24]["etfs"]["B"][5] = D(11)
        orders, records = first_attempts(rows, schedule(rows), True, 0)
        self.assertFalse(any(orders))
        self.assertEqual([r["state"] for r in records], ["expired", "pending"])
        self.assertEqual(records[1]["decision"], 24)
        self.assertIsNone(records[1]["attempt"])
        with self.assertRaisesRegex(ValueError, "missing breakout history"):
            rows[19]["signals"] = {"C": rows[19]["date"]}
            first_attempts(rows, schedule(rows), True, 0)

    def test_priority_can_wait_for_strength_without_reordering_the_first_attempt(self):
        items = [Candidate(c, "week", c == "S") for c in "DES"]
        scores = [{"D": 1, "E": 2} for _ in range(22)]
        scores[19] = {"D": 3, "E": 0}
        above = [{"D": True, "E": True} for _ in scores]
        seats = (("A", 1), ("B", 5), ("C", 7))
        for mask, first in ((WAIT, "D"), (RANK | WAIT, "E")):
            policy = Priority(mask, scores, above)
            self.assertEqual(policy(19, items, seats)[0].code, first)
            self.assertEqual(policy.pending, (21, items[1]))
            self.assertEqual(policy(20, items, seats), items)
            self.assertEqual(policy(21, items[2:], seats), [items[1], items[2]])
            self.assertEqual(len(policy.tickets), 1)
            self.assertIsNone(policy.pending)

    def test_next_open_protection_does_not_unlock_the_same_open_for_orders(self):
        rows = tape(25)
        rows[0]["signals"] = {c: rows[0]["date"] for c in "ABC"}
        rows[18]["signals"] = {"D": rows[18]["date"]}
        rows[17]["etfs"]["A"][3] = D(11)
        rows[18]["etfs"]["A"][3] = D("10.45")
        rows[19]["etfs"]["A"][0] = D("10.20")
        scores = [dict.fromkeys("ABCDE", D(".1")) for _ in rows]
        above = [dict.fromkeys("ABCDE", True) for _ in rows]
        policy = Priority(TRAIL | WAIT, scores, above)
        orders, records = first_attempts(rows, schedule(rows), False, 0)
        acct = replay(rows, orders, above, set(), "base", "trail", prioritize=policy)
        old = acct.trades[rows[0]["date"] + "_A"]
        self.assertEqual((old.trigger, old.end, old.reason), (18, 19, "trail"))
        self.assertEqual(acct.events[3]["decision"], "etf_slots")
        self.assertEqual(acct.trades[rows[18]["date"] + "_D"].start, 21)
        info = details(rows, acct, records, policy)
        self.assertEqual(
            [info[k] for k in ("retries", "retry_buys", "protected")], [1, 1, 1]
        )
        self.assertEqual(info["stock_cost"], 0)
        self.assertEqual(info["volume"], float(old.units * D("70.2")))
        self.assertEqual(
            info["capital_days"], round(float(old.cost * (19 + 20 + 20 + 4)), 2)
        )


def path(mask):
    return {
        "result": {
            "label": f"d{mask:02d}",
            "curve": [289800],
            "gross": 0,
            "frictions": 0,
            "overhead": 5400,
            "time_cost": 4800,
            "net": -10200,
            "dd": 0.034,
            "drop": 10200,
            "etf_gain": 0,
            "stock_gain": 0,
            "trades_etf": 0,
            "trades_stock": 0,
        },
        "info": {
            "attempts": 135,
            "expired": 0,
            "pending": 0,
            "deferred": 0,
            "buys": 0,
            "retries": 0,
            "retry_buys": 0,
            "retry_pending": 0,
            "protected": 0,
            "capital_days": 0,
            "volume": 0,
            "commission": 0,
            "slippage": 0,
            "stock_cost": 0,
            "stock_open": 0,
            "stock_locked": 0,
            "locked_gain": 0,
            "reserve": -10200,
        },
    }


class Publish(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        days = ["2025-03-03"]
        fields = {"dates": days, "eligible": days[0]}
        seats = {
            **fields,
            "books": {
                book: {k: [path(0) for _ in range(3)] for k in ("standard", "slip")}
                for book in BOOKS
            },
        }
        self.anchor = library["save"](self.root, "seats.json", seats)
        self.doc = {
            **fields,
            "version": 1,
            "signals": 135,
            "reference": self.anchor,
            "books": {
                book: {k: [path(n) for n in range(16)] for k in SCENARIOS}
                for book in BOOKS
            },
        }

    def publish(self, sha=None):
        file = self.root / "private.json"
        data = json.dumps(self.doc).encode()
        file.write_bytes(data)
        config = {
            "drivers": str(file),
            "driversSha256": sha or hashlib.sha256(data).hexdigest(),
        }
        return library["driver_report"](config, self.root, self.anchor)

    def test_only_aggregate_published_with_the_linked_hash(self):
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.publish("bad")
        sha = self.publish()
        raw = (self.root / "drivers.json").read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), sha)
        self.assertEqual(json.loads(raw), self.doc)

    def test_reject_even_a_rehashed_document_with_mismatched_costs_and_clocks(self):
        rows = self.doc["books"]["etf21"]["standard"]
        for entry, key, value in (
            (self.doc, "signals", 134),
            (self.doc, "reference", "x"),
            (rows[0]["info"], "reserve", -10201),
            (rows[2]["info"], "capital_days", 1),
            (rows[3]["info"], "deferred", 1),
            (rows[3]["info"], "protected", 1),
            (rows[4]["info"], "volume", 500),
            (rows[8]["info"], "retry_pending", 1),
            (rows[12]["result"], "dd", 0.07),
            (rows[13]["info"], "commission", 2),
            (rows[14]["info"], "stock_open", 1),
            (rows[15]["result"], "label", "d01"),
            (rows[15], "private_key", "must not publish"),
        ):
            with (
                self.subTest(key=key),
                patch.dict(entry, {key: value}),
                self.assertRaises(ValueError),
            ):
                self.publish()
        self.assertFalse((self.root / "drivers.json").exists())
