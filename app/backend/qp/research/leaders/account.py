"""Precommitted sector slots, T+1 exits and independent cash paths. No position is replaced after a refusal."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from qp.research.industry import BY_CODE
from qp.research.personal.ledger import INITIAL, MONTHLY
from qp.research.personal.report import Row
from qp.research.trend.signals import digest

from . import BOOKS, CASES, HOLD, SEATS
from .execution import Fees, Lot, charges, collar, quantity, refusal, value
from .signals import Event
from .tape import Tape

CAPITAL = int(INITIAL * 100)
DRAW = int(MONTHLY * 100)


@dataclass
class Journal:
    daily: list[Row] = field(default_factory=list)
    trades: list[Row] = field(default_factory=list)
    issues: list[Row] = field(default_factory=list)
    holdings: list[Row] = field(default_factory=list)
    months: list[Row] = field(default_factory=list)


class Account:
    """Ex-date receivables cannot fund entries or meet withdrawals."""

    def __init__(self, tape: Tape, book: str, case: str, *, draw: bool = False, trace: bool = False):
        if book not in (*BOOKS, "random") or case not in CASES:
            raise ValueError("unknown comparison")
        self.tape = tape
        self.book = book
        self.case = case
        self.draw = draw
        self.trace = trace
        self.cash = self.available = self.nav = self.high = self.month_open = CAPITAL
        self.double = case == "double"
        self.adverse = book == "A" and case == "adverse"
        self.half = book == "A" and case == "partial"
        self.late = book == "A" and case == "late"
        self.receivable = self.paid = self.missed = 0
        self.lots: dict[str, Lot] = {}
        self.journal = Journal()
        self.expenses: Counter[str] = Counter()
        self.failures: Counter[str] = Counter()
        self.buy_count = self.sell_count = self.skipped = self.retries = self.total_traded = 0
        self.distributed = self.tax = self.closed_pnl = 0
        self.exposure_sum = self.max_exposure = self.dd = 0.0
        self.peak = self.trough = self.high_date = ""
        self.drop = 0
        self.days = self.participation = 0
        self.i = -1
        self.day = ""
        self.seal: str | None = None

    def issue(self, kind: str, event: str, c: str, why: str, **data: object) -> None:
        self.failures[why] += 1
        if kind == "buy":
            self.skipped += 1
        if kind == "sell":
            self.retries += 1
        if self.trace:
            self.journal.issues.append(dict(day=self.day, kind=kind, event=event, code=c, reason=why, **data))

    def pay_fees(self, amount: int, stock: bool, sell: bool) -> Fees:
        fee = charges(self.day, stock, sell, amount, self.double, self.adverse)
        self.expenses["commission"] += fee.commission
        self.expenses["stamp"] += fee.stamp
        self.expenses["transfer"] += fee.transfer
        self.expenses["slippage"] += fee.slippage
        self.total_traded += amount
        return fee

    def trade(self, lot: Lot, sell: bool, limit: int, price: int, fee: Fees) -> None:
        if not self.trace:
            return
        self.journal.trades.append(
            dict(
                day=self.day,
                event=lot.event,
                group=lot.group,
                code=lot.code,
                side="sell" if sell else "buy",
                limit=limit / 1000,
                price=price / 1000,
                qty=lot.qty,
                amount=value(lot.qty, price) / 100,
                commission=fee.commission / 100,
                stamp=fee.stamp / 100,
                transfer=fee.transfer / 100,
                slippage=fee.slippage / 100,
                cash_after=self.cash / 100,
                settled_after=self.available / 100,
            )
        )

    def finish_lot(self, lot: Lot, amount: int, sold: bool) -> int:
        net = amount - lot.cost + lot.gross_cash - lot.withheld - lot.fees
        if self.trace:
            self.journal.holdings.append(
                dict(
                    event=lot.event,
                    group=lot.group,
                    code=lot.code,
                    entry=self.tape.stamp(lot.entered),
                    through=self.day,
                    closed=sold,
                    days=self.i - lot.entered,
                    cost=lot.cost / 100,
                    value=amount / 100,
                    gross_cash=lot.gross_cash / 100,
                    tax=lot.withheld / 100,
                    fees=lot.fees / 100,
                    net=net / 100,
                    stale=lot.missing,
                    discrepancies=lot.discrepancies,
                )
            )
        return net

    def apply_actions(self) -> None:
        for c, lot in self.lots.items():
            action = self.tape.actions.get((self.i, c))
            if not action:
                continue
            if not action.known:
                self.issue("action", lot.event, c, "late_notice")
                continue
            original = lot.qty
            old = lot.invested()
            gross, tax = lot.ex(action)
            self.receivable += gross - tax
            self.distributed += gross
            self.tax += tax
            if self.tape.quote(self.i, c) is None:
                # A stale market value must not count both the old full price and detached entitlements.
                lot.mark = max(0, round((old - gross) * 10 / lot.qty))
            self.issue(
                "action",
                lot.event,
                c,
                "conversion_estimated" if action.conversion else "pending_rights",
                before=original,
                after=lot.qty,
                gross=gross / 100,
                tax=tax / 100,
            )

    def exits(self) -> None:
        for c, lot in list(self.lots.items()):
            if lot.due > self.i:
                continue
            if self.i <= lot.entered:
                raise ValueError("same-session resale")
            prev = self.tape.quote(self.i - 1, c)
            stock = c not in BY_CODE
            limit = collar(prev.close, True, stock) if prev else 0
            why = refusal(self.tape, self.i, c, True, limit)
            if why:
                self.issue("sell", lot.event, c, why, limit=limit / 1000)
                continue
            q = self.tape.quote(self.i, c)
            if q is None:
                raise ValueError("missing sale")
            gross = value(lot.qty, q.opening)
            fee = self.pay_fees(gross, stock, True)
            lot.fees += fee.total()
            self.cash += gross - fee.total()
            self.available = min(self.available, self.cash)
            self.sell_count += 1
            self.trade(lot, True, limit, q.opening, fee)
            self.closed_pnl += self.finish_lot(lot, gross, True)
            del self.lots[c]

    def include_seat(self, event: Event, code: str) -> bool:
        """A subclass may leave a pre-budgeted seat empty, without resizing the other tickets."""
        return True

    def entries(self, events: list[Event], random: dict[str, tuple[str, ...]] | None) -> None:
        if not events:
            return
        room = max(0, self.nav // 2 - sum(x.invested() for x in self.lots.values()))
        self.enter_groups(events, random, room, 0)

    def enter_groups(
        self, events: list[Event], random: dict[str, tuple[str, ...]] | None, room: int, reserved: int
    ) -> None:
        """Respect any capital already committed to replacement orders at this auction."""
        for e in events:
            codes = random[e.key] if random is not None else e.picks[self.book]
            stock = self.book != "F"
            seats = SEATS if stock else 1
            if (
                self.i != e.t + 1 + int(self.late)
                or len(set(codes)) != len(codes)
                or len(codes) != seats
                or any((c in BY_CODE) == stock for c in codes)
            ):
                raise ValueError("orders outside the plan")
            old_group = any(p.group == e.group for p in self.lots.values())
            budget = min(room, self.nav // 6, max(0, self.available - reserved - (DRAW if self.draw else 0)))
            room -= budget
            for c in codes:
                if not self.include_seat(e, c):
                    self.issue("filter", e.key, c, "held_cash")
                    continue
                if old_group or c in self.lots:
                    self.issue("buy", e.key, c, "unclosed")
                    continue
                self.buy_seat(e, c, stock, budget // seats)

    def buy_seat(self, e: Event, c: str, stock: bool, ticket: int) -> None:
        """A single preallocated order shared by initial and replacement purchases."""
        prev = self.tape.quote(self.i - 1, c)
        limit = collar(prev.close, False, stock) if prev else 0
        if stock:
            member = e.members[c]
            if member["reason"]:
                raise ValueError("stock outside the roster")
            ticket = min(ticket, int(member["amount"] / 10))
        qty = quantity(self.day, stock, ticket, limit, self.double, self.adverse, self.half) if limit else 0
        why = refusal(self.tape, self.i, c, False, limit)
        if why or not qty:
            self.issue("buy", e.key, c, why or "below_lot", limit=limit / 1000, budget=ticket / 100, planned=qty)
            return
        q = self.tape.quote(self.i, c)
        if q is None:
            raise ValueError("missing purchase")
        amount = value(qty, q.opening)
        fee = self.pay_fees(amount, stock, False)
        debit = amount + fee.total()
        if debit > ticket or debit > self.available or qty % 100:
            raise ValueError("cash limit violated")
        self.available -= debit
        self.cash -= debit
        lot = Lot(e.key, e.group, c, self.i, e.t + 1 + HOLD, qty, q.opening, amount, fee.total())
        self.lots[c] = lot
        self.buy_count += 1
        self.trade(lot, False, limit, q.opening, fee)

    def mark(self) -> int:
        total = 0
        for c, lot in self.lots.items():
            q = self.tape.quote(self.i, c)
            if q is None:
                self.issue("mark", lot.event, c, "stale_close")
                lot.missing += 1
            else:
                if lot.entered < self.i:
                    last = self.tape.quote(self.i - 1, c)
                    if last:
                        action = self.tape.actions.get((self.i, c))
                        multiplier = 1.0
                        detached = 0.0
                        if action and action.known:
                            multiplier += float(action.bonus + action.capital)
                            detached = 1000 * float(action.cash)
                        gap = (q.close * multiplier + detached) / last.close - q.adjusted / last.adjusted
                        if abs(gap) > 0.01:
                            lot.discrepancies += 1
                            self.issue("mark", lot.event, c, "rights_gap", gap=gap)
                lot.mark = q.close
            total += lot.invested()
        return total

    def advance(
        self, i: int, enter: list[Event], month_end: bool, complete: bool, random: dict[str, tuple[str, ...]] | None
    ) -> None:
        if self.i >= 0 and i != self.i + 1:
            raise ValueError("missing account day")
        self.i = i
        self.day = self.tape.stamp(i)
        self.days += 1
        opening = self.nav
        self.available = self.cash
        self.apply_actions()
        self.exits()
        self.entries(enter, random)
        held = self.mark()
        before = self.cash + self.receivable + held
        if before < 0 or not 0 <= self.available <= self.cash:
            raise ValueError("invalid settlement")
        if before > self.high:
            self.high = before
            self.high_date = self.day
        dd = 1 - before / self.high
        if dd > self.dd:
            self.dd = dd
            self.peak, self.trough, self.drop = self.high_date or "initial", self.day, self.high - before
        due = DRAW if self.draw and complete and month_end else 0
        paid = min(self.available, due)
        self.cash -= paid
        self.available -= paid
        self.paid += paid
        self.missed += due - paid
        self.nav = before - paid
        if self.nav < 0:
            raise ValueError("withdrawal overdraw")
        exposure = held / before if before else 0.0
        self.exposure_sum += exposure
        self.max_exposure = max(self.max_exposure, exposure)
        self.participation += int(bool(self.lots))
        if self.trace:
            row = dict(
                day=self.day,
                opening=opening / 100,
                nav=self.nav / 100,
                cash=self.cash / 100,
                available=self.available / 100,
                unsettled=(self.cash - self.available) / 100,
                invested=held / 100,
                receivable=self.receivable / 100,
                paid=paid / 100,
                shortfall=(due - paid) / 100,
                exposure=exposure,
                drawdown=dd if not self.draw else None,
                positions={c: [lot.qty, lot.mark / 1000] for c, lot in self.lots.items()},
                planned=[e.key for e in enter],
                previous=self.seal,
            )
            self.seal = digest(row)
            self.journal.daily.append(dict(**row, seal=self.seal))
        if month_end and self.book != "random":
            self.journal.months.append(
                dict(
                    month=self.day[:7],
                    through=self.day,
                    complete=complete,
                    opening=self.month_open / 100,
                    ending=self.nav / 100,
                    net=(self.nav + paid - self.month_open) / 100,
                    cash=self.cash / 100,
                    available=self.available / 100,
                    invested=held / 100,
                    receivable=self.receivable / 100,
                    paid=paid / 100,
                    gap=(due - paid) / 100,
                    deposit=0,
                )
            )
            self.month_open = self.nav

    def summary(self) -> Row:
        residual = sum(self.finish_lot(lot, lot.invested(), False) for lot in self.lots.values())
        if (
            self.closed_pnl + residual != self.nav + self.paid - CAPITAL
            or self.receivable != self.distributed - self.tax
        ):
            raise ValueError("unreconciled holding attribution")
        return dict(
            profit=(self.nav + self.paid - CAPITAL) / 100,
            nav=self.nav / 100,
            cash=self.cash / 100,
            available=self.available / 100,
            receivable=self.receivable / 100,
            gross_cash=self.distributed / 100,
            tax=self.tax / 100,
            invested=(self.nav - self.receivable - self.cash) / 100,
            open_lots=len(self.lots),
            paid=self.paid / 100,
            gap=self.missed / 100,
            drawdown=self.dd if not self.draw else None,
            peak=self.peak if not self.draw else None,
            trough=self.trough if not self.draw else None,
            drop=self.drop / 100 if not self.draw else None,
            costs=sum(self.expenses.values()) / 100,
            turnover=self.total_traded / CAPITAL,
            mean_exposure=self.exposure_sum / self.days,
            max_exposure=self.max_exposure,
            days=self.days,
            active_days=self.participation,
            buys=self.buy_count,
            sells=self.sell_count,
            blocked=self.skipped,
            retries=self.retries,
            issues=dict(self.failures),
            seal=self.seal,
            **{k: self.expenses[k] / 100 for k in ("commission", "slippage", "transfer", "stamp")},
        )


def run(
    tape: Tape,
    lo: int,
    hi: int,
    events: list[Event],
    ends: set[int],
    book: str,
    case: str,
    *,
    draw: bool = False,
    trace: bool = False,
    random: dict[str, tuple[str, ...]] | None = None,
) -> tuple[Row, Journal]:
    a = Account(tape, book, case, draw=draw, trace=trace)
    if (random is None) != (book != "random") or hi < lo or lo <= 0:
        raise ValueError("invalid ledger inputs")
    slots: dict[int, list[Event]] = defaultdict(list)
    for e in events:
        if not lo <= e.t + 1 <= hi:
            raise ValueError("foreign event")
        slots[e.t + 1 + int(a.late)].append(e)
    for i in range(lo, hi + 1):
        a.advance(i, slots.get(i, []), i in ends or i == hi, i in ends, random)
    return a.summary(), a.journal
