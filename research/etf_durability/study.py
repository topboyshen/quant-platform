"""Symmetric daily removal of market profits and of matched ETF contributions."""

from collections import Counter
from itertools import accumulate

from research.etf_capture.capture import money, ratio
from research.etf_capture.engine import CAPITAL, ZERO, check, fen


def summarize(curve):
    high = CAPITAL
    worst = drop = ZERO
    for value in curve:
        check(value > 0, "insolvent scenario")
        high = max(high, value)
        loss = (high - value) / high
        if loss > worst:
            worst, drop = loss, high - value
    return {
        "net": money(curve[-1] - CAPITAL),
        "dd": ratio(worst, 1),
        "drop": money(drop),
        "curve": [money(v) for v in curve],
    }


def largest_month(dates, base, plan):
    prior = ZERO
    by_month = Counter()
    for d, b, p in zip(dates, base, plan, strict=True):
        by_month[d[:7]] += p - b - prior
        prior = p - b
    return min(by_month, key=lambda k: (-by_month[k], k))


def largest_trades(base, plan):
    # Use a shared identifier even when only one side entered. An avoided
    # losing trade can matter more than a new winning trade.
    impact = min(
        base.keys() | plan.keys(),
        key=lambda k: (base.get(k, ZERO) - plan.get(k, ZERO), k),
    )
    winner = min(plan, key=lambda k: (-plan[k], k))
    return impact, winner


def increments(values):
    last = ZERO
    for value in values:
        yield value - last
        last = value


def event_deltas(rows, account, key):
    """Reconstruct gross and net economic P&L from the fills, including splits."""
    bought = account.trades.get(key)
    if bought is None:
        return {}
    check(not bought.item.stock, "expected an ETF source")
    legs = [leg for leg in account.legs if leg["id"] == key]
    check(legs[0]["side"] == "buy" and legs[0]["delta"] == -bought.cost, "entry")
    shares = legs[0]["shares"]
    rights = prior = prior_net = ZERO
    changes = {l["day"]: l for l in legs if l["side"] == "action"}
    move = {}
    code = bought.item.code
    for t in range(bought.start, (bought.end or len(rows) - 1) + 1):
        d = rows[t]["date"]
        if d in changes:
            change = changes[d]
            check(
                shares == change["shares"] and not change["dividend_tax"],
                "ETF entitlement",
            )
            shares = change["new_shares"]
            rights += change["distribution"]
        sold = t == bought.end
        # A trailing stop uses the next opening even if that is day 20.
        col = 0 if sold and bought.reason == "trail" else 3
        value = rows[t]["etfs"][code][col] * shares
        gross = value + rights - bought.raw
        if sold:
            check(legs[-1]["day"] == d and legs[-1]["side"] == "sell", "exit")
        net = (legs[-1]["delta"] if sold else value) + rights - bought.cost
        move[d] = (gross - prior, fen(net) - prior_net)
        prior, prior_net = gross, fen(net)
    check(net == bought.profit and shares == bought.units, "ETF contribution")
    return move


def remove(daily, expenses, event, month, *, net=False):
    """Union by day: in the selected month the entire account is already masked."""
    deduction = ZERO
    result = []
    gross = increments(x["gross"] for x in daily)
    realized = increments(fen(x["nav"]) - CAPITAL for x in daily)
    for row, cost, gross_move, net_move in zip(
        daily, expenses, gross, realized, strict=True
    ):
        date = row["day"]
        if date[:7] == month:
            deduction += net_move if net else gross_move
        elif date in event:
            deduction += event[date][int(net)]
        result.append(fen(row["nav"] - cost - deduction))
    return result


def paths(rows, account, changed, ends, month, key, winner):
    daily = account.daily
    costs = [600 + 300 * n for n in accumulate(int(x["day"] in ends) for x in daily)]
    check(
        costs[-1] == 10200
        and all(
            fen(row["nav"] - c) == row["curve"]
            for a in (account, changed)
            for row, c in zip(a.daily, costs, strict=True)
        ),
        "personal costs",
    )
    trade = event_deltas(rows, account, key)
    best = event_deltas(rows, account, winner)
    return {
        "raw": [x["curve"] for x in daily],
        "month": remove(daily, costs, {}, month),
        "trade": remove(daily, costs, trade, None),
        "joint": remove(daily, costs, trade, month),
        "winner": remove(daily, costs, best, None),
        "bothWinner": remove(daily, costs, best, month),
        "netMonth": remove(daily, costs, {}, month, net=True),
        "netTrade": remove(daily, costs, trade, None, net=True),
        "netJoint": remove(daily, costs, trade, month, net=True),
        "skip": [x["curve"] for x in changed.daily],
        "skipMonth": remove(changed.daily, costs, {}, month),
    }
