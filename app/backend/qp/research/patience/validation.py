"""Rebuild the causal prefixes, outcome grid, trial masks and funded account differences."""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from statistics import median

from qp.research import rebound
from qp.research.full_cost.economics import EXPENSES, amounts, scenario
from qp.research.industry import BANDS
from qp.research.leaders.__main__ import check_chain
from qp.research.leaders.execution import charges, value
from qp.research.leaders.inference import bridge
from qp.research.persistence.attribution import cents
from qp.research.personal.ledger import INITIAL, MONTHLY
from qp.research.personal.report import Row
from qp.research.rebound.signals import checkpoint, screen
from qp.research.return_sources.diagnostics import SEED
from qp.research.rotation import portfolio
from qp.research.rotation.exposure import COSTS, explain, legs, match
from qp.research.rotation.signals import industry
from qp.research.trend.signals import digest

from . import BOOKS, CASES, FORMAT, GRID_CASES, PROTOCOL
from . import portfolio as trades_engine
from .diagnostics import capacity, efficiency, verdict
from .outcomes import OFFSETS, describe, exclusions, score
from .study import LINKED, TABLES, Study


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
            or ticket["protocol"] != rebound.PROTOCOL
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
        future = score(ticket, second[event], trio, dates)
        if any(r[k] != v for k, v in future.items()) or any(
            price is not None and date is None
            for seat in trio
            for price, date in zip(seat["opens"], dates, strict=True)
        ):
            raise ValueError("altered opening path")
        if r["later"] != second[event] or checkpoint(ticket, r["curve"][:16], dates[15]) != r["later"]:
            raise ValueError("invalid second check")
    pool = [x for x in b["events"] if x["votes"] is not None and x["dates"][20]]
    names = [x["event"] for x in pool]
    planned = sum(r["eligible"] for r in pool)
    rng = random.Random(SEED)
    stats = b["random"]
    if (
        len(trials) != trades_engine.RANDOM_PATHS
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
        or stats["target"] != b["cases"]["standard"]["stats"]["R"]["profit"]
    ):
        raise ValueError("invalid control mask")


def verify_grid(b: Row) -> None:
    expected = [(case, reuse, offset) for case in GRID_CASES for reuse in (False, True) for offset in OFFSETS]
    if [(x["case"], x["reuse"], x["offset"]) for x in b["grid"]] != expected:
        raise ValueError("incomplete timing series")
    last = 0
    for x in b["grid"]:
        s = b["cases"][x["case"]]
        price = cents(x["profit"])
        capital = x["capital_days"]
        start = x["offset"] == 12
        if (
            x["extra"] != x["offset"] - 12
            or x["increment"] != (None if start else (price - last) / 100)
            or cents(x["spread"]) != price - cents(s["stats"]["K"]["profit"])
            or capital < 0
            or x["efficiency"] != (x["profit"] * 10000 / capital if capital else None)
            or (not x["reuse"] and (x["freed"] or x["slot_days"] or x["admitted"] != b["admitted"]))
        ):
            raise ValueError("invalid capital or adjacent day")
        last = price
        anchors = {12: "X" if x["reuse"] else "L", 17: "R" if x["reuse"] else "W", 21: "K"}
        if x["offset"] in anchors:
            key = anchors[x["offset"]]
            if (
                any(
                    x[k] != s["stats"][key][k]
                    for k in ("profit", "costs", "drawdown", "mean_exposure", "buys", "blocked", "retries", "open_lots")
                )
                or any(x[k] != v for k, v in s["efficiency"][key].items())
                or key == "R"
                and any(x[k] != s["capacity"][k] for k in ("freed", "slot_days"))
                or key == "K"
                and (x["freed"] or x["slot_days"] or x["admitted"] != b["admitted"])
            ):
                raise ValueError("timing endpoint does not match account")


def verify_sensitivity(b: Row) -> None:
    s = b["cases"]["standard"]
    pnl = {x["event"] for x in s["attribution"] if x["selected"]}
    flips = [x["event"] for x in b["events"] if x["event"] in pnl and x["eligible"] and x["dates"][16]]
    if [x["event"] for x in b["influence"]] != flips:
        raise ValueError("missing restored time stop")
    for x in b["influence"]:
        if (
            cents(x["direct"]) + cents(x["downstream"]) != cents(x["difference"])
            or cents(x["profit"]) - cents(s["stats"]["R"]["profit"]) != cents(x["difference"])
            or cents(x["profit"]) - cents(s["stats"]["K"]["profit"]) != cents(x["versus"])
        ):
            raise ValueError("unbalanced single change")
    if [(x["by"], x["value"]) for x in b["omissions"]] != [(k, v) for k, v, _ in exclusions(b["events"])]:
        raise ValueError("missing exclusion")
    if any(
        cents(x["R"]) - cents(x["K"]) != cents(x["spread"]) or cents(x["R"]) - cents(x["W"]) != cents(x["reuse"])
        for x in b["omissions"]
    ):
        raise ValueError("unbalanced exclusion")


def verify_fees(trades: list[Row], stats: Row, book: str, case: str) -> None:
    # Transaction cost sign, basis and rounding are checked against every filled order.
    totals: Counter[str] = Counter()
    for sale in trades:
        if sale["side"] not in ("buy", "sell") or sale["qty"] <= 0 or sale["price"] <= 0:
            raise ValueError("invalid trade")
        amount = value(sale["qty"], round(1000 * sale["price"]))
        expected = charges(
            sale["day"], True, sale["side"] == "sell", amount, case == "double", book == "R" and case == "adverse"
        )
        if amount != cents(sale["amount"]) or any(cents(sale[k]) != getattr(expected, k) for k in COSTS):
            raise ValueError("invalid trade cost")
        totals.update({k: cents(sale[k]) for k in COSTS})
    if (
        len(trades) != stats["buys"] + stats["sells"]
        or sum(totals.values()) != cents(stats["costs"])
        or any(totals[k] != cents(stats[k]) for k in COSTS)
    ):
        raise ValueError("costs detached from trades")


def verify_bridge(b: Row, s: Row, held: list[Row], dates: list[str]) -> None:
    cap = s["capacity"]
    rows = s["attribution"]
    if (
        capacity(rows) != cap
        or cents(cap["total"]) != cents(s["economics"]["spread"])
        or cents(cap["reuse"]) != sum(cents(cap[k]) for k in ("new_net", "displaced", "common"))
        or len(rows) != len(b["events"])
    ):
        raise ValueError("invalid allocation bridge")
    for e, x in zip(b["events"], rows, strict=True):
        lots = [h for h in held if h["event"] == x["event"]]
        expiry = dates.index(e["entry"]) + 20
        exits = [dates.index(h["through"]) for h in lots if h["closed"] and dates.index(h["through"]) < expiry]
        released = None
        saved = 0
        if lots and len(exits) == len(lots) and max(exits) + 1 < min(expiry, len(dates)):
            start = max(exits) + 1
            released = dates[start]
            saved = min(expiry, len(dates)) - start
        if (
            e["event"] != x["event"]
            or e["group"] != x["group"]
            or (e["admission"] == "admitted") != x["original"]
            or len(lots) != x["buys"]
            or len(lots) > 3
            or len(exits) != x["exits"]
            or (lots and not x["selected"])
            or x["released"] != released
            or x["slot_days"] != saved
            or any(
                cents(x[k]) != cents(x[a]) - cents(x[c])
                for k, a, c in (("total", "R", "K"), ("exit", "L", "K"), ("wait", "W", "L"), ("reuse", "R", "W"))
            )
        ):
            raise ValueError("unexplained sale, release or event profit")


def verify_rolling(s: Row, rows: list[Row], months: list[Row]) -> None:
    index = {(x["book"], x["start"], x["flow"]): x for x in rows}
    expected = len(BOOKS) * (1 + 2 * len(s["windows"]))
    if len(index) != len(rows) or len(rows) != expected:
        raise ValueError("missing rolling account")
    statements: dict[tuple[str, str, str], list[Row]] = defaultdict(list)
    for x in months:
        statements[x["book"], x["start"], x["flow"]].append(x)
    if set(statements) != set(index):
        raise ValueError("unlinked monthly records")
    for key, state in index.items():
        lines = statements[key]
        nav = cents(INITIAL)
        for x in lines:
            if (
                cents(x["opening"]) != nav
                or x["deposit"]
                or cents(x["ending"]) != nav + cents(x["net"]) - cents(x["paid"])
                or cents(x["paid"]) + cents(x["gap"]) != (cents(MONTHLY) if key[2] == "draw" else 0)
            ):
                raise ValueError("unbalanced month")
            nav = cents(x["ending"])
        if (
            nav != cents(state["nav"])
            or nav + sum(cents(x["paid"]) for x in lines) - cents(INITIAL) != cents(state["profit"])
            or (key[1] != "full" and len(lines) != 12)
            or any(sum(cents(x[k]) for x in lines) != cents(state[k]) for k in ("paid", "gap"))
            or cents(state["costs"]) != sum(cents(state[k]) for k in COSTS)
        ):
            raise ValueError("invalid monthly balance")
    for book in BOOKS:
        state = index[book, "full", "hold"]
        if any(state[k] != v for k, v in s["stats"][book].items()):
            raise ValueError("changed full account")
        for window in s["windows"]:
            for flow, cols in (
                ("hold", ("profit", "drawdown", "blocked", "retries")),
                ("draw", ("paid", "gap", "nav")),
            ):
                test = index[book, window["start"], flow]
                if any(window[book + "_" + col] != test[col] for col in cols):
                    raise ValueError("rolling ledger mismatch")
        target = s["payouts"][book]
        if (
            target["median_gap"] != median(w[book + "_gap"] for w in s["windows"])
            or target["full"] != sum(w[book + "_gap"] == 0 for w in s["windows"])
            or target["preserve"] != sum(w[book + "_gap"] == 0 and w[book + "_nav"] >= INITIAL for w in s["windows"])
        ):
            raise ValueError("incorrect withdrawal counts")
    paired = bridge(statements["R", "full", "hold"], statements["K", "full", "hold"])
    if s["months"] != paired or amounts(paired) != s["economics"]:
        raise ValueError("incorrect funding bridge")
    if len(s["costs"]) != 3 * len(EXPENSES):
        raise ValueError("missing expense cases")
    for item, (size, (month, upfront)) in zip(
        s["costs"], [(size, pair) for size in (4, 2, 6) for pair in EXPENSES], strict=True
    ):
        if (
            item["block"] != size
            or item["monthly"] != month
            or item["upfront"] != upfront
            or any(item[k] != v for k, v in scenario(s["economics"], month, upfront).items())
            or item["wins"]
            != sum(w["spread"] > month * w["factor"] + upfront * w["initial_factor"] for w in s["windows"])
        ):
            raise ValueError("invalid expense basis")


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
        or report["source"]["rebound_protocol"] != rebound.PROTOCOL
        or report["initial"] != INITIAL
        or report["withdrawal"] != MONTHLY
        or report["seed"] != SEED
        or report["draws"] != 10000
        or report["block"] != 4
    ):
        raise ValueError("unexpected patience study")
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
        if (
            batches["comparisons", name, "", ""] != b["events"]
            or digest(batches["events", name, "", ""]) != b["parent"]["events"]
            or b["forecast_root"] != b["parent"]["confirmation"]
            or b["confirmation_root"] != b["parent"]["second"]
            or [x for x in study.tables["grid"] if x["band"] == name] != [dict(band=name, **x) for x in b["grid"]]
            or b["omissions"] != batches["omissions", name, "", ""]
        ):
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
        verify_grid(b)
        verify_sensitivity(b)
        for case, s in b["cases"].items():
            verify_rolling(s, batches["accounts", name, case, ""], batches["monthly", name, case, ""])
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
                if case in ("delay", "adverse") and book != "R" and account != base["stats"][book]:
                    raise ValueError("asymmetric stress changed control")
                for x in days:
                    if (
                        cents(x["nav"]) != sum(cents(x[k]) for k in ("cash", "receivable", "invested"))
                        or cents(x["cash"]) != cents(x["available"]) + cents(x["unsettled"])
                        or not 0 <= x["available"] <= x["cash"]
                    ):
                        raise ValueError("invalid balance")
                verify_fees(batches["trades", name, case, book], account, book, case)
                raw = batches["legs", name, case, book]
                if efficiency(raw) != s["efficiency"][book]:
                    raise ValueError("capital-days mismatch")
                log = portfolio.Ledger(
                    daily=days, trades=batches["trades", name, case, book], post_open=[cents(x["post"]) for x in raw]
                )
                if legs(log) != raw or sum(cents(x["fees"]) for x in raw) != cents(account["costs"]):
                    raise ValueError("unreconciled leg")
                if book != "R":
                    pairs = [match(x, y) for x, y in zip(batches["legs", name, case, "R"], raw, strict=True)]
                    if (
                        pairs != batches["matched", name, case, book]
                        or explain(pairs, months, intervals=book == "K") != s["equal"][book]
                    ):
                        raise ValueError("unmatched exposure")
            fixed = [
                match(x, y)
                for x, y in zip(batches["legs", name, case, "W"], batches["legs", name, case, "K"], strict=True)
            ]
            if fixed != batches["locked", name, case, ""] or s["locked"] != explain(fixed, months, intervals=True):
                raise ValueError("fixed schedule match changed")
            verify_bridge(b, s, batches["holdings", name, case, "R"], [x["execution"] for x in scheduled])
            for key in BOOKS:
                h = batches["holdings", name, case, key]
                if sum(cents(y[key]) for y in s["attribution"]) != cents(s["stats"][key]["profit"]) or any(
                    cents(y[key]) != sum(cents(z["net"]) for z in h if z["event"] == y["event"])
                    for y in s["attribution"]
                ):
                    raise ValueError("unexplained event net")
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
