"""Fail closed on a missing batch, shifted clock, altered forecast, reallocated seat or broken ledger."""

from __future__ import annotations

import math
from collections import defaultdict
from statistics import fmean, median

from qp.research.industry import BANDS
from qp.research.leaders.__main__ import check_chain
from qp.research.personal.report import Row
from qp.research.trend.signals import digest

from . import BOOKS, CASES, FORMAT, HORIZONS, MIN_PEERS, PROTOCOL, REVIEW, portfolio
from .attribution import cents, reconcile, verdict
from .diagnostics import describe
from .signals import classify
from .study import LINKED, TABLES, Study


def validate_universe(b: Row, rows: list[Row]) -> None:
    """Re-rank the full t-frozen group. A missing endpoint must not silently become zero."""
    panels: dict[tuple[str, int, int], dict[str, Row]] = defaultdict(dict)
    for r in rows:
        panel = panels[r["event"], r["offset"], r["horizon"]]
        left, right = r["open0"], r["open1"]
        if any(p is not None and not (0 < p < math.inf) for p in (left, right)):
            raise ValueError("invalid endpoint")
        change = right / left - 1 if left is not None and right is not None else None
        if r["code"] in panel or change != r["change"]:
            raise ValueError("duplicate peer or altered return")
        panel[r["code"]] = r
    expected = {e["event"]: e["eligible"] for e in b["events"]}
    groups: dict[str, set[str]] = {}
    centers: dict[tuple[str, int, int], tuple[int, float | None]] = {}
    for key, cells in panels.items():
        if len(cells) != expected[key[0]] or groups.setdefault(key[0], set(cells)) != set(cells):
            raise ValueError("changed peer pool")
        valid = {c: x["change"] for c, x in cells.items() if x["change"] is not None}
        n = len(valid)
        order = sorted(valid, key=lambda c: (-valid[c], c))
        ranks = {c: i + 1 for i, c in enumerate(order)} if n >= MIN_PEERS else {}
        if any(ranks.get(c) != x["rank"] for c, x in cells.items()):
            raise ValueError("changed outcome order")
        centers[key] = n, fmean(valid.values()) if ranks else None
    if set(panels) != {(x["event"], x["offset"], x["horizon"]) for x in b["outcomes"]}:
        raise ValueError("missing outcome group")
    for x in b["outcomes"]:
        key = x["event"], x["offset"], x["horizon"]
        r = panels[key][x["code"]]
        n, ew = centers[key]
        change = r["change"]
        relative = change - ew if change is not None and ew is not None else None
        reason = "censored" if x["end"] is None else "missing" if change is None else "thin" if ew is None else ""
        if (x["rank"], x["change"], x["matched"], x["ew"], x["relative"], x["reason"]) != (
            r["rank"],
            change,
            n,
            ew,
            relative,
            reason,
        ):
            raise ValueError("detached price label")


def validate_controls(b: Row, rows: list[Row]) -> None:
    if len(rows) != 2 * portfolio.RANDOM_PATHS or set(b["controls"]) != {"P", "D"}:
        raise ValueError("incomplete random controls")
    for book, z in b["controls"].items():
        group = [r for r in rows if r["book"] == book]
        target = b["cases"]["standard"]["stats"][book]["profit"]
        if (
            [r["trial"] for r in group] != list(range(1, portfolio.RANDOM_PATHS + 1))
            or z["paths"] != len(group)
            or z["target"] != target
            or z["at_least"] != sum(r["profit"] >= target for r in group)
            or z["median"] != median(r["profit"] for r in group)
        ):
            raise ValueError("misaligned controls")


def validate_evidence(b: Row, scheduled: list[Row]) -> None:
    check_chain(scheduled, b["parent"]["signal_root"])
    if (
        b["sessions"] != len(scheduled)
        or b["from"] != scheduled[0]["execution"]
        or b["through"] != scheduled[-1]["execution"]
        or b["parent"]["events"] != digest(b["events"])
        or [x for row in scheduled for x in row["events"]] != [x["seal"] for x in b["events"]]
    ):
        raise ValueError("parent schedule changed")
    events = {x["event"]: x for x in b["events"]}
    if len(events) != b["onsets"] or sum(x["admission"] == "admitted" for x in events.values()) != b["admitted"]:
        raise ValueError("event counts differ")
    dates = [scheduled[0]["signal"]] + [x["execution"] for x in scheduled]
    pos = {d: i for i, d in enumerate(dates)}
    if len(pos) != len(dates) or dates != sorted(dates) or dates[:-1] != [x["signal"] for x in scheduled]:
        raise ValueError("broken calendar")
    forecast = b["forecasts"]
    if [(x["asof"], x["event"], x["slot"]) for x in forecast] != sorted(
        (x["asof"], x["event"], x["slot"]) for x in forecast
    ) or (not forecast and b["forecast_root"] is not None):
        raise ValueError("unordered forecasts")
    if forecast:
        check_chain(forecast, b["forecast_root"])
    expected = {
        (e["event"], c, o)
        for e in events.values()
        for c in e["picks"].get("A", [])
        for o in (0, REVIEW)
        if pos[e["signal"]] + o < len(dates)
    }
    refs = {}
    for x in forecast:
        key = x["event"], x["code"], x["offset"]
        if key not in expected:
            raise ValueError("unknown or duplicate forecast")
        expected.remove(key)
        e = events[x["event"]]
        if (
            x["origin"] != e["seal"]
            or x["protocol"] != PROTOCOL
            or x["group"] != e["group"]
            or x["eligible"] != e["eligible"]
            or not 0 <= x["peers"] <= e["eligible"]
            or x["name"] != e["names"][x["code"]]
            or x["signal"] != e["signal"]
            or pos[x["asof"]] != pos[e["signal"]] + x["offset"]
            or x["slot"] not in (1, 2, 3)
            or x["code"] != e["picks"]["A"][x["slot"] - 1]
            or x["peer"] != e["picks"]["M"][x["slot"] - 1]
        ):
            raise ValueError("misaligned forecast")
        fields = classify(x["prices"], x["amounts"], x["median"], x["peers"])
        if any(x[k] != v for k, v in fields.items()):
            raise ValueError("inconsistent score")
        refs[key] = x
    if expected:
        raise ValueError("missing forecast")
    needed = {(k, h) for k in refs for offset, h in HORIZONS if k[2] == offset}
    for r in b["outcomes"]:
        key = r["event"], r["code"], r["offset"]
        if (key, r["horizon"]) not in needed:
            raise ValueError("duplicate outcome")
        needed.remove((key, r["horizon"]))
        f = refs[key]
        start = pos[f["asof"]] + 1
        end = start + r["horizon"]
        if (
            r["forecast"] != f["seal"]
            or r["admission"] != events[r["event"]]["admission"]
            or r["entry"] != events[r["event"]]["entry"]
            or r["first"] != refs[r["event"], r["code"], 0]["state"]
            or r["group"] != f["group"]
            or any(r[k] != f[k] for k in ("slot", "asof", "score", "warn", "state"))
            or r["start"] != (dates[start] if start < len(dates) else None)
            or r["end"] != (dates[end] if end < len(dates) else None)
        ):
            raise ValueError("outcome starts before the decision or crosses its clock")
        rank = r["rank"]
        if rank is None:
            if not r["reason"] or r["top"] is not None or r["bottom"] is not None:
                raise ValueError("rank missing")
        elif (
            r["reason"]
            or r["end"] is None
            or not 1 <= rank <= r["matched"]
            or r["matched"] < MIN_PEERS
            or r["upper"] != (rank <= math.ceil(r["matched"] / 10))
            or r["lower"] != (rank > r["matched"] - math.ceil(r["matched"] / 10))
            or r["top"] != (rank <= 3)
            or r["bottom"] != (rank > r["matched"] - 3)
        ):
            raise ValueError("bad peer rank")
    if needed:
        raise ValueError("unlabelled forecast")
    names = [x["month"] for x in b["cases"]["standard"]["months"] if x["complete"]]
    if describe(b["outcomes"], names) != (b["diagnostics"], b["grades"], b["transitions"]):
        raise ValueError("diagnostic differs")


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
        raise ValueError("unexpected study")
    daily: dict[tuple[str, str, str], list[Row]] = defaultdict(list)
    seats: dict[tuple[str, str], list[Row]] = defaultdict(list)
    for x in study.tables["daily"]:
        daily[x["band"], x["case"], x["book"]].append({k: v for k, v in x.items() if k not in ("band", "case", "book")})
    for x in study.tables["seats"]:
        seats[x["band"], x["case"]].append({k: v for k, v in x.items() if k not in ("band", "case")})
    for name, b in report["bands"].items():
        scheduled = [{k: v for k, v in x.items() if k != "band"} for x in study.tables["signals"] if x["band"] == name]
        validate_evidence(b, scheduled)
        validate_universe(b, [r for r in study.tables["universe"] if r["band"] == name])
        validate_controls(b, [r for r in study.tables["random"] if r["band"] == name])
        for field in ("events", "forecasts", "outcomes", "diagnostics", "grades", "transitions"):
            if b[field] != [
                {k: v for k, v in x.items() if k != "band"} for x in study.tables[field] if x["band"] == name
            ]:
                raise ValueError("detached table")
        if set(b["cases"]) != set(CASES):
            raise ValueError("missing case")
        base = b["cases"]["standard"]
        if digest({k: (base["stats"][k], base["daily"][k]) for k in LINKED}) != b["parent"]["accounts"]:
            raise ValueError("changed parent cash control")
        for case, s in b["cases"].items():
            for field in ("costs", "windows"):
                if s[field] != [
                    {k: v for k, v in x.items() if k not in ("band", "case")}
                    for x in study.tables[field]
                    if x["band"] == name and x["case"] == case
                ]:
                    raise ValueError("detached scenario")
            for book in BOOKS:
                days = daily[name, case, book]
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
                if case in ("late", "partial", "adverse") and book != "P" and account != base["stats"][book]:
                    raise ValueError("asymmetric stress changed control")
                for x in days:
                    if (
                        cents(x["nav"]) != sum(cents(x[k]) for k in ("cash", "receivable", "invested"))
                        or cents(x["cash"]) != cents(x["available"]) + cents(x["unsettled"])
                        or not 0 <= x["available"] <= x["cash"]
                    ):
                        raise ValueError("invalid daily balance")
            rs = seats[name, case]
            attr, impact, split = reconcile(rs, s["stats"])
            if (
                len(rs) != 3 * b["admitted"]
                or split != s["split"]
                or impact != s["impact"]
                or split["edge"] != s["economics"]["spread"]
                or (case == "standard" and (rs != s["seats"] or attr != s["attribution"]))
            ):
                raise ValueError("invalid contribution")
        primary = next(x for x in b["diagnostics"] if x["scope"] == "admitted" and x["horizon"] == 20)
        if verdict(b["cases"], primary, b["controls"]["P"]) != b["verdict"]:
            raise ValueError("unsupported verdict")
    recent = report["bands"]["recent"]
    early = report["bands"]["early"]
    same = (recent["cases"]["standard"]["economics"]["spread"] > 0) == (
        early["cases"]["standard"]["economics"]["spread"] > 0
    )
    if report["verdict"] != {**recent["verdict"], "same_direction": same}:
        raise ValueError("changed study conclusion")
