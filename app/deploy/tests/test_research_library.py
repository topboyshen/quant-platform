"""Private research publisher checks using only synthetic records."""

import hashlib
import runpy
import tempfile
import unittest
from pathlib import Path

library = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "bin/qp-research-library")
)


class LibraryTest(unittest.TestCase):
    def test_only_sealed_content_is_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            file = folder / "input"
            file.write_bytes(b"example")
            seal = hashlib.sha256(file.read_bytes()).hexdigest()
            (folder / "SHA256SUMS").write_text(f"{seal}  input\n")
            self.assertEqual(library["source"](folder, "input"), b"example")
            file.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "checksum"):
                library["source"](folder, "input")

    def test_records_must_reconcile_both_drawdowns_and_costs(self):
        row = {
            "model": "sample",
            "etf": 150000,
            "stocks": 149000,
            "reserve": 1000,
            "gross": -29000,
            "frictions": 100,
            "overhead": 300,
            "time_cost": 600,
            "net": -30000,
            "n": 2,
            "start": "a",
            "end": "b",
            "dd": 0.1,
            "drop": 30000,
            "account_dd": 0.098,
            "account_drop": 29400,
        }
        days = [("a", 300000, 300000), ("b", 270000, 270600)]
        check_path = library["check_path"]
        check_path(row, days)
        for key in ("dd", "account_drop", "net", "frictions", "etf", "n"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                check_path({**row, key: row[key] + 1}, days)
        with self.assertRaises(ValueError):
            check_path(row, [days[0], days[0]])
