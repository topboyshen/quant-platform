"""Performance and the arithmetic contribution of trades that changed with seat availability."""

from .capture import money, ratio
from .engine import CAPITAL, ZERO, D, check, fee


def outcome(account):
    daily = account.daily
    last = daily[-1]
    high = CAPITAL
    dd = drop = ZERO
    for v in daily:
        high = max(high, v["curve"])
        if 1 - v["curve"] / high > dd:
            dd = 1 - v["curve"] / high
            drop = high - v["curve"]
    etfs = account.funds()
    closed = [p for p in etfs if p.end is not None]
    check(len(closed) == sum(p.reason != "open" for p in etfs), "unclosed ETF")
    open_value = sum(
        fee(
            p.value,
            p.item.stock,
            True,
            D(".001") if account.stress == "slip" else D(".0005"),
        )
        for p in account.trades.values()
        if p.end is None
    )
    # Retain unrounded turnover and charges here. The curve itself is in fen.
    return {
        "label": account.rule,
        "curve": [money(d["curve"]) for d in daily],
        "gross": float(last["gross"]),
        "frictions": float(last["frictions"]),
        "etf_gain": float(last["etf_gain"]),
        "stock_gain": float(last["stock_gain"]),
        "overhead": 5400,
        "time_cost": 4800,
        "net": money(last["curve"] - CAPITAL),
        "dd": ratio(dd, 1),
        "drop": money(drop),
        "trades_etf": len(closed),
        "trades_stock": sum(
            p.item.stock and p.end is not None for p in account.trades.values()
        ),
    }, {
        "buys": len(etfs),
        "extended": sum(p.horizon == 40 for p in etfs),
        "signals": sum(p.reason in ("weak", "trail", "late_weak") for p in etfs),
        "reserve": money(last["nav"] - CAPITAL - open_value - 10200),
        "top": money(sum(sorted((p.profit for p in closed), reverse=True)[:5])),
    }


def changes(old, new):
    left = {p.item.key: p for p in old.funds()}
    right = {p.item.key: p for p in new.funds()}
    same = left.keys() & right.keys()
    added = right.keys() - left.keys()
    displaced = left.keys() - right.keys()
    added_net = sum(right[k].profit for k in added)
    displaced_net = sum(left[k].profit for k in displaced)
    common = sum(right[k].profit - left[k].profit for k in same)
    check(
        new.daily[-1]["etf_gain"] - old.daily[-1]["etf_gain"]
        == common + added_net - displaced_net,
        "ETF displacement",
    )
    return {
        "common": money(common),
        "added": len(added),
        "added_net": money(added_net),
        "displaced": len(displaced),
        "displaced_net": money(displaced_net),
    }
