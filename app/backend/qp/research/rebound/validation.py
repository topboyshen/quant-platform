"""Rebuild the causal prefixes, outcome grid, trial masks and funded account differences."""

from __future__ import annotations

import random
from collections import defaultdict
from statistics import median

from qp.research.industry import BANDS
from qp.research.leaders.__main__ import check_chain
from qp.research.persistence.attribution import cents
from qp.research.personal.report import Row
from qp.research.return_sources.diagnostics import SEED
from qp.research.rotation import portfolio
from qp.research.rotation.exposure import explain, legs, match
from qp.research.rotation.signals import industry
from qp.research.trend.signals import digest

from . import BOOKS, CASES, FORMAT, PROTOCOL
from . import portfolio as rebound
from .outcomes import describe, reveal
from .signals import checkpoint, screen
from .study import LINKED, TABLES, Study, breakdown, verdict


def verify_events(
    b: Row,
    forecasts: list[Row],
    trials: list[Row],
    seats: list[Row],
    later: list[Row],
    breadth: list[Row],
    days: list[str],
) -> None:
    tickets = {x["event"]: x for x in forecasts}
    second = {x["event"]: x for x in later}
    if (
        len(tickets) != len(forecasts)
        or len(later) != len(tickets)
        or list(second) != list(tickets)
        or list(tickets) != [x["event"] for x in b["events"]]
        or digest(tickets) != b["forecast_root"]
        or digest(second) != b["confirmation_root"]
        or len(seats) != 3 * len(tickets)
        or len(days) != b["sessions"]
        or len(days) != len(set(days))
        or days != sorted(days)
    ):
        raise ValueError("unlinked events or clocks")
    prices: dict[str, dict[str, list[float]]] = defaultdict(dict)
    for x in breadth:
        tag = x["event"]
        if tag not in tickets or x["code"] in prices[tag] or x["code"] in tickets[tag]["codes"]:
            raise ValueError("changed peer roster")
        prices[tag][x["code"]] = x["prices"]
    for r in b["events"]:
        event = r["event"]
        ticket = tickets[event]
        n = days.index(r["entry"])
        dates = days[n : n + 21] + [None] * max(n + 21 - len(days), 0)
        if (
            dates != r["dates"]
            or any(r[k] != v for k, v in ticket.items())
            or ticket["protocol"] != PROTOCOL
            or r["asof"] != dates[10]
            or r["peer_asof"] != dates[9]
            or r["signal"] >= r["entry"]
            or (n > 0 and days[n - 1] != r["signal"])
            or digest({k: v for k, v in ticket.items() if k != "seal"}) != r["seal"]
        ):
            raise ValueError("invalid screen clock")
        review = industry(r["review"]["sector_prices"], [], prices[event])
        prefix = screen(ticket["prefix"], review)
        if review != r["review"] or any(r[k] != v for k, v in prefix.items()):
            raise ValueError("unexplained early decision")
        trio = [x for x in seats if x["event"] == event]
        future = reveal(ticket, trio)
        if any(r[k] != v for k, v in future.items()) or any(
            price is not None and date is None
            for seat in trio
            for price, date in zip(seat["opens"], dates, strict=True)
        ):
            raise ValueError("altered opening path")
        if r["later"] != second[event] or checkpoint(ticket, r["curve"][:16], dates[15]) != r["later"]:
            raise ValueError("invalid second check")
    pool = [x for x in b["events"] if x["admission"] == "admitted" and x["eligible"] and x["dates"][11]]
    names = [x["event"] for x in pool]
    planned = sum(r["state"] == "coil" for r in pool)
    rng = random.Random(SEED)
    stats = b["random"]
    if (
        len(trials) != rebound.RANDOM_PATHS
        or stats["paths"] != len(trials)
        or stats["pool"] != len(pool)
        or stats["planned"] != planned
        or stats["seed"] != SEED
        or any(
            v["trial"] != i or v["mask_sha256"] != digest(sorted(rng.sample(names, planned)))
            for i, v in enumerate(trials, 1)
        )
        or stats["unique"] != len({v["mask_sha256"] for v in trials})
        or stats["median"] != median(x["profit"] for x in trials)
        or stats["equal"] != sum(v["profit"] == stats["target"] for v in trials)
        or stats["at_least"] != sum(v["profit"] >= stats["target"] for v in trials)
        or stats["target"] != b["cases"]["standard"]["stats"]["B"]["profit"]
    ):
        raise ValueError("invalid control mask")
    if [x["event"] for x in b["influence"]] != names:
        raise ValueError("missing flipped decision")
    for x, y in zip(b["influence"], pool, strict=True):
        if (
            x["state"] != y["state"]
            or cents(x["difference"]) != cents(x["direct"]) + cents(x["downstream"])
            or cents(x["profit"]) != cents(stats["target"]) + cents(x["difference"])
            or cents(x["profit"]) != cents(b["cases"]["standard"]["stats"]["K"]["profit"]) + cents(x["versus"])
        ):
            raise ValueError("invalid reprice")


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
        raise ValueError("unexpected rebound study")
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
            batches["confirmations", name, "", ""],
            batches["breadth", name, "", ""],
            [x["execution"] for x in scheduled],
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
        if (
            checks != batches["robustness", name, "", ""]
            or [dict(scope=k, **v) for k, v in tests.items()] != batches["diagnostics", name, "", ""]
            or [dict(scope=k, **x) for k, v in tests.items() for x in v["profile"]] != batches["profile", name, "", ""]
        ):
            raise ValueError("changed score table")
        for case, s in b["cases"].items():
            for field in ("costs", "windows", "attribution", "breakdown"):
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
                if case in ("delay", "adverse") and book != "B" and account != base["stats"][book]:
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
                if book != "B":
                    pairs = [match(x, y) for x, y in zip(batches["legs", name, case, "B"], raw, strict=True)]
                    if (
                        pairs != batches["matched", name, case, book]
                        or explain(pairs, months, intervals=book == "K") != s["equal"][book]
                    ):
                        raise ValueError("unmatched exposure")
            if breakdown(s["attribution"]) != s["breakdown"] or sum(
                cents(r["total"]) for r in s["attribution"]
            ) != cents(s["economics"]["spread"]):
                raise ValueError("invalid split")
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
                    or y["state"] != event["state"]
                    or y["big"] != event["big"]
                    or y["buys"] > 3
                    or y["exits"] > y["buys"]
                    or any(
                        cents(y[k]) != cents(y[a] - y[c])
                        for k, a, c in (("total", "B", "K"), ("wait", "B", "L"), ("exit", "L", "K"))
                    )
                ):
                    raise ValueError("invalid event bridge")
        if b["influence"] != batches["influence", name, "", ""]:
            raise ValueError("detached reprice")
        if verdict(base, b["test"], b["random"]) != b["verdict"]:
            raise ValueError("unsupported verdict")
    if report["table_roots"] != {key: digest(rows) for key, rows in study.tables.items()}:
        raise ValueError("table commitment changed")
    if report["verdict"] != dict(
        report["bands"]["recent"]["verdict"], early_direction=report["bands"]["early"]["verdict"]["direction"]
    ):
        raise ValueError("changed conclusion")
