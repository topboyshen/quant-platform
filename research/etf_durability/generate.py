"""Reconcile both accounts to the original driver study, then stress their paths."""

import json
from dataclasses import replace
from itertools import accumulate

from research.etf_capture.__main__ import archive, write_csv
from research.etf_capture.capture import money
from research.etf_capture.engine import BOOKS, CAPITAL, ZERO, D, check, fee, replay
from research.etf_capture.outcomes import outcome
from research.etf_capture.sources import digest, inputs
from research.etf_drivers.orders import SCENARIOS, TRAIL, WAIT, Priority, first_attempts
from research.etf_seats.orders import strength

from .study import largest_month, largest_trades, paths, summarize

REFERENCE = "99cdbd5cc53498214ae910415fdc62f159ebf3c61ce43cc3be088023a62e67f7"
RULES = {"base": 0, "plan": TRAIL | WAIT}


def omit(queue, key):
    other = [[i for i in day if i.stock or i.key != key] for day in queue]
    check(sum(map(len, queue)) - sum(map(len, other)) == 1, "expected one ETF event")
    return other


def reserved(account):
    # Fee to liquidate the remaining marked positions, not a simulated sale.
    slip = D(".001") if account.stress == "slip" else D(".0005")
    return sum(
        (
            fee(p.value, p.item.stock, True, slip)
            for p in account.trades.values()
            if p.end is None
        ),
        ZERO,
    )


def one_group(tape, scores, book, mode, ref, dest, summary):
    rows, orders, above, ends = tape
    queue, requests = first_attempts(rows, orders, False, int(mode in ("late", "both")))
    check(
        len({x["id"] for x in requests}) == len(requests) == 135, "unexpected sources"
    )
    friction = "slip" if mode in ("slip", "both") else "standard"

    def run(mask, schedule, prefix):
        account = replay(
            rows,
            schedule,
            above,
            ends,
            book,
            "trail" if mask & TRAIL else "fixed",
            friction,
            prioritize=Priority(mask, scores, above),
        )
        archive(dest, replace(account, rule=f"{prefix}{mask:02d}", stress=mode))
        return account

    original = {}
    profits = {}
    for side, mask in RULES.items():
        account = run(mask, queue, "d")
        result, extra = outcome(account)
        check(
            result == dict(ref[mask]["result"], label=account.rule)
            and extra["reserve"] == ref[mask]["info"]["reserve"],
            "driver study changed",
        )
        original[side] = account
        profits[side] = {p.item.key: p.profit for p in account.funds()}

    month = largest_month(
        [r["date"] for r in rows[1:]],
        *([r["curve"] for r in a.daily] for a in original.values()),
    )
    trade, winner = largest_trades(profits["base"], profits["plan"])
    remaining = omit(queue, trade)

    def impact(key):
        week, code = key.split("_")
        return {
            "week": week,
            "code": code,
            **{s: money(v.get(key, ZERO)) for s, v in profits.items()},
        }

    data = {}
    for side, mask in RULES.items():
        current = original[side]
        alternative = run(mask, remaining, "skip")
        curves = paths(rows, current, alternative, ends, month, trade, winner)
        for name, curve in curves.items():
            snapshot = summarize(curve)
            data.setdefault(name, {})[side] = snapshot
            account = alternative if name in ("skip", "skipMonth") else current
            high = accumulate(curve, max, initial=CAPITAL)
            next(high)
            fall = max(peak - value for peak, value in zip(high, curve, strict=True))
            summary.append(
                {
                    "book": book,
                    "mode": mode,
                    "variant": name,
                    "side": side,
                    "month": month,
                    "trade": trade,
                    "winner": winner,
                    "net": snapshot["net"],
                    "dd": snapshot["dd"],
                    "drop": snapshot["drop"],
                    "max_cash_drop": money(fall),
                    "account_frictions_before_mask": money(
                        account.daily[-1]["frictions"]
                    ),
                    "personal": 10200,
                    "net_after_exit_reserve_on_rounded_curve": money(
                        curve[-1] - CAPITAL - reserved(account)
                    ),
                }
            )
    return {
        "month": month,
        "trade": impact(trade),
        "winner": impact(winner),
        "paths": data,
    }


def generate(folder, drivers, dest):
    tape, original, first, _ = inputs(folder)
    rows = tape[0]
    raw = drivers.read_bytes()
    check(digest(raw) == REFERENCE, "unexpected driver report")
    anchor = json.loads(raw)
    dates = [r["date"] for r in rows[1:]]
    check(
        dates == original["periods"][0]["dates"] == anchor["dates"]
        and rows[first]["date"] == anchor["eligible"],
        "calendar mismatch",
    )
    scores = strength(rows, first)
    summary = []
    books = {
        book: {
            mode: one_group(
                tape, scores, book, mode, anchor["books"][book][mode], dest, summary
            )
            for mode in SCENARIOS
        }
        for book in BOOKS
    }
    write_csv(dest / "summary.csv", summary)
    return {
        "version": 1,
        "reference": REFERENCE,
        "dates": dates,
        "eligible": rows[first]["date"],
        "books": books,
    }
