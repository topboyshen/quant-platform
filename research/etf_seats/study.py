"""Full-account arithmetic for competing orders. All opportunity labels are ex post."""

import json
from collections import Counter
from dataclasses import replace
from decimal import Decimal as D
from statistics import median

from research.etf_capture.__main__ import archive, write_csv
from research.etf_capture.capture import money, opportunity_tables
from research.etf_capture.engine import BOOKS, ZERO, check, replay
from research.etf_capture.outcomes import changes, outcome
from research.etf_capture.sources import check_baseline, digest, inputs

from .orders import RULES, STRESSES, Router, strength

PIN = "835ac9a33920798c499905d805bf48bb2fe53392e62a9c13c9bc9fdb9f21c0c6"


def run(tape, scores, book, rule, stress, only=None):
    check(stress in STRESSES, "unknown transaction scenario")
    router = Router(rule, scores, tape[2], stress in ("lag", "both"), only)
    acct = replay(
        *tape,
        book,
        "fixed",
        "slip" if stress in ("slip", "both") else "standard",
        orders=router,
    )
    return acct, router


def classify(acct, router, labels):
    days = {row["day"]: i for i, row in enumerate(acct.daily, 1)}
    first = {}
    later = {}
    counts = Counter()
    for event in acct.events:
        if event["asset"] != "etf":
            continue
        k = event["id"]
        if k in first:
            check(
                k not in later and first[k]["decision"] == "etf_slots",
                "unplanned retry",
            )
            later[k] = event
            continue
        first[k] = event
        t = days[event["day"]]
        check(labels[k]["day"] == event["day"], "shifted original attempt")
        bucket = {
            "buy": "first",
            "etf_slots": "prior" if t in router.full else "same",
            "stock_reserve": "cash",
            "etf_limit": "cash",
        }[event["decision"]]
        counts[bucket] += 1
        if labels[k]["gross"] is not None:
            counts["mature"] += 1
            if labels[k]["gross"] >= D(".10"):
                counts["big_" + bucket] += 1
    check(first.keys() == labels.keys(), "missing original signal")
    tickets = []
    for ticket in router.tickets:
        k = ticket["new"]
        wait = ticket["kind"] == "wait"
        counts["waits" if wait else "swaps"] += 1
        old = acct.trades[ticket["old"]]
        check(first[k]["decision"] == "etf_slots", "candidate not rejected")
        if wait:
            scheduled = old.start + 19
            check(
                old.end == (scheduled if scheduled <= len(days) else None),
                "deferred expiry",
            )
        else:
            check(
                old.end == ticket["attempt"] and old.reason == "swap",
                "failed early sale",
            )
        attempt = later.pop(k, None)
        if ticket["due"] > len(days):
            check(not attempt and k not in acct.trades, "future fill")
            result = "pending"
        else:
            check(attempt and days[attempt["day"]] == ticket["due"], "retry mismatch")
            result = attempt["decision"]
        if result == "buy":
            check(
                old.end < acct.trades[k].start == ticket["due"],
                "reused same-day proceeds",
            )
            counts["wait_buys" if wait else "swap_buys"] += 1
            if (labels[k]["gross"] or ZERO) >= D(".10"):
                counts["big_late"] += 1
        else:
            counts["pending" if result == "pending" else "failed"] += 1
        tickets.append(dict(**ticket, result=result))
    check(not later, "orphaned retry")
    check(
        counts["swaps"] == sum(p.reason == "swap" for p in acct.funds()), "swap count"
    )
    names = "first prior same cash mature big_first big_prior big_same big_cash big_late swaps waits swap_buys wait_buys failed pending"
    return {k: counts[k] for k in names.split()}, tickets


def charges(rows, acct):
    volume = frictions = ZERO
    for p in acct.funds():
        volume += p.raw
        frictions += p.cost - p.raw
        if p.end is not None:
            gross = (
                rows[p.end]["etfs"][p.item.code][0 if p.reason == "swap" else 3]
                * p.units
            )
            volume += gross
            frictions += gross - p.received
    impact = volume * D("0.001" if acct.stress == "slip" else "0.0005")
    marked = [p for p in acct.trades.values() if p.item.stock and p.end is None]
    locked = [p for p in marked if p.blocked]
    return {
        "volume": money(volume),
        "commission": money(frictions - impact),
        "slippage": money(impact),
        "stock_cost": money(acct.daily[-1]["frictions"] - frictions),
        "stock_open": len(marked),
        "stock_locked": len(locked),
        "locked_gain": money(sum(p.profit for p in locked)),
    }


def trial(tape, acct, router, labels, baseline, ranked, dest, stress):
    result, extra = outcome(acct)
    result["label"] = router.rule
    info, tickets = classify(acct, router, labels)
    check(
        extra["buys"] == info["first"] + info["swap_buys"] + info["wait_buys"],
        "fill count",
    )
    info.update(reserve=extra["reserve"], **charges(tape[0], acct))
    if dest:
        archive(dest, replace(acct, stress=stress, rule=router.rule))
        if tickets:
            write_csv(dest / f"{acct.book}.{stress}.{router.rule}.tickets.csv", tickets)
    return {
        "result": result,
        "info": info,
        "impact": changes(baseline, acct),
        "ranked": changes(ranked, acct),
    }


def isolated(tape, scores, reference, chances, dest):
    """Allow one qualifying switch at a time and keep all subsequent cash consequences."""
    ref, _ = outcome(reference)
    rows = []
    for t in chances:
        path, router = run(tape, scores, "base", "switch", "standard", t)
        check(
            len(router.tickets) == 1 and router.tickets[0]["attempt"] == t,
            "single change",
        )
        ticket = router.tickets[0]
        value, _ = outcome(path)
        rows.append(
            dict(
                **ticket,
                filled=ticket["new"] in path.trades,
                delta=money(D(str(value["net"])) - D(str(ref["net"]))),
                dd=value["dd"],
                drop=value["drop"],
                better=value["net"] > ref["net"],
                lower=value["dd"] < ref["dd"],
            )
        )
    if rows and dest:
        write_csv(dest / "base.single.csv", rows)
    differences = [D(str(r["delta"])) for r in rows]
    return {
        "cases": [
            {
                "day": tape[0][r["decision"]]["date"],
                **{key: r[key] for key in ("filled", "delta", "dd", "drop")},
            }
            for r in rows
        ],
        "count": len(rows),
        "filled": sum(r["filled"] for r in rows),
        "better": sum(r["better"] for r in rows),
        "lower": sum(r["lower"] for r in rows),
        "both": sum(r["better"] and r["lower"] for r in rows),
        "median": money(median(differences)) if rows else None,
        "best": money(max(differences)) if rows else None,
        "worst": money(min(differences)) if rows else None,
    }


def generate(folder, previous, dest):
    tape, original, first, files = inputs(folder)
    check(digest(previous.read_bytes()) == PIN, "unexpected ETF reference")
    rows = tape[0]
    scores = strength(rows, first)
    doc = {
        "version": 1,
        "reference": PIN,
        "dates": original["periods"][0]["dates"],
        "eligible": rows[first]["date"],
        "books": {},
    }
    original_account = replay(*tape, "base", "fixed")
    _, signals = opportunity_tables(rows, first, original_account)
    labels = {r["id"]: r for r in signals}
    check(len(labels) == len(signals) == 135, "unexpected signal count")
    write_csv(dest / "labels.csv", signals)

    previous_doc = json.loads(previous.read_bytes())
    for book in BOOKS:
        groups = {}
        for stress in STRESSES:
            entries = {k: run(tape, scores, book, k, stress) for k in RULES}
            base = entries["fixed"][0]
            rank, router = entries["rank"]
            if stress == "standard":
                print(book, check_baseline(base, files, original), flush=True)
                if book == "base":
                    doc["single"] = isolated(tape, scores, rank, router.chances, dest)
            trials = [
                trial(tape, acct, r, labels, base, rank, dest, stress)
                for acct, r in entries.values()
            ]
            anchor = previous_doc["books"][book]["trials"][base.stress][0]
            check(
                trials[0]["result"] == anchor["result"]
                and trials[0]["info"]["reserve"] == anchor["info"]["reserve"],
                "previous ETF account",
            )
            groups[stress] = trials
        doc["books"][book] = groups
    return doc
