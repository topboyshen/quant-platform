"""Fail closed on displaced decisions, unsupported switches, altered roles or unreconciled accounts."""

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
from . import portfolio as relay
from .outcomes import describe, measures
from .signals import decide
from .study import LINKED, TABLES, Study, switches, verdict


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
        computed = decide([dict(s) for s in frozen["seats"]], r["orders"]["O"], r["orders"]["I"])
        if (
            any(v != original[k] for k, v in computed.items())
            or digest(frozen) != original["seal"]
            or original["seal"] != r["seal"]
            or any(r[k] != v for k, v in measures(r).items())
        ):
            raise ValueError("decision or outcome changed")
    stats = b["random"]
    if (
        stats["paths"] != len(trials)
        or len(trials) != relay.RANDOM_PATHS
        or [x["trial"] for x in trials] != list(range(1, len(trials) + 1))
        or stats["median"] != median(x["profit"] for x in trials)
        or stats["at_least"] != sum(x["profit"] >= stats["target"] for x in trials)
        or stats["target"] != b["cases"]["standard"]["stats"]["H"]["profit"]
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
        raise ValueError("unexpected relay study")
    batches: dict[tuple[str, str, str, str], list[Row]] = defaultdict(list)
    for table, records in study.tables.items():
        for row in records:
            case = row.get("case", "")
            book = row["book"] if table in ("daily", "legs", "trades", "matched", "issues", "holdings") else ""
            omit = {"band"}
            if case:
                omit.add("case")
            if book:
                omit.add("book")
            batches[table, row["band"], case, book].append({k: v for k, v in row.items() if k not in omit})
    for name, b in report["bands"].items():
        seats = [dict(event=x["event"], seal=x["seal"], **s) for x in b["events"] for s in x["seats"]]
        if seats != batches["seats", name, "", ""]:
            raise ValueError("changed universe")
        profits = {
            (s["event"], s["code"], k): s["net"] for k in BOOKS for s in batches["holdings", name, "standard", k]
        }
        for s in seats:
            if s["by_book"] != {k: profits.get((s["event"], s["code"], k)) for k in BOOKS}:
                raise ValueError("detached seat contribution")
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
                if case in ("delay", "adverse") and book != "H" and account != base["stats"][book]:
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
                if book != "H":
                    pairs = [match(x, y) for x, y in zip(batches["legs", name, case, "H"], raw, strict=True)]
                    if (
                        pairs != batches["matched", name, case, book]
                        or explain(pairs, months, intervals=book == "O") != s["equal"][book]
                    ):
                        raise ValueError("unmatched exposure")
            both = [
                match(x, y)
                for x, y in zip(batches["legs", name, case, "D"], batches["legs", name, case, "K"], strict=True)
            ]
            if (
                both != batches["matched", name, case, "DK"]
                or explain(both, months, intervals=True) != s["switch_equal"]
            ):
                raise ValueError("unmatched funded switch")
            shifts = switches(
                b["events"],
                batches["holdings", name, case, "D"],
                batches["trades", name, case, "D"],
                batches["issues", name, case, "D"],
                [x["execution"] for x in scheduled],
                int(case == "lag_all"),
            )
            if shifts != batches["switches", name, case, ""] or s["switches"] != shifts:
                raise ValueError("detached swap")
            if case == "standard":
                for event in b["events"]:
                    details = [v for v in shifts if v["event"] == event["event"]]
                    if event["exits"] != sum(d["funding"] is not None for d in details) or event["swaps"] != sum(
                        d["paid"] is not None for d in details
                    ):
                        raise ValueError("incorrect rotation totals")
            if (
                sum(cents(x["selection"]) for x in s["attribution"]) != cents(s["economics"]["spread"])
                or any(sum(cents(x[k]) for x in s["attribution"]) != cents(s["stats"][k]["profit"]) for k in BOOKS)
                or any(
                    cents(x[k]) != cents(x[a] - x[c])
                    for x in s["attribution"]
                    for k, a, c in (
                        ("selection", "H", "O"),
                        ("price", "M", "O"),
                        ("share", "H", "M"),
                        ("switch", "D", "K"),
                    )
                )
            ):
                raise ValueError("invalid contribution")
        if verdict(base, b["test"], b["random"]) != b["verdict"]:
            raise ValueError("unsupported verdict")
    if report["table_roots"] != {key: digest(rows) for key, rows in study.tables.items()}:
        raise ValueError("table commitment changed")
    if report["verdict"] != dict(
        report["bands"]["recent"]["verdict"], early_direction=report["bands"]["early"]["verdict"]["direction"]
    ):
        raise ValueError("changed conclusion")
