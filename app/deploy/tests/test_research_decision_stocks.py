"""Decision centre stock evidence from synthetic, local-only source records."""

import datetime as dt
import hashlib
import json
import runpy
import stat
import struct
import tempfile
import unittest
from array import array
from pathlib import Path
from unittest.mock import patch

from qp.collect import qlib_incremental

reader = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "reader/decision_stocks.py")
)
publish = reader["publish"]


class StockEvidenceTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.qlib, self.inputs, self.out = (
            root / "qlib",
            root / "inputs",
            root / "daily.json",
        )
        (self.qlib / "calendars").mkdir(parents=True)
        self.inputs.mkdir()
        self.days = [str(dt.date(2026, 1, 1) + dt.timedelta(days=i)) for i in range(80)]
        (self.qlib / "calendars/day.txt").write_text("\n".join(self.days))
        (self.qlib / ".qlib-release").write_text(self.days[0])
        self.receipt = self.qlib / ".qlib-dolt-incremental.json"
        self.receipt.write_text(
            json.dumps({"sourceCommit": "a" * 32, "targetDate": self.days[-1]})
        )
        self.roster()

    def roster(self, offset=-6):
        lines = [
            ["published,code,industry"],
            ["date,symbol,weight"],
            ["published,code,name,conflict"],
        ]
        for i in range(2500):
            code = f"{i:06d}"
            lines[0].append(f"{self.days[-2]},{code},{'06' if i < 12 else '99'}")
            lines[1].append(f"{self.days[offset]},{code}.SZ,0.04")
            name = "ST警示" if i == 11 else f"公司{i}"
            lines[2].append(f"{self.days[-2]},{code},{name},{int(i == 10)}")
        receipt = []
        for file, rows in zip(reader["FILES"], lines, strict=True):
            raw = ("\n".join(rows) + "\n").encode()
            (self.inputs / file).write_bytes(raw)
            receipt.append(hashlib.sha256(raw).hexdigest() + "  " + file)
        (self.inputs / "SHA256SUMS").write_text("\n".join(receipt))

    @staticmethod
    def values(root, code, field, count, length):
        i = int(code)
        if field == "adjclose":
            return array("f", [100] * 74 + [100 + i] * 5 + [150])
        if field == "amount":
            return array("f", [19000 if i == 9 else 22000] * length)
        return array("f", [0 if field == "volume" and i == 8 else 1])

    def run_reader(self, values=None):
        with (
            patch.object(qlib_incremental, "valid_generation", return_value=True),
            patch.dict(publish.__globals__, {"values": values or self.values}),
        ):
            publish(self.qlib, self.inputs, self.out)
        return json.loads(self.out.read_bytes())

    def test_private_snapshot_rank_filter_and_dates(self):
        payload = self.run_reader()
        self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o640)
        self.assertEqual(payload["day"], self.days[-1])
        self.assertEqual(payload["snapshot"], self.days[-6])
        self.assertEqual(payload["published"], self.days[-2])
        self.assertEqual(len(payload["groups"]), 9)
        sector = payload["groups"][0]
        self.assertEqual(
            (sector["members"], sector["n"], sector["above"], sector["eligible"]),
            (12, 12, 12, 8),
        )
        self.assertEqual(sector["breadth"], 1)
        self.assertEqual(
            [p["code"] for p in sector["picks"]], ["000007", "000006", "000005"]
        )
        self.assertAlmostEqual(sector["picks"][0]["early"], 0.07)
        self.assertAlmostEqual(sector["picks"][0]["late"], 150 / 107 - 1)
        for row in payload["groups"][1:]:
            self.assertIsNone(row["breadth"])
            self.assertEqual(row["picks"], [])

    def test_no_substitutes_for_thin_or_gapped_groups(self):
        def gap(root, code, field, count, length):
            data = self.values(root, code, field, count, length)
            if int(code) < missing and field == "amount":
                data[0] = float("nan")
            return data

        missing = 1
        sector = self.run_reader(gap)["groups"][0]
        self.assertEqual((sector["eligible"], sector["picks"]), (7, []))
        missing = 5
        sector = self.run_reader(gap)["groups"][0]
        self.assertEqual(
            (sector["n"], sector["breadth"], sector["picks"]), (7, None, [])
        )

    def test_reject_recent_weights_and_modified_names(self):
        self.roster(offset=-5)
        with self.assertRaisesRegex(ValueError, "no_current_index"):
            self.run_reader()
        (self.inputs / "names.csv").write_text("incorrect")
        with self.assertRaisesRegex(ValueError, "receipt mismatch"):
            self.run_reader()
        self.assertFalse(self.out.exists())

    def test_bad_or_changing_generation_cannot_replace_a_previous_file(self):
        self.out.write_bytes(b"previous")
        with self.assertRaisesRegex(ValueError, "not verified"):
            publish(self.qlib, self.inputs, self.out)

        def raced(*args):
            if args[1] == "000007":
                self.receipt.write_text("{}")
            return self.values(*args)

        with self.assertRaisesRegex(ValueError, "changed while reading"):
            self.run_reader(raced)
        self.assertEqual(self.out.read_bytes(), b"previous")

    def test_strict_binary_window(self):
        folder = self.qlib / "features/sh600000"
        folder.mkdir(parents=True)
        path = folder / "amount.day.bin"
        path.write_bytes(struct.pack("<4f", 77, 1, 2, 3))
        self.assertEqual(
            list(reader["values"](self.qlib, "600000", "amount", 80, 2)), [2, 3]
        )
        path.write_bytes(struct.pack("<4f", 78, 1, 2, 3))
        with self.assertRaisesRegex(ValueError, "misaligned"):
            reader["values"](self.qlib, "600000", "amount", 80, 2)
