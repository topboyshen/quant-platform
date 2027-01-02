"""Chronological account replay. Input is the reviewed, frozen 21/9 comparison tape."""

from collections import Counter
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP
from decimal import Decimal as D

CAPITAL = D(300000)
BOOKS = ("base", "etf21", "etf30")
RULES = ("fixed", "weak", "trail", "extend", "combined")
STRESS = ("standard", "slip", "delay")
ZERO = D(0)


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def fen(value):
    return D(value).quantize(D("0.01"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Candidate:
    code: str
    source: str
    stock: bool

    @property
    def key(self):
        return self.source + "_" + self.code


def schedule(rows):
    # One attempt per source week, including a rejected first attempt.
    seen = set()
    queue = [[] for _ in rows]
    for t, prev in enumerate(rows[:-1], start=1):
        if prev["ready"] != 40:
            continue
        for code, source in sorted(prev["signals"].items()):
            item = Candidate(code, source, False)
            if item.key not in seen:
                check(source <= prev["date"] < rows[t]["date"], "late signal")
                queue[t].append(item)
                seen.add(item.key)
        for pick in prev["leaders"]:
            code = pick["code"]
            check(
                prev["stocks"][code][3] not in ("invalid", "missing"), "unpriced leader"
            )
            item = Candidate(code, prev["date"], True)
            check(item.key not in seen, "repeated leader")
            queue[t].append(item)
            seen.add(item.key)
    return queue


def fee(value, stock, sale, slip):
    if stock:
        # Only the recent sample is tradable and it starts after the 2023 duty cut.
        return (
            max(D(5), fen(value * D(".0003")))
            + fen(value * D(".001"))
            + fen(value * D(".00001"))
            + (fen(value * D(".0005")) if sale else 0)
        )
    impact = value * slip
    commission = max(D(5), (value - impact if sale else value + impact) * D(".0003"))
    return impact + commission


def price(bar, stock, opening=False):
    return D(bar[0 if opening else 1]) / 1000 if stock else bar[0 if opening else 3]


def purchase(bar, stock, budget, slip):
    opening = price(bar, stock, True)
    check(opening > 0, "invalid opening")
    units = int(budget // (opening * 100)) * 100
    while units:
        value = opening * units
        cost = value + fee(value, stock, False, slip)
        if cost <= budget:
            return units, cost, value
        units -= 100
    raise ValueError("not enough for one lot")


def entry(item, row, live, cash, limit, slip):
    stock = item.stock
    book = [p for p in live if p.item.stock]
    used = sum(p.cost for p in book)
    if stock:
        if any(p.item.code == item.code for p in book):
            return "stock_duplicate", None
        if used + 30000 > 90000:
            return "stock_limit", None
        if cash < 30000:
            return "stock_cash", None
        bar = row["stocks"][item.code]
        check(bar[3] not in ("missing", "invalid"), "unpriced open")
        if bar[3] == "action":
            return "stock_action", None
        if bar[0] * 1000 >= bar[2] * 1095:
            return "limit_up", None
        return "buy", purchase(bar, True, D(30000), slip)
    bar = row["etfs"][item.code]
    # None of the frozen ETF orders require an intraday liquidity test.
    # Never infer a fill at the open from that day's later high or low.
    check(
        abs(bar[0] - bar[4]) < D(".095") * bar[4],
        "ETF entry requires a separate liquidity review",
    )
    if len(live) - len(book) >= 3:
        return "etf_slots", None
    order = purchase(bar, False, limit // 3, slip)
    if sum(p.cost for p in live) - used + order[1] > limit:
        return "etf_limit", None
    if cash - order[1] < CAPITAL - limit - used:
        return "stock_reserve", None
    return "buy", order


@dataclass(frozen=True)
class Mark:
    t: int
    gross: D  # wealth / cost before frictions, including distributions
    net: D  # at the close with estimated selling costs
    above: bool
    open_net: D


@dataclass
class Trade:
    item: Candidate
    start: int
    units: int
    cost: D
    raw: D
    cashflow: D = ZERO
    value: D = ZERO
    blocked: str = ""
    end: int | None = None
    received: D | None = None
    reason: str = "open"
    history: list[Mark] = field(default_factory=list)
    armed: bool = False
    high: D = ZERO
    down: int = 0
    horizon: int = 20
    pending: int | None = None
    cue: str = ""
    trigger: int | None = None

    @property
    def profit(self):
        return (
            (self.value if self.received is None else self.received)
            + self.cashflow
            - self.cost
        )

    def adjust(self, change):
        dividend, bonus, capital, source = change
        check(source, "unverified action")
        distribution = fen(self.units * D(dividend))
        tax = (
            fen(self.units * (D(dividend) + D(bonus)) / 5) if self.item.stock else ZERO
        )
        self.units = int(self.units * (1 + D(bonus) + D(capital)))
        check(self.units > 0, "zero shares")
        self.cashflow += distribution - tax
        return distribution, tax

    def observe(self, mark, rule, lag):
        """A close can only schedule a later exit. Day 19 decides on extension."""
        self.history.append(mark)
        age = mark.t - self.start + 1
        check(age == len(self.history), "missing trading day")
        if self.pending is not None:
            return
        self.high = max(self.high, mark.gross)
        self.down = 0 if mark.above else self.down + 1
        if age >= 2 and mark.net > 0 and mark.above:
            self.armed = True
        fade = self.armed and self.down == 2
        cue = ""
        if age < 20:
            if rule in ("weak", "combined") and fade:
                cue = "weak"
            if (
                rule == "trail"
                and self.high >= D("1.10")
                and mark.gross <= self.high * D(".95")
            ):
                cue = "trail"
            if (
                not cue
                and rule in ("extend", "combined")
                and age == 19
                and mark.above
                and mark.gross >= D("1.10")
            ):
                self.horizon = 40
        elif self.horizon == 40 and self.down == 2:
            cue = "late_weak"
        if cue:
            self.cue = cue
            self.trigger = mark.t
            self.pending = mark.t + lag


@dataclass
class Account:
    book: str
    rule: str
    stress: str
    trades: dict[str, Trade] = field(default_factory=dict)
    events: list[dict] = field(default_factory=list)
    daily: list[dict] = field(default_factory=list)
    legs: list[dict] = field(default_factory=list)

    def funds(self):
        return [p for p in self.trades.values() if not p.item.stock]


def replay(
    rows,
    queue,
    above,
    ends,
    book,
    rule,
    stress="standard",
    *,
    orders=None,
    prioritize=None,
):
    """A study may order the prior close's requests before the opening auction."""
    check(orders is None or rule == "fixed", "competing exit policies")
    check(orders is None or prioritize is None, "competing order policies")
    check(book in BOOKS and rule in RULES and stress in STRESS, "unknown scenario")
    check(len(rows) == len(queue) == len(above) and len(rows) > 1, "incomplete tape")
    account = Account(book, rule, stress)
    limit = D(300000 if book == "etf30" else 210000)
    slip = D(".001" if stress == "slip" else ".0005")
    cash = CAPITAL
    accrued = turnover = costs = ZERO
    pnl = Counter()
    live = {}
    months = 0
    for t in range(1, len(rows)):
        today = rows[t]
        day = today["date"]
        months += day in ends
        # Same-open proceeds and seats are not available for these orders.
        requests = (
            queue[t]
            if orders is None
            else orders(t, tuple(queue[t]), tuple(live.values()))
        )
        if prioritize is not None:
            # Unlike the swap policy, an entry policy cannot mutate existing
            # trades or schedule exits. It sees only already occupied seats.
            seats = tuple(
                (p.item.code, p.start) for p in live.values() if not p.item.stock
            )
            requests = prioritize(t, tuple(requests), seats)
        for item in requests:
            if item.stock and book != "base":
                continue
            reason, fill = entry(item, today, list(live.values()), cash, limit, slip)
            before = cash
            if fill is not None:
                units, debit, value = fill
                check(
                    item.key not in account.trades and 0 < debit <= cash,
                    "invalid debit",
                )
                live[item.key] = account.trades[item.key] = Trade(
                    item, t, units, debit, value
                )
                cash -= debit
                turnover -= value
                costs += debit - value
                pnl[item.stock] -= debit
                account.legs.append(
                    {
                        "day": day,
                        "id": item.key,
                        "side": "buy",
                        "shares": units,
                        "delta": -debit,
                        "cash": cash,
                    }
                )
            account.events.append(
                {
                    "day": day,
                    "id": item.key,
                    "code": item.code,
                    "asset": "stock" if item.stock else "etf",
                    "signal": rows[t - 1]["date"],
                    "source": item.source,
                    "decision": reason,
                    "cash_before": before,
                    "cash_after": cash,
                }
            )
        groups = (
            [p for p in live.values() if not p.item.stock],
            [p for p in live.values() if p.item.stock],
        )
        check(
            cash >= 0
            and all(
                len(group) <= 3 and sum(p.cost for p in group) <= ceiling
                for group, ceiling in zip(groups, (limit, CAPITAL - limit), strict=True)
            ),
            "account limits",
        )
        # Book next-open sales before scheduled closing sales. No day-trading of the proceeds.
        for key, p in sorted(live.items(), key=lambda pair: pair[1].pending != t):
            stock, code = p.item.stock, p.item.code
            bar = today["stocks" if stock else "etfs"][code]
            if t > p.start and code in today["actions"]:
                prior = p.units
                gross, tax = p.adjust(today["actions"][code])
                accrued += gross - tax
                pnl[stock] += gross - tax
                costs += tax
                turnover += gross
                account.legs.append(
                    {
                        "day": day,
                        "id": key,
                        "side": "action",
                        "shares": prior,
                        "new_shares": p.units,
                        "distribution": gross,
                        "dividend_tax": tax,
                        "delta": ZERO,
                        "cash": cash,
                    }
                )
            age = t - p.start + 1
            at_open = p.pending == t
            p.value = price(bar, stock, at_open) * p.units
            if stock and bar[3] != "ok":
                check(bar[3] == "action", "missing stock mark")
                p.blocked = "stock_basis"
            if not stock and not at_open:
                opened = bar[0] * p.units
                p.observe(
                    Mark(
                        t,
                        (p.value + p.cashflow) / p.raw,
                        p.profit - fee(p.value, False, True, slip),
                        above[t][code],
                        opened + p.cashflow - p.cost - fee(opened, False, True, slip),
                    ),
                    rule,
                    2 if stress == "delay" else 1,
                )
            if p.blocked or (not at_open and age != p.horizon):
                continue
            if stock and bar[1] * 1000 <= bar[2] * 905:
                p.blocked = "stock_exit_limit"
                continue
            if not stock:
                # A gap down of at least 9.5% at a hypothetical open is not assumed executable.
                locked = (
                    bar[0] <= bar[4] * D(".905")
                    if at_open
                    else bar[3] <= bar[4] * D(".905")
                    and bar[1] <= bar[2] * D("1.000001")
                )
                check(not locked, "ETF exit requires a separate liquidity review")
            amount = price(bar, stock, at_open) * p.units
            charge = fee(amount, stock, True, slip)
            p.end, p.received = t, amount - charge
            p.reason = p.cue if at_open else "day" + str(age)
            pnl[stock] += p.received
            cash += p.received
            costs += charge
            turnover += amount
            account.legs.append(
                {
                    "day": day,
                    "id": key,
                    "side": "sell",
                    "shares": p.units,
                    "delta": p.received,
                    "cash": cash,
                    "exit": p.reason,
                }
            )
            del live[key]
        mv = Counter()
        used = Counter()
        for p in live.values():
            mv[p.item.stock] += p.value
            used[p.item.stock] += p.cost
        nav = cash + accrued + sum(mv.values())
        gross = turnover + sum(mv.values())
        check(
            nav - CAPITAL == gross - costs == sum(pnl.values()) + sum(mv.values()),
            "profit bridge",
        )
        account.daily.append(
            {
                "day": day,
                "cash": cash,
                "receivable": accrued,
                "etf_mv": mv[False],
                "stock_mv": mv[True],
                "etf_occupied": used[False],
                "stock_occupied": used[True],
                "nav": nav,
                "gross": gross,
                "frictions": costs,
                "etf_gain": pnl[False] + mv[False],
                "stock_gain": pnl[True] + mv[True],
                "curve": fen(nav - 600 - 300 * months),
            }
        )
    check(
        sum(p.profit for p in account.trades.values()) == nav - CAPITAL,
        "trade attribution",
    )
    return account
