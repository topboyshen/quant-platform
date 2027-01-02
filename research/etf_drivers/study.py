"""All 16 choices, including the previous baseline. No selection by performance."""

import json
from collections import Counter
from dataclasses import replace
from itertools import product

from research.etf_capture.__main__ import archive, write_csv
from research.etf_capture.capture import money
from research.etf_capture.engine import BOOKS, ZERO, check, replay
from research.etf_capture.outcomes import outcome
from research.etf_capture.sources import digest, inputs
from research.etf_seats.orders import strength
from research.etf_seats.study import charges

from .orders import BREAKOUT, RANK, SCENARIOS, TRAIL, WAIT, Priority, first_attempts

REFERENCE = "40b5d80c22228b43a049ac857379e31f13bb345bb5325dbf9bbd809e9c8d7a81"


def details(rows, account, attempts, policy):
    states = Counter(x["state"] for x in attempts)
    bought = account.funds()
    last = len(rows) - 1
    occupied = sum(
        (
            p.cost * ((p.end if p.end is not None else last) - p.start + 1)
            for p in bought
        ),
        ZERO,
    )
    # Count a retried fill only once. A later, independent signal for the same
    # code has its own source week and can never be credited to this ticket.
    fills = {p.item.key: p.start for p in bought}
    retries = sum(fills.get(x["id"]) == x["due"] for x in policy.tickets)
    for ticket in policy.tickets:
        check(fills.get(ticket["id"], ticket["due"]) == ticket["due"], "early retry")
    return {
        "attempts": states["attempt"],
        "expired": states["expired"],
        "pending": states["pending"],
        "deferred": sum(
            x["state"] == "attempt" and x["decision"] > x["signal"] for x in attempts
        ),
        "buys": len(bought),
        "retries": len(policy.tickets),
        "retry_buys": retries,
        "retry_pending": int(policy.pending is not None),
        "protected": sum(p.reason == "trail" for p in bought),
        "capital_days": money(occupied),
        **charges(rows, account),
    }


def generate(folder, seats, dest):
    tape, original, first, _ = inputs(folder)
    rows, original_orders, above, ends = tape
    raw = seats.read_bytes()
    check(digest(raw) == REFERENCE, "unexpected seats report")
    anchor = json.loads(raw)
    scores = strength(rows, first)
    signals = sum(not i.stock for day in original_orders for i in day)
    check(signals == 135, "unexpected ETF signal count")
    doc = {
        "version": 1,
        "reference": REFERENCE,
        "dates": original["periods"][0]["dates"],
        "eligible": rows[first]["date"],
        "signals": signals,
        "books": {},
    }
    orders = {}
    for confirm, lag in product((False, True), repeat=2):
        orders[confirm, lag] = first_attempts(rows, original_orders, confirm, lag)
        attempts = orders[confirm, lag][1]
        check(
            len({r["id"] for r in attempts}) == len(attempts) == signals, "source keys"
        )
        write_csv(dest / f"signals.{int(confirm)}.{int(lag)}.csv", attempts)
    for book in BOOKS:
        groups = {}
        for stress in SCENARIOS:
            cases = []
            late = stress in ("late", "both")
            friction = "slip" if stress in ("slip", "both") else "standard"
            for mask in range(16):
                queue, attempts = orders[bool(mask & BREAKOUT), late]
                policy = Priority(mask, scores, above)
                account = replay(
                    rows,
                    queue,
                    above,
                    ends,
                    book,
                    "trail" if mask & TRAIL else "fixed",
                    friction,
                    prioritize=policy,
                )
                result, extra = outcome(account)
                stats = details(rows, account, attempts, policy)
                if not late and mask in (0, RANK, RANK | WAIT):
                    idx = {0: 0, RANK: 1, RANK | WAIT: 2}[mask]
                    ref = anchor["books"][book][friction][idx]
                    check(
                        result == dict(ref["result"], label=account.rule)
                        and extra["reserve"] == ref["info"]["reserve"],
                        "seat comparison changed",
                    )
                label = f"d{mask:02d}"
                result["label"] = label
                cases.append(
                    {"result": result, "info": dict(stats, reserve=extra["reserve"])}
                )
                archive(dest, replace(account, rule=label, stress=stress))
                if policy.tickets:
                    write_csv(
                        dest / f"{book}.{stress}.{label}.tickets.csv", policy.tickets
                    )
            groups[stress] = cases
            print(book, stress, len(cases), "historical paths", flush=True)
        doc["books"][book] = groups
    return doc
