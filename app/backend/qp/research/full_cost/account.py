"""Independent ledgers sharing the original cash, lot and settlement engine."""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import fmean

from qp.research.personal.ledger import INITIAL, LOT, Account, Scenario
from qp.research.personal.market import Date, Market
from qp.research.personal.report import Row
from qp.research.return_sources.risk import LOOKBACK, Estimate, annual_volatility, schedule, size

LOW_INTERVAL = 60


@dataclass(frozen=True)
class Rates:
    commission: float = 0.0003
    minimum: float = 5.0
    slip: float = 0.0005
    buy_extra: float = 0
    sell_extra: float = 0

    def __post_init__(self) -> None:
        values = (self.commission, self.minimum, self.slip, self.buy_extra, self.sell_extra)
        if any(type(x) not in (int, float) or not math.isfinite(x) or x < 0 for x in values):
            raise ValueError("invalid charges")
        if self.minimum > INITIAL or self.commission + self.slip + max(self.buy_extra, self.sell_extra) >= 0.5:
            raise ValueError("charges exceed model bounds")


STANDARD = Rates()
DOUBLE = Rates(0.0006, 10, 0.001)
ADVERSE = Rates(slip=0.001)


class History:
    """All weights and adjusted returns for an interim check predate its open."""

    def __init__(self, market: Market):
        self.market = market
        self.plans = schedule(market)
        self.days = sorted(market.bars)
        self.index = {d: i for i, d in enumerate(self.days)}

    def retained_vol(self, day: Date, weights: dict[str, float]) -> float:
        stop = self.index[day]
        days = self.days[stop - LOOKBACK - 1 : stop]
        if len(days) != LOOKBACK + 1 or days[-1] != self.plans[day].signal:
            raise ValueError("invalid interim risk window")
        quotes = self.market.bars
        try:
            returns = [
                math.fsum(
                    w * (quotes[b][c].adjusted_close / quotes[a][c].adjusted_close - 1) for c, w in weights.items()
                )
                for a, b in zip(days, days[1:], strict=False)
            ]
        except (KeyError, ZeroDivisionError) as exc:
            raise ValueError("missing retained price") from exc
        return annual_volatility(returns)


@dataclass(frozen=True)
class Decision:
    blocked: frozenset[str]
    ai: list[str] | None
    status: str


class Book(Account):
    def __init__(
        self,
        market: Market,
        key: str,
        rates: Rates,
        *,
        history: History | None = None,
        decisions: dict[Date, Decision] | None = None,
        withdraw: bool = False,
        track: bool = False,
    ):
        if (history is None) == (decisions is None):
            raise ValueError("select one risk regime")
        if history is not None and (history.market is not market or key not in ("Mr", "Er", "L")):
            raise ValueError("invalid historical book")
        if decisions is not None and key not in ("G", "A", "L"):
            raise ValueError("invalid replica")
        super().__init__(market, Scenario("ew20", 1, withdraw))
        self.key, self.history, self.decisions = key, history, decisions
        self.fee, self.minimum, self.slip = rates.commission, rates.minimum, rates.slip
        self.buy_extra, self.sell_extra = rates.buy_extra, rates.sell_extra
        self.track = track
        self.daily: list[Row] = []
        self.checks: list[Row] = []
        self.reasons: dict[str, str] = {}
        self.scale = 1.0
        self.turnover = 0.0
        self.reductions: dict[str, int] = {}
        self.weights: list[dict[str, float]] = []

    def _target_fraction(self) -> float:
        return self.scale

    def _open(self, day: Date, deposit: float, fund: bool) -> None:
        # Snapshot before funding a withdrawal. Today's open never enters this estimate.
        self.prev_investible = self.balance - self.receivable
        self.reasons = {}
        super()._open(day, deposit, fund)

    def _interim(self, ranked: list[str]) -> tuple[dict[str, int], float | None]:
        kept = {c: q for c, q in self.original.items() if c in ranked}
        forecast = None
        self.scale = 1.0
        if self.history:
            if kept and self.prev_investible <= 0:
                raise ValueError("invalid prior balance")
            weights = {c: q * self.last[c] / self.prev_investible for c, q in kept.items()}
            forecast = self.history.retained_vol(self.day, weights)
            self.scale = size(forecast)
        desired = {}
        for c in sorted(self.held):
            held = self.held[c]
            if c not in kept:
                self.reasons[c] = "forced_exit"
                qty = 0
            else:
                n = kept[c]
                qty = min(held, max(0, n - LOT * math.ceil(n * (1 - self.scale) / LOT)))
                if qty == held:
                    continue
                self.reasons[c] = "risk_trim"
            if not self._tradable(c):
                self.issue(c, "rebalance_unfilled")
                continue
            desired[c] = qty
        return desired, forecast

    def _rebalance(self) -> None:
        signal, ranked = self.market.signals[self.day]
        if (
            signal >= self.day
            or (self.current_index and signal != self.market.sessions[self.current_index - 1])
            or len(ranked) < 8
            or len(set(ranked)) != len(ranked)
            or not set(ranked) <= self.market.names.keys()
        ):
            raise ValueError("invalid full-cost signal")
        gate = self.decisions[self.day] if self.decisions is not None else None
        target = ranked[:8] if self.key in ("Mr", "G") else ranked
        if self.key == "A":
            if (
                not gate
                or not gate.ai
                or len(set(gate.ai)) != 8
                or len(gate.ai) != 8
                or not set(gate.ai) <= set(ranked)
            ):
                raise ValueError("missing AI binding")
            target = gate.ai
        interim = self.key == "L" and self.session % LOW_INTERVAL != 0
        forecast = None
        restricted = []
        if interim:
            desired, forecast = self._interim(ranked)
            target = [c for c in ranked if c in self.held]
        else:
            if self.history:
                plan: Estimate = self.history.plans[self.day]
                if plan.signal != signal:
                    raise ValueError("wrong sizing date")
                forecast = plan.momentum if self.key == "Mr" else plan.equal
                self.scale = size(forecast)
            self.reasons = {c: "forced_exit" for c in self.held if c not in ranked}
            desired = self._desired(target)
            if gate:
                for c, qty in desired.items():
                    held = self.held.get(c, 0)
                    if c in gate.blocked and qty > held:
                        desired[c] = held
                        restricted.append(c)
        self.event("rebalance", signal=str(signal), targets=target)
        self._execute(desired)
        if self.track:
            self.checks.append(
                {
                    "day": str(self.day),
                    "signal": str(signal),
                    "mode": "reduce_only" if interim else "rebuild",
                    "forecast": forecast,
                    "scale": self.scale,
                    "eligible": ranked,
                    "targets": target,
                    "blocked": sorted(gate.blocked) if gate else [],
                    "restricted": restricted,
                    "score_status": gate.status if gate else None,
                    "desired": desired,
                    "held_after": self.held.copy(),
                    "reasons": self.reasons.copy(),
                }
            )

    def issue(self, code: str, kind: str) -> None:
        if kind == "below_lot" and code in self.reasons:
            kind = "rebalance_unfilled"
        super().issue(code, kind)
        if kind == "rebalance_unfilled":
            self.month.issues[-1]["purpose"] = self.reasons.get(code, "rebalance")

    def _fill(self, code: str, delta: int, reason: str) -> None:
        purpose = self.reasons.get(code, reason) if reason == "rebalance" else reason
        super()._fill(code, delta, purpose)
        trade = self.month.events[-1]
        ref = self._price(code)
        amount = abs(delta) * (ref * (1 + self.slip if delta > 0 else 1 - self.slip))
        extra = amount * (self.buy_extra if delta > 0 else self.sell_extra)
        trade.update(
            reference=ref,
            minimum_hit=self.minimum > 0 and amount * self.fee <= self.minimum,
            extra=round(extra, 6),
            before_qty=self.held.get(code, 0) - delta,
            after_qty=self.held.get(code, 0),
        )
        if purpose in ("risk_trim", "forced_exit"):
            self.reductions[purpose] = self.reductions.get(purpose, 0) + 1

    def _close(self, payment: float | None) -> None:
        before = self.balance
        fees = (self.month.commission, self.month.slippage, self.month.rounding)
        started = len(self.month.events)
        super()._close(payment)
        if not self.track:
            return
        if self.rule.withdraw or before <= 0 or self.balance <= 0 or self.month.deposit:
            raise ValueError("daily risk series requires a flow-free account")
        invested = {c: n * self.last[c] for c, n in self.held.items()}
        if abs(self.balance - math.fsum(invested.values()) - self.cash - self.receivable) > 1e-5:
            raise ValueError("unreconciled daily assets")
        self.weights.append({c: v / self.balance for c, v in invested.items()})
        volume = math.fsum(t["price"] * t["qty"] for t in self.month.events[started:] if t["kind"] in ("buy", "sell"))
        self.turnover += volume / before
        self.daily.append(
            {
                "day": str(self.day),
                "nav": round(self.balance, 6),
                "cash": self.cash,
                "available": round(max(0.0, self.cash - self.pending), 4),
                "receivable": round(self.receivable, 4),
                "invested": round(math.fsum(invested.values()), 6),
                "price_nav": round(self.balance - self.receivable, 6),
                "return": self.balance / before - 1,
                "drawdown": max(0.0, 1 - self.balance / self.assets.high),
                "commission": self.month.commission - fees[0],
                "slippage": self.month.slippage - fees[1],
                "rounding": self.month.rounding - fees[2],
                "volume": volume,
                "positions": {c: [n, self.last[c]] for c, n in sorted(self.held.items())},
            }
        )

    def stats(self, months: list[Row]) -> Row:
        if not self.daily or abs(math.fsum(m["net"] for m in months) - (self.balance - INITIAL)) > 0.01:
            raise ValueError("unbalanced full-cost ledger")
        fees = [t for m in months for t in m["events"] if t["kind"] in ("buy", "sell")]
        worst = self.assets
        signal = self.market.signals[self.market.sessions[0]][0]
        days = (self.market.sessions[-1] - signal).days
        recovery = (
            next((r["day"] for r in self.daily if r["day"] > worst.trough and not r["drawdown"]), None)
            if worst.trough
            else None
        )
        since = Date.fromisoformat(worst.start) if worst.start and worst.start != "initial" else signal
        by_day = [r["return"] for r in self.daily]
        return {
            "net": round(self.balance - INITIAL, 4),
            "end": months[-1]["ending"],
            "cash": self.cash,
            "available": self.daily[-1]["available"],
            "receivable": self.daily[-1]["receivable"],
            "price_net": round(self.balance - self.receivable - INITIAL, 4),
            "commission": round(math.fsum(r["commission"] for r in self.daily), 6),
            "slippage": round(math.fsum(r["slippage"] for r in self.daily), 6),
            "rounding": round(math.fsum(r["rounding"] for r in self.daily), 6),
            "turnover": round(math.fsum(r["volume"] for r in self.daily), 4),
            "fills": len(fees),
            "minimum_hits": sum(t["minimum_hit"] for t in fees),
            "forced_exit": self.reductions.get("forced_exit", 0),
            "risk_trim": self.reductions.get("risk_trim", 0),
            "unfilled": sum(i["kind"] == "rebalance_unfilled" for m in months for i in m["issues"]),
            "vol": annual_volatility(by_day) if len(by_day) > 1 else None,
            "cagr": (self.balance / INITIAL) ** (365.25 / days) - 1 if days >= 365 else None,
            "avg_exposure": fmean(sum(w.values()) for w in self.weights),
            "annual_turnover": self.turnover * 365.25 / days if days >= 365 else None,
            "drawdown": worst.maximum,
            "drop": round(worst.amount, 4),
            "peak": worst.start,
            "trough": worst.trough,
            "recovered": recovery,
            "underwater_calendar_days": (
                (Date.fromisoformat(recovery) if recovery else self.market.sessions[-1]) - since
            ).days
            if worst.trough
            else 0,
            "tail_5pct": fmean(sorted(by_day)[: math.ceil(len(by_day) * 0.05)]),
            "rebuilds": sum(c["mode"] == "rebuild" for c in self.checks),
            "interim": sum(c["mode"] == "reduce_only" for c in self.checks),
        }
