"""Only synthetic account histories are needed to exercise publication."""

import hashlib
import json
import runpy
import tempfile
import unittest
from copy import deepcopy
from itertools import accumulate
from pathlib import Path
from unittest.mock import patch

library = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "bin/qp-research-library")
)
DAYS = ["2025-01-31", "2025-02-03", "2025-02-28", "2025-03-03", "2025-03-31"]


def series(*changes):
    curve = list(accumulate(changes, initial=300000))
    losses = [(max(curve[: i + 1]), v) for i, v in enumerate(curve)]
    peak, trough = min(losses, key=lambda pair: pair[1] / pair[0])
    return {
        "net": curve[-1] - curve[0],
        "curve": curve[1:],
        "dd": round((peak - trough) / peak, 10),
        "drop": peak - trough,
    }


def trial(march_extra=0):
    # The first order (plan only) earns 560 gross, 540 net across Feb and Mar.
    # The shared March winner earns 480 vs 680 net. Other February P&L is 20
    # before a fee of 5. The fixed expenses fall on Jan 31 and Feb 28.
    base = series(-900, 0, -285, 390, 90)
    paths = {}

    def pair(name, first, second, third, last=90, original=base):
        extra = 0 if name.startswith("skip") else march_extra
        paths[name] = {
            "base": deepcopy(original),
            "plan": series(-900, first, second, third, last + extra),
        }

    pair("raw", 390, -185, 640)
    pair("trade", -10, -285, 580)
    pair("month", -10, -305, 640, original=series(-900, 0, -305, 390, 90))
    pair("joint", -10, -305, 580, original=paths["month"]["base"])
    pair("winner", 390, -185, 40, -10, series(-900, 0, -285, -10, -10))
    pair("bothWinner", -10, -305, 40, -10, series(-900, 0, -305, -10, -10))
    pair("netMonth", 0, -300, 640, original=series(-900, 0, -300, 390, 90))
    pair("netTrade", 0, -285, 590)
    pair("netJoint", 0, -300, 590, original=paths["netMonth"]["base"])
    pair("skip", 300, -280, 440, 95)
    pair("skipMonth", -10, -305, 440, 95, paths["month"]["base"])
    return {
        "month": "2025-02",
        "trade": {"week": DAYS[0], "code": "510300", "base": 0, "plan": 540},
        "winner": {"week": DAYS[2], "code": "510500", "base": 480, "plan": 680},
        "paths": paths,
    }


def drivers(case):
    raw = case["paths"]["raw"]
    return [
        {"result": dict(raw["plan" if i == 12 else "base"], label=f"d{i:02d}")}
        for i in range(16)
    ]


class DurabilityPublish(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "private.json"
        self.result = self.root / "durability.json"
        fields = {"dates": DAYS, "eligible": DAYS[1]}
        books = {
            book: {mode: trial() for mode in ("standard", "slip", "late", "both")}
            for book in ("base", "etf21", "etf30")
        }
        anchor = {
            **fields,
            "books": {
                book: {mode: drivers(c) for mode, c in modes.items()}
                for book, modes in books.items()
            },
        }
        self.pin = library["save"](self.root, "drivers.json", anchor)
        self.doc = {**fields, "version": 1, "reference": self.pin, "books": books}
        self.case = books["base"]["standard"]

    def config(self):
        data = json.dumps(self.doc).encode()
        self.source.write_bytes(data)
        return {
            "durability": str(self.source),
            "durabilitySha256": hashlib.sha256(data).hexdigest(),
        }

    def publish(self, **extra):
        return library["durability_report"](
            dict(self.config(), **extra), self.root, self.pin
        )

    def test_hashes_bind_source_and_published_curves(self):
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.publish(durabilitySha256="bad")
        pin = self.publish()
        self.assertEqual(json.loads(self.result.read_bytes()), self.doc)
        self.assertEqual(pin, hashlib.sha256(self.result.read_bytes()).hexdigest())
        with (self.root / "drivers.json").open("ab") as stream:
            stream.write(b" ")
        with self.assertRaisesRegex(ValueError, "source"):
            self.publish()

    def test_rejects_duplicate_fields_even_with_a_valid_digest(self):
        config = self.config()
        raw = b'{"version":1,' + self.source.read_bytes()[1:]
        self.source.write_bytes(raw)
        config["durabilitySha256"] = hashlib.sha256(raw).hexdigest()
        with self.assertRaisesRegex(ValueError, "duplicate"):
            library["durability_report"](config, self.root, self.pin)
        self.assertFalse(self.result.exists())

    def test_optional_catalog_requires_the_prior_report_and_both_keys(self):
        build = library["build"]
        (self.root / "SHA256SUMS").write_bytes(b"")
        old = {
            "stages": [],
            "combined": str(self.root),
            "combinedSha256": hashlib.sha256(b"").hexdigest(),
            "assumptions": "",
            "conclusion": "",
            "mechanics": "",
        }
        upstream = {
            key: ""
            for name in ("allocation", "etf", "seats", "drivers")
            for key in (name, name + "Sha256")
        }
        config = self.config()
        catalog = self.root / "catalog.json"
        with patch.dict(
            build.__globals__,
            STAGES=[],
            portfolio=lambda _: {},
            copy_docs=lambda *_: None,
            allocation=lambda *_: "",
            etf_report=lambda *_: "",
            seat_report=lambda *_: "",
            driver_report=lambda *_: self.pin,
        ):
            build(old | upstream, self.root)
            self.assertNotIn("durability", json.loads(catalog.read_bytes()))
            for missing in (
                config,
                upstream | {"durability": ""},
                upstream | {"durabilitySha256": ""},
            ):
                with self.assertRaisesRegex(ValueError, "durability config"):
                    build(old | missing, self.root)
            build(old | upstream | config, self.root)
            self.assertEqual(
                json.loads(catalog.read_bytes())["durability"],
                hashlib.sha256(self.result.read_bytes()).hexdigest(),
            )

    def test_tied_month_uses_the_first_maximum_and_cash_drop_follows_ratio(self):
        case = trial(240)
        check = library["durability_trial"]
        check(case, drivers(case), DAYS, DAYS[1])
        later = trial(241)
        with self.assertRaisesRegex(ValueError, "top month"):
            check(later, drivers(later), DAYS, DAYS[1])
        row = series(-30000, 330000, -40000, 20000, 20000)
        library["durability_curve"](row, DAYS)
        with self.assertRaisesRegex(ValueError, "drawdown"):
            library["durability_curve"](dict(row, drop=40000), DAYS)

    def test_same_event_uses_identical_paths_and_preserves_costs(self):
        c = self.case
        paths = c["paths"]
        c["winner"] = c["trade"]
        paths["winner"] = paths["trade"]
        paths["bothWinner"] = paths["joint"]
        self.publish()
        paths["trade"]["plan"] = paths["netTrade"]["plan"]
        with self.assertRaisesRegex(ValueError, "event fees"):
            self.publish()

    def test_rejects_rehashed_private_or_inconsistent_results(self):
        c = self.case
        paths = c["paths"]
        for obj, change in (
            (self.doc, {"reference": "bad"}),
            (self.doc, {"eligible": DAYS[0]}),
            (self.doc, {"dates": list(reversed(DAYS))}),
            (self.doc, {"version": True}),
            (self.doc["books"]["etf30"], {"late": None}),
            (c, {"private": {}}),
            (c["trade"], {"code": "51030x"}),
            (c["trade"], {"week": DAYS[1]}),
            (c["trade"], {"base": False}),
            (c["trade"], {"plan": 539}),
            (c["trade"], {"plan": 10**500}),
            (c["trade"], {"plan": "540"}),
            (c["winner"], {"plan": 680.001}),
            (c["winner"], {"base": 1}),
            (c, {"winner": c["trade"]}),
            (paths["skip"]["base"], {"curve": [1]}),
            (paths["skip"]["base"], {"net": float("inf")}),
            (paths["month"]["plan"], {"dd": float("nan")}),
            (paths["raw"], {"plan": paths["raw"]["base"]}),
            (paths["joint"], {"plan": paths["trade"]["plan"]}),
            (paths["joint"], {"plan": paths["month"]["plan"]}),
            (paths["bothWinner"], {"base": paths["winner"]["base"]}),
            (paths["netJoint"], {"plan": paths["netTrade"]["plan"]}),
            (paths["netMonth"], {"base": series(-900, 0, 0, 390, 90)}),
            (paths["skipMonth"], {"plan": paths["month"]["plan"]}),
            (paths["skip"], {"base": series(-800, 0, -285, 390, 90)}),
        ):
            with (
                self.subTest(field=next(iter(change))),
                patch.dict(obj, change),
                self.assertRaises(ValueError),
            ):
                self.publish()
        self.assertFalse(self.result.exists())
