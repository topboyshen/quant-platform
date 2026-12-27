"""Fail closed on displaced decisions, contaminated breadth, changed labels or unreconciled accounts."""

from __future__ import annotations

from collections import defaultdict
from statistics import median

from qp.research.industry import BANDS
from qp.research.leaders.__main__ import check_chain
from qp.research.persistence.attribution import cents
from qp.research.personal.report import Row
from qp.research.rotation import portfolio
from qp.research.rotation.exposure import explain, legs, match
from qp.research.trend.signals import digest

from . import BOOKS, CASES, FORMAT, PROTOCOL
from . import portfolio as precursor
from .outcomes import contributions, describe, label, mean
from .signals import activity, decide
from .study import LINKED, TABLES, Study, verdict


def verify_events(b: Row, forecasts: list[Row], trials: list[Row]) -> None:
    tickets = {x["event"]: x for x in forecasts}
    if (
        len(tickets) != len(forecasts)
        or digest(tickets) != b["forecast_root"]
        or len(b["events"]) != len(tickets)
        or [x["event"] for x in b["events"]] != list(tickets)
    ):
        raise ValueError("missing or reordered opportunities")
    for r in b["events"]:
        original = tickets[r["event"]]
        frozen = {k: r[k] for k in original if k != "seal"}
        frozen["seats"] = [{k: s[k] for k in old} for s, old in zip(r["seats"], original["seats"], strict=True)]
        for s, prior in zip(frozen["seats"], original["seats"], strict=True):
            s["orders"] = [k for k in s["orders"] if k != "S"]
            check = decide(original["regime"], s["prices"], original, activity(original["amounts"]))
            if any(prior[k] != v for k, v in check.items()):
                raise ValueError("changed fifth-day instruction")
        expected = None if r["second"] == "unknown" else r["second"] == "continue"
        if (
            r["confirmed"] is not expected
            or r["bucket"] != (label(r["trigger"], expected) if r["candidate"] else "outside")
            or any(("S" in s["orders"]) != ("I" in s["orders"] and expected is True) for s in r["seats"])
        ):
            raise ValueError("late orders disagree with repair")
        if (
            len(r["seats"]) != 3
            or digest(frozen) != original["seal"]
            or original["seal"] != r["seal"]
            or any(s["net"] != s["by_book"]["P"] for s in r["seats"])
        ):
            raise ValueError("decision commitment changed")
    stats = b["random"]
    if (
        stats["paths"] != len(trials)
        or len(trials) != precursor.RANDOM_PATHS
        or [x["trial"] for x in trials] != list(range(1, len(trials) + 1))
        or stats["median"] != median(x["profit"] for x in trials)
        or stats["at_least"] != sum(x["profit"] >= stats["target"] for x in trials)
        or stats["target"] != b["cases"]["standard"]["stats"]["P"]["profit"]
    ):
        raise ValueError("invalid control distribution")


def verify(study: Study) -> None:
    report = study.report
    if (
        set(study.tables) != set(TABLES)
        or any(x["band"] not in BANDS for rows in study.tables.values() for x in rows)
        or report["protocol"] != PROTOCOL
        or report["format"] != FORMAT
        or tuple(report["books"]) != BOOKS
        or report["historical"] is not True
        or report["actual_expenses"] is not False
        or report["forward_samples"] != 0
        or report["promotion_allowed"] is not False
        or set(report["bands"]) != set(BANDS)
    ):
        raise ValueError("unexpected precursor study")
    batches: dict[tuple[str, str, str, str], list[Row]] = defaultdict(list)
    for table, records in study.tables.items():
        for row in records:
            case = row.get("case", "")
            book = row["book"] if table in ("daily", "legs", "trades", "matched") else ""
            omit = {"band"}
            if case:
                omit.add("case")
            if book:
                omit.add("book")
            batches[table, row["band"], case, book].append({k: v for k, v in row.items() if k not in omit})
    for name, b in report["bands"].items():
        panel: dict[str, dict[str, Row]] = defaultdict(dict)
        for row in batches["universe", name, "", ""]:
            panel[row["event"]][row["code"]] = row
        for event in b["events"]:
            prices = panel[event["event"]]
            if len(prices) != event["eligible"] or any(s["code"] in prices for s in event["seats"]):
                raise ValueError("contaminated peer set")
            for span, control, excess in (
                ("change", "peer_return", "relative"),
                ("whole", "whole_peer", "whole_relative"),
            ):
                bench = mean([x[span] for x in prices.values()], event["needed"])
                if (
                    bench != event[control]
                    or any(
                        s[excess] != (None if s[span] is None or bench is None else s[span] - bench)
                        for s in event["seats"]
                    )
                    or event[excess] != mean([s[excess] for s in event["seats"] if s["pullback"]])
                ):
                    raise ValueError("incorrect forward return")
        scheduled = batches["signals", name, "", ""]
        check_chain(scheduled, b["parent"]["signal_root"])
        verify_events(b, batches["forecasts", name, "", ""], batches["random", name, "", ""])
        if set(b["cases"]) != set(CASES):
            raise ValueError("missing stress")
        base = b["cases"]["standard"]
        if digest({k: (base["stats"][k], base["daily"][k]) for k in LINKED}) != b["parent"]["accounts"]:
            raise ValueError("changed parent cash control")
        months = [x["month"] for x in base["months"] if x["complete"]]
        tests, checks = describe(b["events"], months)
        if tests != {"admitted": b["test"], "all": b["all_test"]} or checks != b["robustness"]:
            raise ValueError("detached diagnostic")
        for case, s in b["cases"].items():
            for field in ("costs", "windows", "attribution"):
                if s[field] != batches[field, name, case, ""]:
                    raise ValueError("detached monthly evidence")
            for book in BOOKS:
                days = batches["daily", name, case, book]
                account = s["stats"][book]
                check_chain(days, account["seal"])
                if (
                    case == "standard"
                    and days != s["daily"][book]
                    or [x["day"] for x in days] != [x["execution"] for x in scheduled]
                    or days[-1]["nav"] != account["nav"]
                    or cents(account["profit"]) != cents(account["nav"] - report["initial"])
                ):
                    raise ValueError("unbalanced timeline")
                if case in ("delay", "adverse") and book != "P" and account != base["stats"][book]:
                    raise ValueError("asymmetric stress changed control")
                for x in days:
                    if (
                        cents(x["nav"]) != sum(cents(x[k]) for k in ("cash", "receivable", "invested"))
                        or cents(x["cash"]) != cents(x["available"]) + cents(x["unsettled"])
                        or not 0 <= x["available"] <= x["cash"]
                    ):
                        raise ValueError("invalid balance")
                raw = batches["legs", name, case, book]
                log = portfolio.Ledger(
                    daily=days, trades=batches["trades", name, case, book], post_open=[cents(x["post"]) for x in raw]
                )
                if legs(log) != raw or sum(cents(x["fees"]) for x in raw) != cents(account["costs"]):
                    raise ValueError("unreconciled leg")
                if book != "P":
                    pairs = [match(x, y) for x, y in zip(batches["legs", name, case, "P"], raw, strict=True)]
                    if (
                        pairs != batches["matched", name, case, book]
                        or explain(pairs, months, intervals=book == "I") != s["equal"][book]
                    ):
                        raise ValueError("unmatched exposure")
            if sum(cents(x["selection"]) for x in s["attribution"]) != cents(s["economics"]["spread"]) or any(
                cents(x["selection"] + x["timing"] - x["total"]) for x in s["attribution"]
            ):
                raise ValueError("invalid contribution")
        groups, detail = contributions(b["events"], base["attribution"])
        if (
            groups != b["breakdown"]
            or groups != batches["breakdown", name, "", ""]
            or detail != batches["comparisons", name, "", ""]
        ):
            raise ValueError("displaced bucket contribution")
        if verdict(base, b["test"], b["random"]) != b["verdict"]:
            raise ValueError("unsupported verdict")
    if report["table_roots"] != {key: digest(rows) for key, rows in study.tables.items()}:
        raise ValueError("table commitment changed")
    if report["verdict"] != dict(
        report["bands"]["recent"]["verdict"], early_direction=report["bands"]["early"]["verdict"]["direction"]
    ):
        raise ValueError("changed conclusion")
