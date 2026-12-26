"""Ex-post explanations. Neither the counterfactual nor future prices feed the signal."""

from __future__ import annotations

import math
from statistics import fmean

from qp.research.personal.ledger import INITIAL
from qp.research.personal.market import Date
from qp.research.personal.report import Row

from .account import Ledger
from .signals import Plan, Tape


def _fork(account: Ledger, tape: Tape, start: int) -> Ledger:
    """Restore only the immediately preceding closing balance sheet. Do not rewind the basket clock."""
    other = Ledger(tape, account.plans, "M", account.case, track=True)
    other.session = other.current_index = start
    if start:
        prev = account.daily[start - 1]
        other.cash = prev["cash"]
        other.receivable = prev["receivable"]
        other.held = {c: p[0] for c, p in prev["positions"].items()}
        other.last = {c: p[1] for c, p in prev["positions"].items()}
        other.ceilings = prev["ceilings"].copy()
        other.remaining = tuple(prev["basket"])
        other.base = prev["base"]
        other.balance = other.cash + other.receivable + sum(n * other.last[c] for c, n in other.held.items())
        if abs(other.balance - prev["nav"]) > 0.0001:
            raise ValueError("incorrect counterfactual opening")
    return other


def _span(a: Ledger, tape: Tape, start: int, stop: int, closed: bool, rows: list[Row]) -> Row:
    branch = _fork(a, tape, start)
    opening = branch.balance
    dates = tape.market.sessions
    days = dates[start : stop + 1]
    daily = a.daily[start : stop + 1]
    last_t = last_m = opening
    fees = slip = rounding = plus = minus = missed = peak = giveback = 0.0
    for day, t in zip(days, daily, strict=True):
        branch._open(day, 0, False)
        branch._close(None)
        m = branch.daily[-1]
        dc = t["commission"] - m["commission"]
        ds = t["slippage"] - m["slippage"]
        dr = t["rounding"] - m["rounding"]
        gross_t = t["nav"] - last_t + t["commission"] + t["slippage"] - t["rounding"]
        gross_m = m["nav"] - last_m + m["commission"] + m["slippage"] - m["rounding"]
        gap = gross_t - gross_m
        fees += dc
        slip += ds
        rounding += dr
        plus += max(0, gap)
        minus += max(0, -gap)
        missed += max(0, -gap) if gross_m > 0 else 0
        last_t, last_m = t["nav"], m["nav"]
        peak = max(peak, last_t - last_m)
        giveback = max(giveback, peak - (last_t - last_m))
        rows.append(
            {
                "start": str(days[0]),
                "day": str(day),
                "opening": opening,
                "T": last_t,
                "parallel_M": last_m,
                "T_gross": gross_t,
                "parallel_gross": gross_m,
                "gross_delta": gap,
                "fee_delta": dc,
                "slip_delta": ds,
                "rounding_delta": dr,
                "parallel_cash": m["cash"],
                "parallel_receivable": m["receivable"],
                "parallel_positions": m["positions"],
                "parallel_orders": m["orders"],
            }
        )
    net = last_t - last_m
    if abs(plus - minus - fees - slip + rounding - net) > 0.0001:
        raise ValueError("counterfactual does not add up")
    observations = tape.observations
    where = {str(s.day): i for i, s in enumerate(observations)}
    confirm = daily[0]["decision"]
    n = where[confirm]
    weak = observations[max(0, n - 1)].day
    j = next((i for i in range(start, stop + 1) if a.daily[i]["level"] == 1 and a.daily[i]["decision"]), None)
    end_idx = where[a.daily[j]["decision"]] if j is not None else where[str(days[-1])]
    repair = next(
        (
            s.day
            for i, s in enumerate(observations[n + 1 : end_idx + 1], n + 1)
            if s.raw is not None
            and s.confirmed is not None
            and (prior := observations[i - 1].confirmed) is not None
            and s.raw > prior
        ),
        None,
    )
    sold = next((i for i in range(start, stop + 1) if a.daily[i]["level"] < 1 and a.daily[i]["sells"]), None)
    bought = next((i for i in range(start, stop + 1) if a.daily[i]["level"] == 1 and a.daily[i]["buys"]), None)
    return {
        "start": str(days[0]),
        "through": str(days[-1]),
        "initial": start == int(a.late),
        "closed": closed,
        "days": len(days),
        "opening": opening,
        "weak": str(weak),
        "confirm": confirm,
        "sold": str(dates[sold]) if sold is not None else None,
        "exit_lag": where[str(dates[sold])] - where[str(weak)] if sold is not None else None,
        "repair": str(repair) if repair else None,
        "full_confirm": a.daily[j]["decision"] if j is not None else None,
        "restore_open": str(dates[j]) if j is not None else None,
        "bought": str(dates[bought]) if bought is not None else None,
        "entry_lag": where[str(dates[bought])] - where[str(repair)] if repair and bought is not None else None,
        "flat": sum(r["invested"] == 0 for r in daily),
        "reduced": sum(r["level"] < 1 for r in daily),
        "unfilled_value": math.fsum(r["unfilled_value"] for r in daily),
        "unpriced": sum(r["unpriced"] for r in daily),
        "partial_restore": closed and daily[-1]["unfilled_value"] > 0,
        "positive": plus,
        "negative": minus,
        "missed_up": missed,
        "commission_delta": fees,
        "slippage_delta": slip,
        "rounding_delta": rounding,
        "T": last_t,
        "parallel_M": last_m,
        "net": net,
        "giveback": giveback,
    }


def episodes(a: Ledger, tape: Tape) -> tuple[list[Row], list[Row]]:
    """Nested reductions stay in one span. An unfilled recovery cannot close it."""
    spans = []
    rows: list[Row] = []
    start = None
    for i, r in enumerate(a.daily):
        if start is None and r["level"] < 1 and r["decision"]:
            start = i
        if (
            start is not None
            and r["level"] == 1
            and r["decision"]
            and (r["buys"] or (r["invested"] > 0 and not r["unfilled_value"] and not r["unpriced"]))
        ):
            spans.append(_span(a, tape, start, i, True, rows))
            start = None
    if start is not None:
        spans.append(_span(a, tape, start, len(a.daily) - 1, False, rows))
    return spans, rows


def timing(tape: Tape, plans: dict[Date, Plan], t: Ledger, m: Ledger) -> tuple[Row, list[Row]]:
    """Arithmetic decomposition of ideal day-ahead targets, then a bridge to the two real ledgers."""
    rows: list[Row] = []
    market = tape.market
    for i, d in enumerate(market.sessions):
        plan = plans[d]
        nxt = market.sessions[i + 1] if i + 1 < len(market.sessions) else None
        values = []
        for c in plan.basket:
            if c not in market.bars[d] or (nxt and c not in market.bars[nxt]):
                break
            start = market.bars[d][c].adjusted_open
            end = market.bars[nxt][c].adjusted_open if nxt else market.bars[d][c].adjusted_close
            values.append(end / start - 1)
        valid = len(values) == len(plan.basket) and plan.signal.valid and bool(plan.basket)
        rows.append(
            {
                "day": str(d),
                "through": str(nxt or d),
                "exposure_gap": plan.base * (plan.level - 1),
                "basket_return": math.fsum(values) / 8 if valid else None,
            }
        )
    known = [r for r in rows if r["basket_return"] is not None]
    avg = fmean(r["exposure_gap"] for r in known) if known else None
    for r in known:
        assert avg is not None
        r["less_risk"] = INITIAL * avg * r["basket_return"]
        r["timing"] = INITIAL * (r["exposure_gap"] - avg) * r["basket_return"]
    less = math.fsum(r["less_risk"] for r in known)
    timed = math.fsum(r["timing"] for r in known)
    friction = {
        k: math.fsum(a[k] - b[k] for a, b in zip(t.daily, m.daily, strict=True))
        for k in ("commission", "slippage", "rounding")
    }
    net = t.balance - m.balance
    residual = net - less - timed + friction["commission"] + friction["slippage"] - friction["rounding"]
    return {
        "average_gap": avg,
        "missing": len(rows) - len(known),
        "less_risk": less,
        "timing": timed,
        "residual": residual,
        **friction,
        "net": net,
        "rebounds": sorted(
            (r for r in known if r["exposure_gap"] < 0 and r["basket_return"] > 0), key=lambda x: -x["basket_return"]
        )[:5],
    }, rows


def concentration(tape: Tape, b: Ledger) -> Row:
    top = group = 0.0
    for weights in b.weights:
        top = max([top, *weights.values()])
        classes: dict[str, float] = {}
        for c, w in weights.items():
            key = tape.classes[c]
            classes[key] = classes.get(key, 0) + w
        group = max([group, *classes.values()])
    return {
        "max_single": top,
        "max_class": group,
        "industry_exposure": None,
        "flat": sum(not w for w in b.weights),
        "shortfalls": b.shortfalls,
        "pending_days": sum(bool(r["ceilings"]) for r in b.daily),
    }
