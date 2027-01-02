"""Synthetic seat decisions, cash sequencing and rejection of inconsistent reports."""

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
    from research.etf_capture.engine import Candidate, Trade, replay, schedule
    from research.etf_seats.orders import RULES, STRESSES, Router, proposal, strength
    from research.etf_seats.study import charges, classify, run

library = runpy.run_path(str(ROOT / "app/deploy/bin/qp-research-library"))


def rows(n=46):
    return [
        {
            "date": (date(2025, 3, 1) + timedelta(days=i)).isoformat(),
            "signals": {},
            "leaders": [],
            "stocks": {},
            "actions": {},
            "ready": 40,
            "etfs": {
                code: [D(10), D(10), D(10), D(10), D(10), D(10)] for code in "ABCDE"
            },
        }
        for i in range(n)
    ]


def signal_data(at=6, n=46, loss=False):
    data = rows(n)
    data[0]["signals"] = {c: data[0]["date"] for c in "ABC"}
    data[at - 1]["signals"] = {"D": data[at - 1]["date"]}
    scores = [dict.fromkeys("ABCDE", D(0)) for _ in data]
    scores[at - 1]["D"] = D(".05")
    above = [dict.fromkeys("ABCDE", True) for _ in data]
    above[at - 1]["A"] = False
    if loss:
        data[at]["etfs"]["A"][0] = D("9.2")
    return (data, schedule(data), above, set()), scores


class OrdersTest(unittest.TestCase):
    def test_prior_close_only_and_code_tie(self):
        tape, scores = signal_data()
        tape[0][0]["signals"]["D"] = tape[0][0]["date"]
        scores[0]["C"] = D(".01")
        scores[0]["D"] = D(".02")
        scores[1]["B"] = D(".10")
        t = (tape[0], schedule(tape[0]), *tape[2:])
        acct, router = run(t, scores, "base", "switch", "standard")
        self.assertEqual([o["code"] for o in acct.events[:4]], list("DCAB"))
        self.assertEqual(acct.events[3]["decision"], "etf_slots")
        self.assertEqual(router.tickets, [])

    def test_sale_cash_and_seat_unavailable_until_next_open(self):
        tape, scores = signal_data()
        acct, router = run(tape, scores, "base", "switch", "standard")
        old, new = router.tickets[0]["old"], router.tickets[0]["new"]
        self.assertEqual((acct.trades[old].trigger, acct.trades[old].end), (5, 6))
        self.assertEqual((acct.trades[new].start, acct.trades[new].end), (7, 26))
        self.assertEqual(acct.events[3]["decision"], "etf_slots")
        self.assertEqual(acct.events[4]["cash_before"], acct.daily[5]["cash"])
        self.assertEqual(acct.trades[old].reason, "swap")
        self.assertEqual(acct.trades[new].reason, "day20")
        self.assertLess(acct.trades[old].profit, 0)
        fees = charges(tape[0], acct)
        self.assertAlmostEqual(
            fees["commission"] + fees["slippage"],
            float(acct.daily[-1]["frictions"]),
            places=2,
        )
        self.assertEqual(fees["stock_cost"], 0)

    def test_swap_thresholds_and_disjoint_exit_logic(self):
        for at, rule, gain, expect in (
            (5, "switch", ".05", False),
            (6, "switch", ".0499", False),
            (6, "switch", ".05", True),
            (6, "active", "0", False),
            (6, "active", ".0001", True),
            (17, "switch", ".05", True),
            (18, "switch", ".05", False),
            (18, "active", ".05", False),
            (18, "combined", ".05", True),
            (6, "wait", ".05", False),
            (18, "wait", ".05", True),
        ):
            with self.subTest(at=at, rule=rule, gain=gain):
                tape, scores = signal_data(at)
                scores[at - 1]["D"] = D(gain)
                _, r = run(tape, scores, "base", rule, "standard")
                self.assertEqual(bool(r.tickets), expect)
        with self.assertRaisesRegex(ValueError, "competing"):
            replay(*tape, "base", "trail", orders=Router("rank", scores, tape[2]))

    def test_weakest_eligible_not_youngest_and_no_repeat(self):
        def item(code):
            return Candidate(code, "week", False)

        funds = [
            Trade(item(c), i, 100, D(100), D(100))
            for c, i in zip("ABC", [1, 3, 5], strict=True)
        ]
        scores = dict(
            zip("ABCDE", map(D, ["-.1", "-.2", "-.3", ".05", ".05"]), strict=True)
        )
        above = {k: k in "DE" for k in scores}
        pick = proposal(9, funds, list(map(item, "ED")), scores, above, "direct")
        self.assertEqual((pick.old.item.code, pick.new.code), ("B", "D"))
        above["D"] = False
        scores["E"] = 0
        self.assertIsNone(
            proposal(9, funds, list(map(item, "ABCDE")), scores, above, "switch")
        )
        self.assertIsNone(proposal(9, funds[:2], [item("D")], scores, above, "switch"))

    def test_near_expiry_queue_wins_and_may_not_fill(self):
        tape, scores = signal_data(18)
        tape[1][19].append(Candidate("E", "interim", False))
        tape[1][21].append(Candidate("E", "next", False))
        scores[18]["E"] = D(".09")
        scores[20]["E"] = D(".17")
        acct, r = run(tape, scores, "base", "combined", "standard")
        self.assertEqual(len(r.tickets), 1)
        self.assertEqual(r.tickets[0]["due"], 21)
        self.assertEqual([x["code"] for x in acct.events[-2:]], ["D", "E"])
        self.assertTrue(all(p.reason == "day20" for p in acct.funds()))
        late, r = run(tape, scores, "base", "wait", "both")
        self.assertEqual(r.tickets[0]["due"], 22)
        self.assertEqual([x["code"] for x in late.events[-2:]], ["E", "D"])
        failed, r = run(*signal_data(loss=True), "base", "switch", "standard")
        self.assertEqual(failed.events[-1]["decision"], "stock_reserve")
        self.assertEqual(failed.trades[r.tickets[0]["old"]].reason, "swap")
        self.assertNotIn(r.tickets[0]["new"], failed.trades)

    def test_incomplete_candidate_kept_separate_from_failed_orders(self):
        for at, rule in ((6, "switch"), (18, "wait")):
            tape, scores = signal_data(at, n=at + 1)
            acct, router = run(tape, scores, "base", rule, "standard")
            labels = {r["id"]: {"day": r["day"], "gross": None} for r in acct.events}
            counts, tickets = classify(acct, router, labels)
            self.assertEqual(
                (counts["pending"], counts["failed"], counts["mature"]), (1, 0, 0)
            )
            self.assertEqual(tickets[0]["result"], "pending")

    def test_late_buy_and_first_rejection_classified_once(self):
        tape, scores = signal_data()
        acct, router = run(tape, scores, "base", "switch", "lag")
        labels = {r["id"]: {"day": r["day"], "gross": D(".1")} for r in acct.events[:4]}
        counts, _ = classify(acct, router, labels)
        self.assertEqual(
            (counts["big_first"], counts["big_prior"], counts["big_late"]), (3, 1, 1)
        )
        self.assertEqual(acct.trades[router.tickets[0]["new"]].start, 8)

    def test_warmup_and_adjusted_close(self):
        series = rows()
        series[20]["etfs"]["A"][5] = D(11)
        self.assertEqual(strength(series, 21)[20]["A"], D(".1"))
        with self.assertRaises(ValueError):
            strength(series, 20)
        series[1]["etfs"]["A"][5] = D(11)
        with self.assertRaisesRegex(ValueError, "adjustment"):
            strength(series, 21)
        del series[0]["etfs"]["A"]
        with self.assertRaisesRegex(ValueError, "incomplete"):
            strength(series, 21)

    def test_unconfirmed_open_stops_instead_of_assuming_liquidity(self):
        tape, scores = signal_data()
        tape[0][6]["etfs"]["A"][0] = D("9.05")
        with self.assertRaisesRegex(ValueError, "liquidity"):
            run(tape, scores, "base", "switch", "standard")
        tape, scores = signal_data()
        tape[0][7]["etfs"]["D"][0] = D("10.95")
        with self.assertRaisesRegex(ValueError, "liquidity"):
            run(tape, scores, "base", "switch", "standard")


def scenario(rule):
    result = {
        "label": rule,
        "gross": 0,
        "frictions": 0,
        "overhead": 0,
        "time_cost": 0,
        "curve": [300000, 300000],
        "etf_gain": 0,
        "stock_gain": 0,
        "net": 0,
        "dd": 0,
        "drop": 0,
        "trades_etf": 0,
        "trades_stock": 0,
    }
    info = dict.fromkeys(
        [
            "first",
            "prior",
            "same",
            "cash",
            "mature",
            "big_first",
            "big_prior",
            "big_same",
            "big_cash",
            "big_late",
            "swaps",
            "waits",
            "swap_buys",
            "wait_buys",
            "failed",
            "pending",
            "reserve",
            "commission",
            "volume",
            "slippage",
            "stock_cost",
            "stock_open",
            "stock_locked",
            "locked_gain",
        ],
        0,
    )
    diff = dict.fromkeys(
        ["added", "displaced", "added_net", "displaced_net", "common"], 0
    )
    return {"result": result, "info": info, "impact": diff, "ranked": diff.copy()}


class PublisherTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "input.json"
        dates = ["2025-01-02", "2025-01-03"]
        signals = dict.fromkeys(
            ["total", "mature", "big", "bought", "slots", "cash"], 0
        )
        anchor = {
            "result": scenario("fixed")["result"],
            "info": {"reserve": 0, "buys": 0},
        }
        item = {
            "waves": [{}, {"signals": signals}],
            "trials": {"standard": [anchor], "slip": [anchor]},
        }
        books = ("base", "etf21", "etf30")
        self.ref = library["save"](
            self.root,
            "etf.json",
            {"dates": dates, "eligible": dates[0], "books": dict.fromkeys(books, item)},
        )
        self.doc = {
            "version": 1,
            "dates": dates,
            "eligible": dates[0],
            "reference": self.ref,
            "books": {
                b: {k: [scenario(r) for r in RULES] for k in STRESSES} for b in books
            },
            "single": {
                "count": 1,
                "filled": 1,
                "better": 0,
                "lower": 0,
                "both": 0,
                "median": 0,
                "best": 0,
                "worst": 0,
                "cases": [
                    {"day": dates[0], "dd": 0, "drop": 0, "filled": True, "delta": 0}
                ],
            },
        }

    def publish(self, sha=None):
        raw = json.dumps(self.doc).encode()
        self.file.write_bytes(raw)
        return library["seat_report"](
            {
                "seats": str(self.file),
                "seatsSha256": sha or hashlib.sha256(raw).hexdigest(),
            },
            self.root,
            self.ref,
        )

    def test_publishes_only_expected_aggregate(self):
        digest = self.publish()
        out = self.root / "seats.json"
        self.assertEqual(hashlib.sha256(out.read_bytes()).hexdigest(), digest)
        self.assertEqual(json.loads(out.read_bytes()), self.doc)
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.publish("bad")

    def test_tampered_relationships_rejected_even_with_matching_digest(self):
        g = self.doc["books"]["base"]["standard"]
        for obj, key, val in [
            (self.doc, "reference", "x"),
            (g[0]["result"], "curve", [299999, 300000]),
            (g[1]["result"], "overhead", 1),
            (g[2]["info"], "mature", 1),
            (g[4]["info"], "swaps", 1),
            (g[2]["info"], "first", False),
            (g[2]["info"], "volume", 300),
            (g[5]["info"], "commission", 2),
            (g[6]["ranked"], "common", 1),
            (g[1]["info"], "reserve", -1),
            (self.doc["single"], "better", 1),
            (self.doc["single"]["cases"][0], "dd", -1),
        ]:
            with (
                self.subTest(key=key),
                patch.dict(obj, {key: val}),
                self.assertRaises(ValueError),
            ):
                self.publish()
        g[0]["raw_orders"] = []
        with self.assertRaisesRegex(ValueError, "fields"):
            self.publish()
