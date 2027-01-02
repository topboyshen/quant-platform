"""Ex-post diagnostics only. No label is used to select, fund or close a trade."""

from collections import Counter
from decimal import Decimal as D

from .engine import ZERO, Trade, check, fen

LEVELS = (8, 10, 15)


def money(value):
    return float(fen(value))


def ratio(top, bottom):
    return round(float(top / bottom), 10) if bottom else None


def path(rows, code, start, intraday, overnight, counts):
    """Price movement on one original unit, without reinvesting cash or double counting positions."""
    units, cash, captured, neutral = D(1), ZERO, ZERO, ZERO
    initial = prior = rows[start]["etfs"][code][0]
    for t in range(start, start + 20):
        bar = rows[t]["etfs"][code]
        if t > start and code in rows[t]["actions"]:
            dist, bonus, split = map(D, rows[t]["actions"][code][:3])
            cash += units * dist
            units *= 1 + bonus + split
        opening = units * bar[0] + cash
        end = units * bar[3] + cash
        if t > start:
            neutral += (opening - prior) * counts[0][t] / 40
            if t in overnight:
                captured += opening - prior
        neutral += (end - opening) * counts[1][t] / 40
        if t in intraday:
            captured += end - opening
        prior = end
    return (end - initial) / initial, captured / initial, neutral / initial


def opportunity_tables(rows, first, account):
    dates = {r["day"]: i for i, r in enumerate(account.daily, 1)}
    codes = sorted(rows[first]["etfs"])
    held = {c: set() for c in codes}
    nights = {c: set() for c in codes}
    attempts = {c: set() for c in codes}
    for p in account.funds():
        end = p.end or len(rows) - 1
        held[p.item.code].update(range(p.start, end + 1))
        nights[p.item.code].update(range(p.start + 1, end + 1))
    counts = tuple(
        Counter(t for times in mapping.values() for t in times)
        for mapping in (nights, held)
    )
    events = [r for r in account.events if r["asset"] == "etf"]
    for event in events:
        attempts[event["code"]].add(dates[event["day"]])
    windows = []
    index = {}
    for start in range(first, len(rows) - 19):
        span = range(start, start + 20)
        for c in codes:
            gross, captured, neutral = path(rows, c, start, held[c], nights[c], counts)
            days = len(held[c].intersection(span))
            continuous = days == 20 and nights[c].issuperset(
                range(start + 1, start + 20)
            )
            status = (
                ("full" if continuous else "partial")
                if days
                else ("denied" if not attempts[c].isdisjoint(span) else "silent")
            )
            check(days or captured == 0, "gain without exposure")
            check(not continuous or gross == captured, "incomplete return bridge")
            value = {
                "start": rows[start]["date"],
                "end": rows[start + 19]["date"],
                "code": c,
                "offset": (start - first) % 20,
                "days": days,
                "status": status,
                "gross": gross,
                "captured": captured,
                "neutral": neutral,
            }
            windows.append(value)
            index[(start, c)] = value
    signals = []
    for event in events:
        key = event["id"]
        t = dates[event["day"]]
        mark = index.get((t, event["code"]))
        trade = account.trades.get(key)
        check(
            bool(mark) == (t + 19 < len(rows))
            and (not trade or bool(mark) == bool(trade.end)),
            "maturity",
        )
        signals.append(
            {
                "day": event["day"],
                "id": key,
                "decision": event["decision"],
                "gross": mark["gross"] if mark else None,
                "net": trade.profit if trade else None,
            }
        )
    return windows, signals


def market(windows, target, offset):
    region = [w for w in windows if w["offset"] == offset]
    waves = [w for w in region if w["gross"] >= target]
    c = Counter(w["status"] for w in waves)
    total = sum(w["gross"] for w in waves)
    owned = sum(w["captured"] for w in waves)
    return {
        "total": len(region),
        "big": len(waves),
        "full": c["full"],
        "partial": c["partial"],
        "silent": c["silent"],
        "denied": c["denied"],
        "capture": ratio(owned, total),
        "neutral": ratio(sum(w["neutral"] for w in waves), total),
    }


def coverage(windows, signals, threshold):
    target = D(threshold) / 100
    by_start = [market(windows, target, i) for i in range(20)]
    mature = [s for s in signals if s["gross"] is not None]
    big = [s for s in mature if s["gross"] >= target]
    c = Counter(s["decision"] for s in big)
    bought = [s for s in big if s["decision"] == "buy"]
    check(
        set(c) <= {"buy", "etf_slots", "stock_reserve", "etf_limit"},
        "unmapped rejection",
    )
    counts = {
        "total": len(signals),
        "mature": len(mature),
        "big": len(big),
        "bought": len(bought),
        "slots": c["etf_slots"],
        "cash": c["stock_reserve"] + c["etf_limit"],
        "net": money(sum(s["net"] for s in bought)),
    }
    return {"threshold": threshold, "windows": by_start, "signals": counts}


def trade_path(p, threshold=D("1.10")):
    marks = p.history
    check(
        p.end is not None and len(marks) == 20 and p.profit == marks[-1].net,
        "fixed trade",
    )
    high = max(marks[1:], key=lambda m: m.net)
    peak = max(ZERO, high.net)
    kept = max(ZERO, p.profit)
    lost = min(ZERO, p.profit)
    bucket = (
        "big"
        if marks[-1].gross >= threshold
        else "faded"
        if max(m.gross for m in marks) >= threshold
        else "other"
    )
    return {
        "id": p.item.key,
        "entry": p.start,
        "exit": p.end,
        "bucket": bucket,
        "peak": peak,
        "peak_day": high.t - p.start + 1 if peak else None,
        "kept": kept,
        "back": peak - kept,
        "loss": lost,
        "net": p.profit,
    }


def profit(group):
    sums = {
        k: money(sum(r[k] for r in group))
        for k in ("peak", "kept", "back", "loss", "net")
    }
    return dict(
        n=len(group),
        positive=sum(r["peak"] > 0 for r in group),
        reversed=sum(r["peak"] > 0 and r["net"] < 0 for r in group),
        **sums,
    )


def fading(p):
    # Only look through D19. Keep the decision exit distinct from the final fixed exit.
    observer = Trade(p.item, p.start, p.units, p.cost, p.raw)
    for mark in p.history[:-1]:
        observer.observe(mark, "weak", 1)
        if observer.pending is not None:
            age = mark.t - p.start + 1
            peak = max(x.net for x in p.history[1:age])
            nxt = p.history[age].open_net
            check(4 <= age <= 19 and peak > 0, "premature confirmation")
            return {
                "id": p.item.key,
                "age": age,
                "peak": peak,
                "signal": mark.net,
                "next": nxt,
                "final": p.profit,
                "difference": nxt - p.profit,
            }
    return None


def giveback(account):
    done = [p for p in account.funds() if p.end is not None]
    paths = [trade_path(p) for p in done]
    fades = [q for p in done if (q := fading(p)) is not None]
    sums = {
        k: money(sum(r[k] for r in fades))
        for k in ("peak", "signal", "next", "final", "difference")
    }
    turn = dict(
        n=len(fades),
        better=sum(r["difference"] > 0 for r in fades),
        worse=sum(r["difference"] < 0 for r in fades),
        **sums,
    )
    groups = {
        k: profit([r for r in paths if r["bucket"] == k])
        for k in ("big", "faded", "other")
    }
    open_funds = [p for p in account.funds() if p.end is None]
    return (
        {
            "all": profit(paths),
            "groups": groups,
            "turn": turn,
            "open": len(open_funds),
            "marked": money(sum(p.profit for p in open_funds)),
        },
        paths,
        fades,
    )
