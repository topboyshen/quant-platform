"""Verify the observation boundary, calendars, event-level profit bridge and balances."""

from __future__ import annotations

from collections import defaultdict
from statistics import median

from qp.research.horizon.signals import clocks
from qp.research.industry import BANDS
from qp.research.leaders.__main__ import check_chain
from qp.research.persistence.attribution import cents
from qp.research.personal.report import Row
from qp.research.rotation import portfolio
from qp.research.rotation.exposure import explain, legs, match
from qp.research.trend.signals import digest

from . import BOOKS, CASES, FORMAT, PROTOCOL
from . import portfolio as capture
from .concentration import measure
from .outcomes import describe, returns
from .signals import decide
from .study import LINKED, TABLES, Study, verdict


def verify_events(b: Row, forecasts: list[Row], trials: list[Row], seats: list[Row], reviews: list[Row]) -> None:
    tickets = {x["event"]: x for x in forecasts}
    if (
        len(tickets) != len(forecasts)
        or digest(tickets) != b["forecast_root"]
        or len(b["events"]) != len(tickets)
        or [x["event"] for x in b["events"]] != list(tickets)
    ):
        raise ValueError("missing or reordered opportunities")
    if [dict(event=t["event"], **v) for t in forecasts for v in t["reviews"]] != reviews:
        raise ValueError("unlinked reviews")
    for r in b["events"]:
        ticket = tickets[r["event"]]
        if (
            any(r[k] != v for k, v in ticket.items())
            or digest({k: v for k, v in ticket.items() if k != "seal"}) != r["seal"]
            or clocks(r["reviews"]) != (r["first"], r["confirmed"])
        ):
            raise ValueError("changed clocks")
        plan = decide(r["codes"], r["strength"], r["confirmed"])
        if plan["ready"] != r["ready"] or plan["keep"] != r["keep"] or r["protocol"] != PROTOCOL:
            raise ValueError("changed retention")
        values = returns(ticket, [s for s in seats if s["event"] == r["event"]])
        if any(r[k] != v for k, v in values.items()):
            raise ValueError("altered returns")
    stats = b["random"]
    if (
        stats["paths"] != len(trials)
        or len(trials) != capture.RANDOM_PATHS
        or [x["trial"] for x in trials] != list(range(1, len(trials) + 1))
        or stats["median"] != median(x["profit"] for x in trials)
        or stats["at_least"] != sum(x["profit"] >= stats["target"] for x in trials)
        or stats["target"] != b["cases"]["standard"]["stats"]["C"]["profit"]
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
        raise ValueError("unexpected capture study")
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
        if batches["comparisons", name, "", ""] != b["events"]:
            raise ValueError("unlinked opportunities")
        scheduled = batches["signals", name, "", ""]
        check_chain(scheduled, b["parent"]["signal_root"])
        verify_events(
            b,
            batches["forecasts", name, "", ""],
            batches["random", name, "", ""],
            batches["seats", name, "", ""],
            batches["reviews", name, "", ""],
        )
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
                if case in ("delay", "adverse") and book != "C" and account != base["stats"][book]:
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
                if book != "C":
                    pairs = [match(x, y) for x, y in zip(batches["legs", name, case, "C"], raw, strict=True)]
                    if (
                        pairs != batches["matched", name, case, book]
                        or explain(pairs, months, intervals=book == "K") != s["equal"][book]
                    ):
                        raise ValueError("unmatched exposure")
            focus = measure(s["attribution"], {k: batches["daily", name, case, k] for k in BOOKS})
            if (
                focus != s["focus"]
                or [dict(book=k, **focus[k]) for k in BOOKS] != batches["focus", name, case, ""]
                or sum(cents(r["total"]) for r in s["attribution"]) != cents(s["economics"]["spread"])
            ):
                raise ValueError("detached concentration")
            for key in BOOKS:
                h = batches["holdings", name, case, key]
                if sum(cents(y[key]) for y in s["attribution"]) != cents(s["stats"][key]["profit"]) or any(
                    cents(y[key]) != sum(cents(z["net"]) for z in h if z["event"] == y["event"])
                    for y in s["attribution"]
                ):
                    raise ValueError("unexplained event net")
            admitted = [e for e in b["events"] if e["admission"] == "admitted"]
            for event, y in zip(admitted, s["attribution"], strict=True):
                if (
                    event["event"] != y["event"]
                    or y["big"] != event["big"]
                    or y["buys"] > 3
                    or y["exits"] > y["buys"]
                    or any(
                        cents(y[k]) != cents(y[a] - y[c])
                        for k, a, c in (("total", "C", "K"), ("retained", "C", "D"), ("exit", "D", "K"))
                    )
                ):
                    raise ValueError("invalid event bridge")
        for key in ("C", "K"):
            totals = base["focus"][key]["events"]
            for x, n in zip(b["impact"][key], (1, 3, 5), strict=True):
                if (
                    x["count"] != n
                    or x["excluded"] != [d["key"] for d in totals["leaders"][:n]]
                    or cents(x["static"]) != cents(totals["net"]) - cents(totals[f"top{n}"])
                    or cents(x["profit"]) != cents(x["static"]) + cents(x["downstream"])
                ):
                    raise ValueError("invalid omission")
        if [dict(book=k, **x) for k in ("C", "K") for x in b["impact"][k]] != batches["impact", name, "", ""]:
            raise ValueError("detached omission evidence")
        if verdict(base, b["test"], b["random"]) != b["verdict"]:
            raise ValueError("unsupported verdict")
    if report["table_roots"] != {key: digest(rows) for key, rows in study.tables.items()}:
        raise ValueError("table commitment changed")
    if report["verdict"] != dict(
        report["bands"]["recent"]["verdict"], early_direction=report["bands"]["early"]["verdict"]["direction"]
    ):
        raise ValueError("changed conclusion")
