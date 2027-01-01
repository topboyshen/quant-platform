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
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from qp.collect import qlib_incremental
from qp.signals import stock_journal as tape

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
        (self.qlib.parent / ".tag").write_text(self.days[0])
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

    def journal_values(self, root, code, field, count, length):
        if length != 2:
            return self.values(root, code, field, count, length)
        quotes = {
            "open": [1.0, 1.02],
            "close": [1.01 if count == 80 else 1.03, 1.03],
            "volume": [2500, 3500],
            "factor": [0.1, 0.1],
            "amount": [22000, 24000],
            "adjclose": [10.10 if count == 80 else 10.30, 10.30],
        }
        return array("f", quotes[field])

    def journal(self):
        self.root = self.out.parent
        self.now = dt.datetime.fromisoformat(self.days[-1] + "T23:25:00+08:00")
        self.head = self.root / tape.HEAD
        self.head.write_bytes(b"0" * 64)
        self.head.chmod(0o640)
        self.first = self.root / f"stock-{self.days[-1]}.json"
        self.enterContext(
            patch.object(qlib_incremental, "valid_generation", return_value=True)
        )
        self.enterContext(
            patch.dict(
                publish.__globals__,
                {"clock": lambda: self.now, "values": self.journal_values},
            )
        )

    def freeze(self):
        publish(self.qlib, self.inputs, self.out, journal=True)
        return tape.read_journal(self.now, self.root)

    def advance(self):
        self.now += dt.timedelta(days=1)
        self.days.append(str(self.now.date()))
        (self.qlib / "calendars/day.txt").write_text("\n".join(self.days))
        self.receipt.write_text(
            json.dumps({"sourceCommit": "b" * 32, "targetDate": self.days[-1]})
        )

    def test_release_generation_publishes_ranking_with_release_revision(self):
        self.receipt.unlink()
        release = self.days[-1]
        (self.qlib / ".qlib-release").write_text(release)
        (self.qlib.parent / ".tag").write_text(release)
        with patch.dict(publish.__globals__, {"values": self.values}):
            publish(self.qlib, self.inputs, self.out)
        payload = json.loads(self.out.read_bytes())
        self.assertEqual(payload["day"], release)
        self.assertEqual(payload["revision"], release)
        tape.checked_panel(
            payload,
            dt.date.fromisoformat(release),
            dt.date.fromisoformat(self.days[-6]),
        )

    def test_release_generation_tag_or_date_mismatch_is_rejected(self):
        self.receipt.unlink()
        release = self.days[-1]
        (self.qlib / ".qlib-release").write_text(release)
        (self.qlib.parent / ".tag").write_text(self.days[0])
        with (
            patch.dict(publish.__globals__, {"values": self.values}),
            self.assertRaisesRegex(ValueError, "not verified"),
        ):
            publish(self.qlib, self.inputs, self.out)
        (self.qlib.parent / ".tag").write_text(release)
        (self.qlib / ".qlib-release").write_text(self.days[-2])
        (self.qlib.parent / ".tag").write_text(self.days[-2])
        with (
            patch.dict(publish.__globals__, {"values": self.values}),
            self.assertRaisesRegex(ValueError, "not verified"),
        ):
            publish(self.qlib, self.inputs, self.out)

    def test_release_generation_journal_uses_release_revision(self):
        self.journal()
        self.receipt.unlink()
        release = self.days[-1]
        (self.qlib / ".qlib-release").write_text(release)
        (self.qlib.parent / ".tag").write_text(release)
        (first,) = self.freeze()
        self.assertEqual(first["revision"], release)
        self.assertEqual(first["panel"]["revision"], release)

    def test_publication_tag_after_trade_date_covers_calendar_end(self):
        self.receipt.unlink()
        tag = (dt.date.fromisoformat(self.days[-1]) + dt.timedelta(days=2)).isoformat()
        (self.qlib / ".qlib-release").write_text(tag)
        (self.qlib.parent / ".tag").write_text(tag)
        with patch.dict(publish.__globals__, {"values": self.values}):
            publish(self.qlib, self.inputs, self.out)
        payload = json.loads(self.out.read_bytes())
        self.assertEqual(payload["day"], self.days[-1])
        self.assertEqual(payload["revision"], tag)
        tape.checked_panel(
            payload,
            dt.date.fromisoformat(self.days[-1]),
            dt.date.fromisoformat(self.days[-6]),
        )

    def test_publication_tag_after_trade_date_is_valid_for_journal(self):
        self.journal()
        self.receipt.unlink()
        tag = (dt.date.fromisoformat(self.days[-1]) + dt.timedelta(days=2)).isoformat()
        (self.qlib / ".qlib-release").write_text(tag)
        (self.qlib.parent / ".tag").write_text(tag)
        (first,) = self.freeze()
        self.assertEqual(first["day"], self.days[-1])
        self.assertEqual(first["revision"], tag)
        self.assertEqual(first["panel"]["revision"], tag)

    def test_delayed_generation_refreshes_display_without_journal(self):
        self.journal()
        self.now = self.now + dt.timedelta(days=1, hours=-7)
        publish(self.qlib, self.inputs, self.out, journal=True)
        self.assertEqual(tape.read_journal(self.now, self.root), [])
        self.assertEqual(self.head.read_bytes(), tape.GENESIS)
        self.assertEqual(list(self.root.glob("stock-*.json")), [])
        payload = json.loads(self.out.read_bytes())
        self.assertEqual(payload["day"], self.days[-1])
        self.assertEqual(payload["revision"], "a" * 32)

    def test_journal_never_backfills_or_replaces_first_evidence(self):
        self.journal()
        today = self.now
        for when in (
            today.replace(hour=6),
            today + dt.timedelta(hours=7),
            today + dt.timedelta(days=1, hours=-6),
        ):
            self.now = when
            self.assertEqual(self.freeze(), [])
            self.assertEqual(self.head.read_bytes(), tape.GENESIS)
        self.now = today
        (first,) = self.freeze()
        self.assertEqual(first["at"], today.isoformat())
        self.assertEqual(first["previous_day"], self.days[-2])
        self.assertEqual(first["panel"], json.loads(self.out.read_bytes()))
        self.assertEqual(set(first["bars"]), {"000007"})
        bar = first["bars"]["000007"]
        self.assertEqual(
            (bar["open"], bar["close"], bar["previous"]), (10200, 10300, 10100)
        )
        self.assertEqual(bar["status"], "ok")
        self.assertEqual(stat.S_IMODE(self.first.stat().st_mode), 0o640)
        self.assertEqual(stat.S_IMODE(self.head.stat().st_mode), 0o640)
        stamp = self.first.stat()
        self.receipt.write_text(
            json.dumps({"sourceCommit": "c" * 32, "targetDate": self.days[-1]})
        )
        self.out.write_text("stale")
        self.assertEqual(self.freeze(), [first])
        self.assertEqual(json.loads(self.out.read_bytes()), first["panel"])
        self.assertEqual(self.first.stat().st_ino, stamp.st_ino)
        self.assertEqual(self.first.stat().st_mtime_ns, stamp.st_mtime_ns)
        with self.assertRaises(ValueError):
            tape.read_journal(today - dt.timedelta(minutes=1), self.root)

    def test_no_ranking_still_covers_old_candidates_and_ex_dates(self):
        self.journal()
        (first,) = self.freeze()
        self.advance()
        self.roster(offset=-4)

        def action(*args):
            if args[2] == "factor":
                return array("f", [0.1, 0.2])
            return self.journal_values(*args)

        with patch.dict(publish.__globals__, {"values": action}):
            old, second = self.freeze()
        self.assertEqual(old, first)
        self.assertIsNone(second["panel"])
        self.assertEqual(second["prior"], qlib_incremental.checksum(first))
        bar = second["bars"]["000007"]
        self.assertEqual(bar["status"], "action")
        self.assertEqual((bar["open"], bar["close"]), (5100, 5150))
        self.assertAlmostEqual(bar["factor"], 0.2)
        self.assertAlmostEqual(bar["previous_factor"], 0.1)
        self.advance()
        for status in ("missing", "invalid"):

            def absent(*args, status=status):
                if args[2] == "close":
                    return array("f", [1, float("nan") if status == "missing" else -1])
                return self.journal_values(*args)

            with patch.dict(publish.__globals__, {"values": absent}):
                result = self.freeze()[-1]["bars"]["000007"]
            self.assertEqual(result["status"], status)
            self.assertIsNone(result["close"])
            self.advance()

    def test_concurrent_freeze_only_publishes_one_complete_date(self):
        self.journal()
        with ThreadPoolExecutor(2) as workers:
            futures = [workers.submit(self.freeze) for _ in range(2)]
            left, right = [f.result(timeout=10) for f in futures]
        self.assertEqual(left, right)
        self.assertEqual(len(left), 1)
        self.assertEqual(len(list(self.root.glob("stock-*.json"))), 1)

    def test_changed_qlib_generation_cannot_commit_an_entry(self):
        self.journal()

        def switched(*args):
            if args[-1] == 2:
                self.receipt.write_text("{}")
            return self.journal_values(*args)

        with (
            patch.dict(publish.__globals__, {"values": switched}),
            self.assertRaisesRegex(ValueError, "changed while reading"),
        ):
            self.freeze()
        self.assertEqual(self.head.read_bytes(), tape.GENESIS)
        self.assertFalse(self.first.exists())
        self.assertFalse(self.out.exists())

    def test_changed_price_or_adjustment_anchor_is_never_an_open(self):
        self.journal()
        self.freeze()
        self.advance()

        def conflict(*args):
            if args[-1] == 2:
                if args[2] == "close":
                    return array("f", [1.02, 1.03])
                if args[2] == "adjclose":
                    return array("f", [10.2, 10.3])
            return self.journal_values(*args)

        with patch.dict(publish.__globals__, {"values": conflict}):
            result = self.freeze()[-1]["bars"]["000007"]
        self.assertEqual(result["status"], "invalid")
        self.assertIsNone(result["open"])

    def test_incomplete_or_corrupt_tail_cannot_vanish(self):
        self.journal()
        self.freeze()
        self.advance()
        self.freeze()
        second = self.root / f"stock-{self.days[-1]}.json"
        for path in (self.head, second, self.first):
            hidden = path.with_suffix(".held")
            path.rename(hidden)
            with self.assertRaises(ValueError):
                self.freeze()
            hidden.rename(path)
            original = path.read_bytes()
            path.write_bytes(b"{}")
            with self.assertRaises(ValueError):
                self.freeze()
            path.write_bytes(original)
        old = json.loads(self.first.read_bytes())
        old["bars"]["000007"]["close"] = 9000
        self.first.write_text(json.dumps(old))
        with self.assertRaises(ValueError):
            self.freeze()

    def test_directory_errors_and_indirect_or_public_files_are_rejected(self):
        self.journal()
        with self.assertRaises(FileNotFoundError):
            tape.read_journal(self.now, self.root / "absent")
        self.freeze()
        with (
            patch("os.listdir", side_effect=PermissionError()),
            self.assertRaises(PermissionError),
        ):
            tape.read_journal(self.now, self.root)
        self.first.chmod(0o644)
        with self.assertRaises(ValueError):
            self.freeze()
        hidden = self.root / "private"
        self.first.rename(hidden)
        hidden.chmod(0o640)
        self.first.symlink_to(hidden)
        with self.assertRaises(OSError):
            self.freeze()
        with self.assertRaises(ValueError):
            publish(self.qlib, self.inputs, self.head)
        with self.assertRaises(ValueError):
            publish(self.qlib, self.inputs, self.first)

    def test_only_an_explicit_genesis_can_start_a_new_account(self):
        self.journal()
        self.head.unlink()
        with self.assertRaisesRegex(ValueError, "missing stock journal head"):
            self.freeze()
        self.head.write_bytes(b"1" * 64)
        self.head.chmod(0o640)
        with self.assertRaisesRegex(ValueError, "head mismatch"):
            self.freeze()
        self.head.write_bytes(tape.GENESIS)
        self.freeze()
        self.head.write_bytes(tape.GENESIS)
        with self.assertRaisesRegex(ValueError, "head mismatch"):
            self.freeze()

    def test_invalid_prices_and_time_are_rejected_even_if_rehashed(self):
        self.journal()
        (first,) = self.freeze()
        for update in (
            {"at": self.now.replace(hour=13).isoformat()},
            {"at": self.now.replace(tzinfo=None).isoformat()},
            {"previous_day": self.days[-1]},
            {"bars": {}},
            {"bars": {"000007": dict(first["bars"]["000007"], open=1)}},
            {"bars": {"000007": dict(first["bars"]["000007"], adjusted=True)}},
            {"bars": {"000007": dict(first["bars"]["000007"], factor=0.5)}},
            {"bars": {"000007": dict(first["bars"]["000007"], adjusted=10.6)}},
            {"bars": {"000007": dict(first["bars"]["000007"], status="missing")}},
            {"revision": "d" * 32},
        ):
            candidate = {**first, **update}
            self.first.write_text(json.dumps(candidate))
            self.head.write_text(qlib_incremental.checksum(candidate))
            with self.assertRaises(ValueError):
                self.freeze()
