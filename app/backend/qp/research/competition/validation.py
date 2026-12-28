"""Reconcile entry evidence, reservations, actual costs and independently funded windows."""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from statistics import median, quantiles

from qp.research import patience, rebound
from qp.research.full_cost.economics import amounts
from qp.research.industry import BANDS, GROUPS
from qp.research.leaders import HOLD
from qp.research.leaders.__main__ import cell, check_chain
from qp.research.leaders.execution import charges, value
from qp.research.leaders.inference import bridge
from qp.research.patience.diagnostics import efficiency
from qp.research.patience.outcomes import exclusions, score
from qp.research.persistence.attribution import cents
from qp.research.personal.ledger import INITIAL, MONTHLY
from qp.research.personal.report import Row
from qp.research.precursor.study import Study
from qp.research.rebound.signals import checkpoint, screen
from qp.research.return_sources.diagnostics import SEED
from qp.research.rotation import portfolio
from qp.research.rotation.exposure import COSTS, explain, legs, match
from qp.research.rotation.signals import industry
from qp.research.trend.signals import digest

from . import BOOKS, CASES, FORMAT, LINKED, PROTOCOL
from . import portfolio as trades_engine
from .accounts import charges_for
from .diagnostics import capacity, verdict
from .signals import Candidate, decide, strength
from .study import TABLES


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
    years: dict[str, list[Row]] = defaultdict(list)
    for x in b["events"]:
        if x["qualifies"]:
            years[x["entry"][:4]].append(x)
    rng = random.Random(SEED)
    for i, trial in enumerate(trials, 1):
        mask = []
        for year in sorted(years):
            cohort = years[year]
            labels = [(x["active"], x["strength"]) for x in cohort]
            rng.shuffle(labels)
            mask.extend([[x["event"], *v] for x, v in zip(cohort, labels, strict=True)])
        if trial["trial"] != i or trial["mask_sha256"] != digest(mask):
            raise ValueError("unpaired or displaced random labels")
    stats = b["random"]
    profits = [x["profit"] for x in trials]
    tails = quantiles(profits, n=40, method="inclusive")
    if (
        len(trials) != trades_engine.RANDOM_PATHS
        or stats["paths"] != len(trials)
        or stats["pool"] != sum(map(len, years.values()))
        or stats["planned"] != sum(x["active"] for cohort in years.values() for x in cohort)
        or stats["seed"] != SEED
        or stats["unique"] != len({v["mask_sha256"] for v in trials})
        or stats["median"] != median(profits)
        or (stats["low"], stats["high"]) != (tails[0], tails[-1])
        or stats["median_exposure"] != median(x["mean_exposure"] for x in trials)
        or stats["equal"] != profits.count(stats["target"])
        or stats["at_least"] != sum(v >= stats["target"] for v in profits)
        or stats["target"] != b["cases"]["standard"]["stats"]["C"]["profit"]
    ):
        raise ValueError("invalid random distribution")


def verify_offers(b: Row, facts: list[Row], comparisons: list[Row], offers: list[Row], fields: list[Row]) -> None:
    pool = [x for x in facts if x["picks"]]
    if (
        b["onsets"] != len(facts)
        or b["admitted"] != sum(r["admission"] == "admitted" for r in facts)
        or len(pool) != len(b["events"])
    ):
        raise ValueError("changed candidate pool")
    by_day: dict[str, list[Row]] = defaultdict(list)
    for f in fields:
        by_day[f["signal"]].append({k: v for k, v in f.items() if k != "signal"})
    if list(by_day) != list(dict.fromkeys(x["signal"] for x in pool)):
        raise ValueError("missing sector date")
    for group in by_day.values():
        if [r["group"] for r in group] != sorted(GROUPS) or any(
            r["etf"] != GROUPS[r["group"]][0]
            or r["strength"] != strength(r["share"], r["prior_share"])
            or (
                r["active"] is not None
                and (r["strength"] is None or r["active"] is not (r["share"] > r["prior_share"]))
            )
            for r in group
        ):
            raise ValueError("broken cross-section")
    for e, original, observed, row in zip(pool, comparisons, offers, b["events"], strict=True):
        d = e["signal"]
        group = by_day[d]
        sectors = {f["group"]: f for f in group}
        item = sectors[e["group"]]
        batch = [x for x in pool if x["signal"] == d]
        ranked = sorted(batch, key=lambda x: -(sectors[x["group"]]["strength"] or 0))
        data = dict(
            event=e["event"],
            group=e["group"],
            signal=d,
            entry=e["entry"],
            origin=e["seal"],
            share=item["share"],
            prior_share=item["prior_share"],
            active=item["active"],
            strength=item["strength"],
            order=batch.index(e) + 1,
            priority=ranked.index(e) + 1,
            qualifies=e["common"] >= 5,
            field_root=digest(group),
            entry_protocol=PROTOCOL,
        )
        expected = dict(data, evidence=digest(data))
        if (
            item["leader"] is not True
            or item["common"] is not True
            or item["active"] is None
            or item["etf"] != e["etf"]
            or observed != expected
            or row != {**original, **expected, "field": group}
            or row["admission"] != e["admission"]
            or list(row["codes"]) != list(e["picks"]["A"])
        ):
            raise ValueError("altered competition evidence")


def verify_fees(trades: list[Row], stats: Row, book: str, case: str) -> None:
    # Transaction cost sign, basis and rounding are checked against every filled order.
    totals: Counter[str] = Counter()
    for sale in trades:
        if sale["side"] not in ("buy", "sell") or sale["qty"] <= 0 or sale["price"] <= 0:
            raise ValueError("invalid trade")
        amount = value(sale["qty"], round(1000 * sale["price"]))
        expected = charges(
            sale["day"], True, sale["side"] == "sell", amount, case == "double", book == "C" and case == "adverse"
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


def verify_bridge(b: Row, s: Row, holdings: dict[str, list[Row]], dates: list[str]) -> None:
    cap = s["capacity"]
    rows = s["attribution"]
    entries = {e["event"]: e["entry"] for e in b["events"]}
    if (
        capacity(rows, entries) != cap
        or cents(cap["total"]) != cents(s["economics"]["spread"])
        or cents(cap["total"]) != sum(cents(cap[k]) for k in ("new_net", "displaced", "common"))
        or cents(cap["total"]) != sum(cents(cap[k]) for k in ("skip", "refill", "order"))
        or len(rows) != len(b["events"])
    ):
        raise ValueError("invalid allocation bridge")
    batches: dict[str, list[Candidate]] = defaultdict(list)
    lookup = {row["event"]: row for row in rows}
    for e, x in zip(b["events"], rows, strict=True):
        if (
            e["event"] != x["event"]
            or e["group"] != x["group"]
            or set(x["choices"]) != set(BOOKS)
            or any(
                cents(x[k]) != cents(x[a]) - cents(x[c])
                for k, a, c in (("total", "C", "R"), ("skip", "P", "R"), ("refill", "F", "P"), ("order", "C", "F"))
            )
            or (e["admission"] == "admitted") != x["choices"]["K"]["admitted"]
        ):
            raise ValueError("changed book attribution")
        batches[e["entry"]].append(Candidate(e["event"], e["group"], e["qualifies"], e["active"], e["strength"]))
    for book in BOOKS:
        held: dict[str, tuple[str, int]] = {}
        positions: dict[str, list[Row]] = defaultdict(list)
        for p in holdings[book]:
            positions[p["event"]].append(p)
        if set(positions) - set(lookup) or sum(cents(x[book]) for x in rows) != cents(s["stats"][book]["profit"]):
            raise ValueError("unreported holdings")
        for entry, items in batches.items():
            i = dates.index(entry)
            held = {g: pair for g, pair in held.items() if pair[1] > i}
            shadow = {v.key for v in items if lookup[v.key]["choices"]["R"]["admitted"]} if book == "P" else None
            choices = decide(items, {g: pair[0] for g, pair in held.items()}, book, shadow)
            for key, expected in choices.items():
                row = lookup[key]
                lots = positions[key]
                expiry = min(i + HOLD, len(dates))
                end = expiry
                if book != "K" and lots and all(z["closed"] for z in lots):
                    end = min(end, 1 + max(dates.index(z["through"]) for z in lots))
                if expected["admitted"]:
                    held[row["group"]] = (key, end)
                expected.update(buys=len(lots), released=dates[end] if end < expiry else None, slot_days=expiry - end)
                if (
                    len(lots) > 3
                    or (lots and not expected["admitted"])
                    or row["choices"][book] != expected
                    or cents(row[book]) != sum(cents(z["net"]) for z in lots)
                ):
                    raise ValueError("unexplained purchase, release or reservation")


def verify_sensitivity(b: Row) -> None:
    s = b["cases"]["standard"]
    expected = [(by, name) for by, name, _ in exclusions(b["events"])]
    if [(x["by"], x["value"]) for x in b["omissions"]] != expected or any(
        cents(x[col]) != cents(x["C"]) - cents(x[k])
        for x in b["omissions"]
        for k, col in zip(LINKED, ("spread", "hold", "universal"), strict=True)
    ):
        raise ValueError("invalid sector or year omissions")
    decisions = {x["event"]: x for x in s["attribution"]}
    actions = [
        (book, e["event"])
        for book in ("C", "R")
        for e in b["events"]
        if e["qualifies"] and (book == "C" or decisions[e["event"]]["choices"]["R"]["admitted"])
    ]
    if actions != [(x["book"], x["event"]) for x in b["influence"]]:
        raise ValueError("incomplete influence replays")
    for x in b["influence"]:
        k = x["book"]
        row = decisions[x["event"]]
        diff = cents(x["difference"])
        if (
            x["before"] != row["choices"][k]["admitted"]
            or (x["before"] and x["after"])
            or diff != cents(x["profit"]) - cents(s["stats"][k]["profit"])
            or diff != cents(x["direct"]) + cents(x["downstream"])
            or (not x["after"] and cents(x["direct"]) != -cents(row[k]))
            or cents(x["versus"]) != cents(s["capacity"]["total"]) + (diff if k == "C" else -diff)
        ):
            raise ValueError("changed counterfactual")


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
    complete = [x for x in statements["C", "full", "hold"] if x["complete"]]
    if [w["start"] for w in s["windows"]] != [m["month"] for m in complete[:-11]] or set(s["benchmarks"]) != set(
        LINKED
    ):
        raise ValueError("missing rolling month or benchmark")
    for ref in LINKED:
        pairs = bridge(statements["C", "full", "hold"], statements[ref, "full", "hold"])
        annual = []
        for n, w in enumerate(s["windows"]):
            start = w["start"]
            dates = [(m["month"], m["through"]) for m in complete[n : n + 12]]
            if any(
                [(m["month"], m["through"]) for m in statements[k, start, flow]] != dates
                for k in BOOKS
                for flow in ("draw", "hold")
            ):
                raise ValueError("shifted rolling period")
            result = amounts(bridge(statements["C", start, "hold"], statements[ref, start, "hold"]))
            row = dict(start=start, through=dates[-1][1], standalone=n % 12 == 0, **result)
            annual.append(row)
            if ref == "R" and any(w[k] != v for k, v in row.items()):
                raise ValueError("invalid rolling economics")
        rebuilt = charges_for(pairs, annual, s["equal"][ref]["matched"])
        if rebuilt != s["benchmarks"][ref] or (
            ref == "R" and any(s[k] != rebuilt[k] for k in ("months", "economics", "costs"))
        ):
            raise ValueError("incorrect benchmark, expenses or intervals")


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
        or report["source"]["patience_protocol"] != patience.PROTOCOL
        or report["groups"] != GROUPS
        or report["initial"] != INITIAL
        or report["withdrawal"] != MONTHLY
        or report["seed"] != SEED
        or report["draws"] != 10000
        or report["block"] != 4
    ):
        raise ValueError("unexpected competition study")
    if report["table_roots"] != {key: digest(rows) for key, rows in study.tables.items()}:
        raise ValueError("table commitment changed")
    batches: dict[tuple[str, str, str, str], list[Row]] = defaultdict(list)
    for table, records in study.tables.items():
        for row in records:
            case = row.get("case", "")
            scoped = table in (
                "decisions",
                "legs",
                "matched",
                "accounts",
                "monthly",
                "daily",
                "trades",
                "issues",
                "holdings",
                "windows",
                "costs",
                "attribution",
                "benchmarks",
            )
            if (case not in CASES if scoped else case != "") or ("book" in row and row["book"] not in BOOKS):
                raise ValueError("unknown case or book")
            book = row["book"] if table in ("daily", "legs", "trades", "matched", "issues", "holdings") else ""
            omit = {"band"}
            if case:
                omit.add("case")
            if book:
                omit.add("book")
            batches[table, row["band"], case, book].append({k: v for k, v in row.items() if k not in omit})
    for name, b in report["bands"].items():
        if (
            digest(batches["events", name, "", ""]) != b["parent"]["events"]
            or b["forecast_root"] != b["parent"]["confirmation"]
            or b["confirmation_root"] != b["parent"]["second"]
            or b["omissions"] != batches["omissions", name, "", ""]
        ):
            raise ValueError("unlinked opportunities")
        scheduled = batches["signals", name, "", ""]
        verify_offers(
            b,
            batches["events", name, "", ""],
            batches["comparisons", name, "", ""],
            batches["offers", name, "", ""],
            batches["field", name, "", ""],
        )
        if (scheduled[0]["execution"], scheduled[-1]["execution"]) != (b["from"], b["through"]):
            raise ValueError("invalid execution endpoints")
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
        fills = [
            {k: str(cell(v)) for k, v in r.items()}
            for r in study.tables["trades"]
            if r["band"] == name and r["case"] == "standard" and r["book"] in LINKED
        ]
        if digest(fills) != b["parent"]["fills"]:
            raise ValueError("changed parent fills")
        verify_sensitivity(b)
        for case, s in b["cases"].items():
            if (
                s["windows"] != batches["windows", name, case, ""]
                or [dict(reference=k, **r) for k in LINKED for r in s["benchmarks"][k]["costs"]]
                != batches["costs", name, case, ""]
                or [dict(against=k, **r) for k in LINKED for r in s["benchmarks"][k]["windows"]]
                != batches["benchmarks", name, case, ""]
                or [{k: v for k, v in x.items() if k != "choices"} for x in s["attribution"]]
                != batches["attribution", name, case, ""]
                or [
                    dict(book=k, event=x["event"], group=x["group"], **x["choices"][k])
                    for x in s["attribution"]
                    for k in BOOKS
                ]
                != batches["decisions", name, case, ""]
                or (case != "standard" and s["daily"])
                or batches["matched", name, case, "C"]
            ):
                raise ValueError("detached account evidence")
            verify_bridge(
                b, s, {k: batches["holdings", name, case, k] for k in BOOKS}, [x["execution"] for x in scheduled]
            )
            verify_rolling(s, batches["accounts", name, case, ""], batches["monthly", name, case, ""])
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
                verify_fees(batches["trades", name, case, book], account, book, case)
                raw = batches["legs", name, case, book]
                if efficiency(raw) != s["efficiency"][book]:
                    raise ValueError("capital-days mismatch")
                log = portfolio.Ledger(
                    daily=days, trades=batches["trades", name, case, book], post_open=[cents(x["post"]) for x in raw]
                )
                if legs(log) != raw or sum(cents(x["fees"]) for x in raw) != cents(account["costs"]):
                    raise ValueError("unreconciled leg")
                if book != "C":
                    pairs = [match(x, y) for x, y in zip(batches["legs", name, case, "C"], raw, strict=True)]
                    if (
                        pairs != batches["matched", name, case, book]
                        or explain(pairs, months, intervals=book in LINKED) != s["equal"][book]
                    ):
                        raise ValueError("unmatched exposure")
        if b["influence"] != batches["influence", name, "", ""]:
            raise ValueError("detached reprice")
        if verdict(base, b["random"]) != b["verdict"]:
            raise ValueError("unsupported verdict")
    if report["verdict"] != dict(
        report["bands"]["recent"]["verdict"], early_direction=report["bands"]["early"]["verdict"]["direction"]
    ):
        raise ValueError("changed conclusion")
