"""Small synthetic ledgers for the ETF durability experiment."""

import sys
import unittest
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
with patch.object(sys, "path", [str(ROOT), *sys.path]):
    from research.etf_capture.engine import Candidate, Trade
    from research.etf_durability.generate import omit
    from research.etf_durability.study import (
        event_deltas,
        largest_month,
        largest_trades,
        remove,
        summarize,
    )


class Durability(unittest.TestCase):
    def test_relative_contributions_and_ties(self):
        # Equal increments in Jan and Feb despite different ending equities.
        self.assertEqual(
            largest_month(
                ["2025-01-31", "2025-02-03", "2025-02-28"],
                [100, 95, 105],
                [110, 98, 125],
            ),
            "2025-01",
        )
        base = {"A": -30, "Z": -30, "B": 99}
        plan = {"B": 100, "C": 20}
        self.assertEqual(largest_trades(base, plan), ("A", "B"))
        self.assertEqual(
            largest_trades({}, {"C": D("5.002"), "A": D("5.001")}), ("C", "C")
        )

    def test_partial_month_overlap_preserves_costs(self):
        days = [
            {"day": "2025-01-31", "gross": 10, "nav": 300005},
            {"day": "2025-02-28", "gross": 50, "nav": 300035},
            {"day": "2025-03-03", "gross": 48, "nav": 300028},
        ]
        cost = [900, 1200, 1200]
        event = {"2025-01-31": (10, 5), "2025-02-28": (20, 20), "2025-03-03": (-2, -7)}
        self.assertEqual(remove(days, cost, event, "2025-02"), [299095, 298785, 298780])
        self.assertEqual(
            remove(days, cost, event, "2025-02", net=True), [299100, 298800, 298800]
        )
        self.assertEqual(remove(days, cost, {}, "2025-02"), [299105, 298795, 298788])

    def test_protection_uses_open_after_distribution_and_split(self):
        item = Candidate("A", "first", False)
        trade = Trade(
            item,
            1,
            200,
            D(1005),
            D(1000),
            cashflow=D(50),
            end=2,
            received=D(1195),
            reason="trail",
        )
        account = SimpleNamespace(
            trades={item.key: trade},
            legs=[
                {"id": item.key, "side": "buy", "delta": -1005, "shares": 100},
                {
                    "id": item.key,
                    "side": "action",
                    "day": "b",
                    "dividend_tax": 0,
                    "shares": 100,
                    "new_shares": 200,
                    "distribution": 50,
                },
                {"id": item.key, "side": "sell", "day": "b", "delta": 1195},
            ],
        )
        rows = [
            {},
            {"date": "a", "etfs": {"A": [10, 0, 0, 11]}},
            {"date": "b", "etfs": {"A": [6, 0, 0, 8]}},
        ]
        self.assertEqual(
            event_deltas(rows, account, item.key), {"a": (100, 95), "b": (150, 145)}
        )
        self.assertEqual(event_deltas(rows, account, "unfilled"), {})
        trade.end = None
        trade.value = D(1600)
        trade.received = None
        trade.reason = "open"
        account.legs.pop()
        self.assertEqual(event_deltas(rows, account, item.key)["b"], (550, 550))

    def test_skip_only_one_source_and_keep_other_order(self):
        a, b, c = (
            Candidate("A", "first", False),
            Candidate("A", "next", False),
            Candidate("B", "first", True),
        )
        original = [[], [a, c], [b]]
        self.assertEqual(omit(original, a.key), [[], [c], [b]])
        self.assertEqual(original[1], [a, c])
        with self.assertRaisesRegex(ValueError, "one ETF"):
            omit([[a], [a]], a.key)
        with self.assertRaisesRegex(ValueError, "one ETF"):
            omit(original, c.key)

    def test_drawdown_starts_at_initial_capital_and_uses_relative_peak(self):
        self.assertEqual(
            summarize(list(map(D, [270000, 500000, 460000])))["drop"], 30000
        )
        with self.assertRaisesRegex(ValueError, "insolvent"):
            summarize([D(0)])
