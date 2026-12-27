"""Fail closed on displaced decisions, contaminated breadth, changed labels or unreconciled accounts."""

from __future__ import annotations

import math
from collections import defaultdict
from statistics import fmean, median

from qp.research.industry import BANDS
from qp.research.leaders import HOLD
from qp.research.leaders.__main__ import check_chain
from qp.research.persistence import REVIEW
from qp.research.persistence.attribution import cents
from qp.research.personal.report import Row
from qp.research.trend.signals import digest

from . import BOOKS, CASES, CONTROLS, FORMAT, PROTOCOL, portfolio
from .attribution import reconcile, verdict
from .diagnostics import describe
from .exposure import explain, legs, match
from .signals import change, decisions, industry
from .study import LINKED, TABLES, Study, decision


def evidence(b: Row, scheduled: list[Row], breadth: list[Row], universe: list[Row]) -> None:
    check_chain(scheduled, b["parent"]["signal_root"])
    if (
        b["sessions"] != len(scheduled)
        or b["from"] != scheduled[0]["execution"]
        or b["through"] != scheduled[-1]["execution"]
        or b["parent"]["events"] != digest(b["events"])
        or [x for r in scheduled for x in r["events"]] != [x["seal"] for x in b["events"]]
    ):
        raise ValueError("changed source timeline")
    events = {x["event"]: x for x in b["events"]}
    if len(events) != b["onsets"] or sum(x["admission"] == "admitted" for x in events.values()) != b["admitted"]:
        raise ValueError("different original opportunities")
    dates = [scheduled[0]["signal"]] + [x["execution"] for x in scheduled]
    pos = {s: i for i, s in enumerate(dates)}
    if len(pos) != len(dates) or sorted(dates) != dates:
        raise ValueError("duplicate or unordered session")
    peers: dict[str, dict[str, list[float]]] = defaultdict(dict)
    for r in breadth:
        e = events[r["event"]]
        pool = peers[r["event"]]
        if (
            r["code"] in pool
            or r["code"] in e["picks"]["A"]
            or change(r["prices"]) != r["ret5"]
            or pos[r["asof"]] != pos[e["signal"]] + REVIEW
        ):
            raise ValueError("invalid ex-trio breadth")
        pool[r["code"]] = r["prices"]
    endpoints: dict[str, dict[str, Row]] = defaultdict(dict)
    for x in universe:
        group = endpoints[x["event"]]
        a, z = x["open0"], x["open1"]
        ret = z / a - 1 if a is not None and z is not None else None
        if (
            any(p is not None and not 0 < p < math.inf for p in (a, z))
            or ret != x["change"]
            or x["code"] in group
            or x["offset"] != REVIEW
            or x["horizon"] != HOLD - REVIEW
        ):
            raise ValueError("invalid endpoint or clock")
        group[x["code"]] = x
    expected = {
        (key, c)
        for key, e in events.items()
        if e["picks"] and pos[e["signal"]] + REVIEW < len(dates)
        for c in e["picks"]["A"]
    }
    if expected:
        check_chain(b["forecasts"], b["forecast_root"])
    elif b["forecast_root"] is not None:
        raise ValueError("unexpected forecast root")
    if set(peers) != {key for key, c in expected} or set(peers) != set(endpoints):
        raise ValueError("different peer populations")
    refs = {}
    for r in b["forecasts"]:
        key = r["event"], r["code"]
        if key not in expected:
            raise ValueError("duplicate or off-clock forecast")
        expected.remove(key)
        pool = peers[r["event"]]
        e = events[r["event"]]
        fields = industry(r["sector_prices"], r["market_prices"], pool)
        ret = change(r["prices"])
        pull = None if ret is None else ret < 0
        if (
            any(r[k] != v for k, v in fields.items())
            or r["protocol"] != PROTOCOL
            or r["origin"] != e["seal"]
            or r["eligible"] + 3 != e["eligible"]
            or r["signal"] != e["signal"]
            or r["slot"] not in (1, 2, 3)
            or e["picks"]["A"][r["slot"] - 1] != r["code"]
            or pos[r["asof"]] != pos[e["signal"]] + REVIEW
            or r["ret5"] != ret
            or r["pullback"] is not pull
            or r["orders"] != decisions(r["regime"], pull, r["lag"], r["warn"])
        ):
            raise ValueError("invalid signal")
        refs[key] = r
    if expected:
        raise ValueError("missing decision")
    for r in b["outcomes"]:
        f = refs.pop((r["event"], r["code"]), None)
        if not f:
            raise ValueError("unmatched outcome")
        key = r["event"]
        e = events[key]
        left = pos[f["asof"]] + 1
        right = left + HOLD - REVIEW
        group = endpoints[key]
        if set(group) != set(peers[key]) | set(e["picks"]["A"]):
            raise ValueError("forward membership changed")
        values = [group[c]["change"] for c in sorted(peers[key]) if group[c]["change"] is not None]
        mean = fmean(values) if len(values) >= f["needed"] else None
        change1 = group[r["code"]]["change"]
        relative = None if mean is None or change1 is None else change1 - mean
        if (
            r["forecast"] != f["seal"]
            or r["entry"] != e["entry"]
            or r["admission"] != e["admission"]
            or any(r[k] != f[k] for k in ("slot", "pullback", "regime", "asof", "ret5", "group", "warn", "lag"))
            or r["start"] != (dates[left] if left < len(dates) else None)
            or r["end"] != (dates[right] if right < len(dates) else None)
            or (
                right >= len(dates)
                and any(r[k] is not None for k in ("change", "worst", "rank", "market_return", "sector_return"))
            )
            or r["peers"] != len(values)
            or r["peer_return"] != mean
            or r["relative"] != relative
            or r["change"] != change1
            or r["rank"] != group[r["code"]]["rank"]
            or r["planned"] != ("R" in f["orders"])
        ):
            raise ValueError("unlinked forward period")
    if refs:
        raise ValueError("missing labels")


def controls(b: Row, rows: list[Row]) -> None:
    n = portfolio.RANDOM_PATHS
    if len(rows) != n * len(CONTROLS) or set(b["controls"]) != set(CONTROLS):
        raise ValueError("missing random paths")
    z = b["cases"]["standard"]
    for k, r in b["controls"].items():
        trials = [x for x in rows if x["control"] == k]
        profits = [x["profit"] for x in trials]
        if (
            [x["trial"] for x in trials] != list(range(1, n + 1))
            or r["paths"] != n
            or r["target"] != z["stats"]["R"]["profit"]
            or r["planned"] != z["split"]["R"]["due"]
            or r["median"] != median(profits)
            or r["at_least"] != sum(p >= r["target"] for p in profits)
            or r["equal"] != profits.count(r["target"])
        ):
            raise ValueError("misaligned random controls")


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
        raise ValueError("unexpected rotation study")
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
        scheduled = batches["signals", name, "", ""]
        evidence(b, scheduled, batches["breadth", name, "", ""], batches["universe", name, "", ""])
        controls(b, batches["random", name, "", ""])
        for field in ("events", "reviews", "forecasts", "outcomes", "diagnostics", "event_outcomes", "robustness"):
            if b[field] != batches[field, name, "", ""]:
                raise ValueError("detached observation")
        if set(b["cases"]) != set(CASES):
            raise ValueError("missing stress")
        base = b["cases"]["standard"]
        if digest({k: (base["stats"][k], base["daily"][k]) for k in LINKED}) != b["parent"]["accounts"]:
            raise ValueError("changed parent cash control")
        months = [x["month"] for x in base["months"] if x["complete"]]
        if describe(b["outcomes"], months) != (b["tests"], b["diagnostics"], b["robustness"], b["event_outcomes"]):
            raise ValueError("detached diagnostic")
        for case, s in b["cases"].items():
            for field in ("costs", "windows"):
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
                raw = batches["legs", name, case, book]
                log = portfolio.Ledger(
                    daily=days, trades=batches["trades", name, case, book], post_open=[cents(x["post"]) for x in raw]
                )
                if legs(log) != raw or sum(cents(x["fees"]) for x in raw) != cents(account["costs"]):
                    raise ValueError("unreconciled leg")
                if book != "A":
                    pairs = [match(x, y) for x, y in zip(raw, batches["legs", name, case, "A"], strict=True)]
                    if (
                        pairs != batches["matched", name, case, book]
                        or explain(pairs, months, intervals=book == "R") != s["equal"][book]
                    ):
                        raise ValueError("unmatched exposure")
            rows = batches["seats", name, case, ""]
            split, attr, impact = reconcile(rows, s["stats"])
            if (
                len(rows) != 18 * b["admitted"]
                or split != s["split"]
                or impact != s["impact"]
                or split["R"]["edge"] != s["economics"]["spread"]
                or attr != batches["attribution", name, case, ""]
                or (case == "standard" and (rows != s["seats"] or attr != s["attribution"]))
            ):
                raise ValueError("invalid contribution")
        if verdict(b["cases"], b["tests"]["admitted"], b["controls"]) != b["verdict"]:
            raise ValueError("unsupported verdict")
    if report["table_roots"] != {key: digest(rows) for key, rows in study.tables.items()}:
        raise ValueError("table commitment changed")
    if report["verdict"] != decision(report["bands"]):
        raise ValueError("changed conclusion")
