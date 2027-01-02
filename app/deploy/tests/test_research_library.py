"""Private research publisher checks using only synthetic records."""

import csv
import gzip
import hashlib
import json
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

library = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "bin/qp-research-library")
)


class AllocationTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = self.folder / "replay.json"
        self.case = {
            "label": "costs",
            "gross": 120,
            "frictions": 20,
            "overhead": 40,
            "time_cost": 10,
            "stock_gain": -100,
            "etf_gain": 200,
            "trades_stock": 1,
            "trades_etf": 2,
            "net": 50,
            "curve": [270000, 305000, 300050],
            "dd": 0.1,
            "drop": 30000,
        }
        self.doc = {
            "version": 1,
            "capital": 300000,
            "etf_limit": 210000,
            "stock_limit": 90000,
            "limitations": "synthetic",
            "source": "fixture",
            "assumptions": "fees",
            "periods": [
                {
                    "label": str(year),
                    "dates": [f"{year}-01-0{i}" for i in (6, 7, 8)],
                    "scenarios": [self.case],
                }
                for year in (2026, 2025)
            ],
        }

    def publish(self, pin=None):
        raw = json.dumps(self.doc).encode()
        self.path.write_bytes(raw)
        return library["allocation"](
            {
                "allocation": str(self.path),
                "allocationSha256": pin or hashlib.sha256(raw).hexdigest(),
            },
            self.folder,
        )

    def test_initial_peak_and_largest_percentage_loss(self):
        pin = self.publish()
        self.assertEqual(
            pin,
            hashlib.sha256((self.folder / "allocation.json").read_bytes()).hexdigest(),
        )
        self.case.update(curve=[320000, 280000, 300050], dd=0.125, drop=40000)
        self.assertNotEqual(pin, self.publish())

    def with_comparison(self):
        self.doc["version"] = 2
        labels = ("全成本", "每月千元成本", "预留期末卖出费", "限制成长")
        for period in self.doc["periods"]:
            period["scenarios"] = [
                dict(self.case, label=label) for label in (*labels, "除权核清假设")
            ]
            # Separately rounded turnover and fees would overstate the gain by a fen.
            pure = dict(
                self.case,
                gross=120.007,
                frictions=20.003,
                stock_gain=0,
                trades_stock=0,
                etf_gain=100.004,
            )
            period["comparison"] = {
                "etf21": [dict(pure, label=k) for k in labels],
                "etf30": [dict(pure, label=k) for k in labels],
                "retry": dict(self.case, label="仅跌停顺延"),
                "both": dict(self.case, label="核清除权并顺延"),
                "impact": {
                    "actions": 1,
                    "limits": 0,
                    "marked": -100,
                    "sold": -20,
                    "added": 2,
                    "added_net": -90,
                    "displaced": 1,
                    "displaced_net": -10,
                },
            }
        return self.doc["periods"][0]["comparison"]

    def test_publishes_only_balanced_like_for_like_comparisons(self):
        self.with_comparison()
        self.publish()
        saved = json.loads((self.folder / "allocation.json").read_bytes())
        self.assertEqual(saved, self.doc)

    def test_rejects_crossed_budgets_unbalanced_exits_and_private_details(self):
        c = self.with_comparison()
        for obj, change in (
            (c, {"trades": []}),
            (c, {"etf21": c["etf21"][:-1]}),
            (c, {"etf30": c["etf30"][::-1]}),
            (c["etf21"][0], {"trades_stock": 1}),
            (c["etf21"][0], {"gross": 120.008, "etf_gain": 100.005}),
            (c["etf30"][1], {"trades_etf": 1}),
            (c["etf30"][2], {"curve": [270000, 304000, 300050]}),
            (c["both"], {"time_cost": 9, "overhead": 41}),
            (c["retry"], {"label": "different"}),
            (c["impact"], {"sold": -21}),
            (c["impact"], {"limits": True}),
            (c["impact"], {"added": 0}),
            (c["impact"], {"private": "hidden"}),
        ):
            with (
                self.subTest(change=change),
                patch.dict(obj, change),
                self.assertRaises(ValueError),
            ):
                self.publish()
        self.assertFalse((self.folder / "allocation.json").exists())

    def test_rejects_corruption_and_unreviewed_fields(self):
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.publish("0" * 64)
        for change in (
            {"drop": 1},
            {"dd": -0.1},
            {"net": 60},
            {"trades_stock": -1},
            {"time_cost": 0},
            {"gross": 121},
            {"curve": [300050]},
            {"curve": [float("nan"), 270000, 300050]},
            {"curve": [270000, 305000, 300060]},
            {"private_inputs": ["hidden"]},
        ):
            with (
                self.subTest(change=change),
                patch.dict(self.case, change),
                self.assertRaises(ValueError),
            ):
                self.publish()
        with (
            patch.dict(self.doc, {"etf_limit": 300000}),
            self.assertRaisesRegex(ValueError, "limits"),
        ):
            self.publish()
        with (
            patch.dict(self.doc["periods"][0], {"dates": ["2026-01-06"] * 3}),
            self.assertRaisesRegex(ValueError, "dates"),
        ):
            self.publish()
        self.assertFalse((self.folder / "allocation.json").exists())


class LibraryTest(unittest.TestCase):
    def test_web_and_local_reports_match_the_published_stages(self):
        frontend = Path(__file__).resolve().parents[2] / "frontend"
        pages = frontend / "src/views/research"
        catalog = json.loads((pages / "reportPages.json").read_text(encoding="utf-8"))
        scripts = json.loads((frontend / "package.json").read_text(encoding="utf-8"))["scripts"]
        self.assertEqual(list(catalog["studies"]), library["STAGES"])
        reports = catalog["accounts"] | catalog["studies"]
        self.assertEqual({k[7:] for k in scripts if k.startswith("export:")}, set(reports))
        for key, report in reports.items():
            self.assertEqual(scripts[f"export:{key}"], f"node scripts/export-research.mjs {key}")
            self.assertTrue((pages / (report["component"] + ".vue")).is_file(), key)

    def test_offline_study_inputs_and_archives(self):
        tool = runpy.run_path(str(Path(__file__).resolve().parents[3] / "tools/study.py"))
        self.assertEqual(tool["STAGES"], library["STAGES"][2:])
        env = {k: str(self.folder / k) for k in ("FROZEN", "STOCKS", "TRADING", "OUT")}
        env.update(HTML=env["OUT"] + "/view.html", PARENT=str(self.folder / "sealed/report.json.gz"))
        for k in ("PIN", "TRADING_PIN", "STOCK_PIN", "INDUSTRY_ROOT", "PARENT_PIN", "LEADERS_PIN", "TRADES_PIN"):
            env[k] = k
        for stage in tool["STAGES"]:
            args = tool["arguments"](stage, env)
            self.assertEqual("--parent" in args, stage != "leaders")
            self.assertEqual("--leaders-sha256" in args, stage == "rotation")
            self.assertEqual("--trades-sha256" in args, stage not in ("leaders", "persistence"))
        for key in ("HTML", "OUT"):
            with self.assertRaisesRegex(SystemExit, "outside"):
                tool["arguments"]("persistence", {**env, key: str(self.folder / "sealed/new.html")})
        same = str(self.folder / "output.html")
        with self.assertRaisesRegex(SystemExit, "HTML"):
            tool["arguments"]("leaders", {**env, "OUT": same, "HTML": same})
        with self.assertRaisesRegex(SystemExit, "LEADERS_PIN"):
            tool["arguments"]("rotation", {**env, "LEADERS_PIN": ""})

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

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.results = self.folder / "results"
        self.results.mkdir()
        period = {"band": "sample", "start": "2025-01-02", "end": "2025-12-02"}
        scenario = {**period, "model": "core", "end": "2026-01-02"}
        self.summary = {
            **scenario,
            "etf": 147000,
            "stocks": 147000,
            "reserve": 6000,
            "gross": -25700,
            "frictions": 100,
            "initial": 600,
            "monthly": 300,
            "overhead": 2400,
            "time_cost": 1800,
            "net": -30000,
            "economic": 270000,
            "wealth": 271800,
            "n": 13,
            "months": 12,
            "etf_gain": -25800,
            "stock_gain": 0,
            "trade_gain": -25800,
            "round_delta": 0,
            "dd": 0.1,
            "drop": 30000,
            "account_dd": 0.094,
            "account_drop": 28200,
            "peak": "initial",
            "trough": scenario["end"],
            "recovery": "",
            "account_peak": "initial",
            "account_trough": scenario["end"],
            "account_recovery": "",
            "wins": 0,
            "med_month": -300,
            "cagr": 0.9 ** (365.25 / 366) - 1,
            "due": 0,
            "mean_invested": 0,
            **dict.fromkeys(library["FRICTIONS"], 0),
            "etf_comm": 100,
        }
        self.days, self.months, self.payments = [], [], []
        previous = 300000
        for n in range(1, 14):
            complete = int(n <= 12)
            date = f"2025-{n:02}-02" if complete else scenario["end"]
            etf = 147000 if complete else 121200
            accrued = min(n, 12) * 150
            left = 5400 - accrued
            nav = etf + 147000 + left
            ending = nav - accrued
            self.days.append(
                {
                    **scenario,
                    "day": date,
                    "complete": complete,
                    "etf_nav": etf,
                    "stock_nav": 147000,
                    "etf_cash": etf,
                    "stock_cash": 147000,
                    "etf_mv": 0,
                    "stock_mv": 0,
                    "etf_due": 0,
                    "stock_due": 0,
                    "reserve_left": left,
                    "overhead": 600 + accrued,
                    "time_cost": accrued,
                    "wealth": nav,
                    "economic": ending,
                    "exposure": 0,
                    "available": etf + 147000,
                    "due": 0,
                    "trade_nav": etf + 147000,
                }
            )
            self.months.append(
                {
                    **scenario,
                    "month": date[:7],
                    "through": date,
                    "complete": complete,
                    "opening": previous,
                    "ending": ending,
                    "net": ending - previous,
                    "wealth": nav,
                }
            )
            previous = ending
            if complete:
                balance = 147000 - 12000 * n
                self.payments.append(
                    {
                        **period,
                        "no": n,
                        "through": date,
                        "etf_paid": 12000,
                        "stock_paid": 12000,
                        "paid": 24000,
                        "gap": 6000,
                        "etf_end": balance,
                        "stock_end": balance,
                        "reserve": left,
                        "unpaid": 0,
                        "wealth": balance * 2 + left,
                    }
                )
        self.window = {
            **period,
            "paid": 288000,
            "gap": 72000,
            "end_wealth": 9600,
            "end_economic": 7800,
            "withdraw_pnl": -4200,
            "first_gap": 1,
            "restored": False,
        }

        self.summary.update(etf_fills=1, stock_fills=0)
        self.fills = [
            {
                "band": "sample",
                "sleeve": "ETF",
                "day": period["start"],
                "code": "E",
                "side": "buy",
                "qty": 1000,
                "reference": 10,
                "commission": 100,
                "slip": 0,
                "transfer": 0,
                "stamp": 0,
                "balance": 136900,
            }
        ]
        self.details = {
            "etf": [
                {
                    "kind": "buy",
                    "day": period["start"],
                    "code": "E",
                    "qty": 1000,
                    "reference": 10,
                    "fee": 100,
                    "slippage": 0,
                    "cash": 136900,
                }
            ],
            "stock": [],
            "rights": [],
            "af": [],
            "sa": [],
        }
        for i, day in enumerate(self.days):
            for leg, key in (("etf", "af"), ("stock", "sa")):
                nav = day[leg + "_nav"]
                self.details[key].append(
                    {
                        "day": day["day"],
                        "nav": nav,
                        "cash": nav,
                        "invested": 0,
                        "available": nav,
                        "receivable": 0,
                        "commission": 100 if not i and key == "af" else 0,
                        "slippage": 0,
                        "rounding": 0,
                    }
                )

    def publish(self):
        # Re-seal even incorrect ledgers. Integrity alone must not pass them.
        (self.results / "full.json").write_text(json.dumps([self.summary]))
        raw = json.dumps({"sample": {"core": self.details}}).encode()
        (self.results / "inspection.json.gz").write_bytes(gzip.compress(raw, mtime=0))
        for name, data in (
            ("trades", self.fills),
            ("daily", self.days),
            ("monthly", self.months),
            ("withdrawals", self.payments),
            ("windows", [self.window]),
        ):
            with (self.results / f"{name}.csv").open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=data[0].keys())
                writer.writeheader()
                writer.writerows(data)
        (self.folder / "SHA256SUMS").write_text(
            "".join(
                f"{hashlib.sha256(p.read_bytes()).hexdigest()}  results/{p.name}\n"
                for p in self.results.iterdir()
            )
        )
        portfolio = library["portfolio"]
        with patch.dict(portfolio.__globals__, BANDS={"sample": 1}, MODELS=["core"]):
            return portfolio(self.folder)["sample"]

    def test_losses_and_an_incomplete_last_month_are_publishable(self):
        result = self.publish()
        self.assertEqual((result["covered"], result["gap"]), (0, 72000))
        self.assertEqual(result["scenarios"][0]["curve"][-1], 270000)

    def test_records_must_reconcile_both_drawdowns_and_costs(self):
        for field in (
            "dd",
            "drop",
            "account_dd",
            "account_drop",
            "net",
            "etf",
            "n",
            "months",
            "wealth",
            "economic",
            "frictions",
            "etf_comm",
            "trade_gain",
            "round_delta",
            "overhead",
            "time_cost",
            "etf_gain",
            "due",
            "med_month",
            "wins",
            "cagr",
        ):
            with (
                self.subTest(field=field),
                patch.dict(self.summary, {field: self.summary[field] + 1}),
                self.assertRaises(ValueError),
            ):
                self.publish()
        with (
            patch.dict(self.summary, etf_comm=101, stock_tax=-1),
            self.assertRaisesRegex(ValueError, "stock_tax"),
        ):
            self.publish()

    def test_resealed_bad_data_names_the_mismatched_field(self):
        for record, changes, error in (
            (self.days[1], {"economic": 299999}, "economic"),
            (self.days[3], {"etf_due": 1}, "etf_nav"),
            (self.days[4], {"day": self.days[3]["day"]}, "calendar"),
            (self.days[-1], {"complete": 1}, "complete"),
            (self.days[-1], {"time_cost": 1950}, "time_cost"),
            (self.days[2], {"wealth": "nan"}, "nonfinite wealth"),
            (self.months[4], {"through": "2025-06-02"}, "through"),
            (self.months[2], {"opening": 300000}, "opening"),
            (self.months[-1], {"ending": 270001}, "ending"),
            (self.months[0], {"net": 0}, "monthly net"),
            (self.window, {"paid": 360001, "gap": -1}, "annual paid"),
            (self.window, {"paid": 288001, "gap": 71999}, "annual paid"),
            (self.window, {"gap": -1}, "annual gap"),
            (self.window, {"end_wealth": 9601}, "end_wealth"),
            (self.window, {"withdraw_pnl": 100}, "withdraw_pnl"),
            (self.window, {"first_gap": 2}, "first_gap"),
            (self.payments[1], {"etf_paid": 16000, "stock_paid": 8000}, "etf_paid"),
            (self.payments[2], {"paid": 30001, "gap": -1}, "paid"),
            (self.payments[0], {"gap": -1}, "gap"),
            (self.payments[-1], {"gap": "inf"}, "nonfinite gap"),
            (self.payments[-1], {"through": "2025-12-03"}, "through"),
            (self.payments[3], {"no": 3}, "no/through"),
        ):
            with (
                self.subTest(changes=changes),
                patch.dict(record, changes),
                self.assertRaisesRegex(ValueError, error),
            ):
                self.publish()

    def test_offsetting_fee_errors_and_mismatched_trades_are_rejected(self):
        with (
            patch.dict(self.summary, etf_comm=99, etf_slip=1),
            self.assertRaisesRegex(ValueError, "etf_comm"),
        ):
            self.publish()
        with (
            patch.dict(self.fills[0], commission=90),
            self.assertRaisesRegex(ValueError, "commission"),
        ):
            self.publish()
        with (
            patch.dict(self.details["af"][0], cash=1),
            self.assertRaisesRegex(ValueError, "cash"),
        ):
            self.publish()
        self.fills.append(self.fills[0])
        with self.assertRaisesRegex(ValueError, "unexpected fill"):
            self.publish()

    def test_missing_or_duplicate_months_cannot_hide_behind_matching_totals(self):
        self.payments.pop()
        with self.assertRaisesRegex(ValueError, "withdrawal count"):
            self.publish()
        self.months.append(self.months[-1])
        with self.assertRaisesRegex(ValueError, "months"):
            self.publish()
