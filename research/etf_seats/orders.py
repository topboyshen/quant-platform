"""The router receives prior-close scores and existing positions, never an opening quote."""

from dataclasses import dataclass, field
from decimal import Decimal as D

from research.etf_capture.engine import Candidate, Trade, check

RULES = ("fixed", "rank", "wait", "direct", "switch", "active", "combined")
STRESSES = ("standard", "slip", "lag", "both")
SWAPS = ("direct", "switch", "active", "combined")


def strength(rows, first):
    scores = [{} for _ in rows]
    codes = set(rows[first - 1]["etfs"])
    check(first >= 21, "not enough warm-up")
    for t in range(first - 21, len(rows)):
        check(set(rows[t]["etfs"]) == codes, "incomplete score history")
        for code, b in rows[t]["etfs"].items():
            check(b[5] > 0, "unpriced lookback")
            if first - 21 < t < first - 1:
                previous = rows[t - 1]["etfs"][code]
                cash, bonus, units = map(D, rows[t]["actions"].get(code, [0, 0, 0])[:3])
                growth = (b[3] * (1 + bonus + units) + cash) / previous[3]
                check(
                    b[4] == previous[3]
                    and abs(b[5] / previous[5] - growth) < D("1e-7"),
                    "warm-up adjustment",
                )
            if t >= first - 1:
                scores[t][code] = b[5] / rows[t - 20]["etfs"][code][5] - 1
    return scores


@dataclass(frozen=True)
class Proposal:
    old: Trade
    new: Candidate
    wait: bool
    remaining: int


def proposal(t, funds, fresh, score, above, rule):
    """t is the first attempt. The last completed close is t-1."""
    if rule in ("fixed", "rank") or len(funds) != 3:
        return None
    held = {p.item.code for p in funds}
    challengers = [
        x for x in fresh if x.code not in held and score[x.code] > 0 and above[x.code]
    ]
    if not challengers:
        return None
    new = min(challengers, key=lambda x: (-score[x.code], x.code))
    earliest = min(funds, key=lambda p: (p.start, p.item.key))
    remaining = 20 - (t - earliest.start)
    check(remaining > 0, "expired seat")
    if remaining <= 3:
        return (
            Proposal(earliest, new, True, remaining)
            if rule in ("wait", "combined")
            else None
        )
    if rule not in SWAPS:
        return None
    eligible = [
        p
        for p in funds
        if t - p.start >= 5 and (rule == "active" or not above[p.item.code])
    ]
    if not eligible:
        return None
    old = min(eligible, key=lambda p: (score[p.item.code], p.start, p.item.key))
    lead = score[new.code] - score[old.item.code]
    qualify = lead > 0 if rule == "active" else lead >= D(".05")
    return Proposal(old, new, False, 20 - (t - old.start)) if qualify else None


@dataclass
class Router:
    rule: str
    scores: list
    above: list
    delayed: bool = False
    # The one-change attribution replays the rank path while permitting just one selected switch.
    only: int | None = None
    pending: tuple[int, Candidate] | None = None
    tickets: list[dict] = field(default_factory=list)
    chances: list[int] = field(default_factory=list)
    full: set = field(default_factory=set)

    def __post_init__(self):
        check(self.rule in RULES, "unknown seat policy")
        check(
            self.only is None or self.rule == "switch", "single change requires switch"
        )

    def __call__(self, t, requests, live):
        funds = [p for p in live if not p.item.stock]
        if len(funds) == 3:
            self.full.add(t)
        fresh = [x for x in requests if not x.stock]
        stocks = [x for x in requests if x.stock]
        score = self.scores[t - 1]
        above = self.above[t - 1]
        if self.rule not in ("fixed", "direct"):
            fresh.sort(key=lambda x: (-score[x.code], x.code))
        out = fresh + stocks
        if self.pending:
            due, item = self.pending
            check(t <= due, "skipped queued signal")
            if t == due:
                self.pending = None
                return [item, *out]
            return out
        if not fresh:
            return out
        if self.rule == "rank" and proposal(t, funds, fresh, score, above, "switch"):
            self.chances.append(t)
        if self.only is not None and self.only != t:
            return out
        change = proposal(t, funds, fresh, score, above, self.rule)
        if change:
            old, new = change.old, change.new
            check(old.pending is None and old.start < t, "pending seat collision")
            # A decision made before t's open can change t's sales, never fund t's buys.
            if not change.wait:
                old.trigger = t - 1
                old.cue = "swap"
                old.pending = t
            due = t + (change.remaining if change.wait else 1) + int(self.delayed)
            self.pending = (due, new)
            self.tickets.append(
                {
                    "decision": t - 1,
                    "attempt": t,
                    "kind": "wait" if change.wait else "swap",
                    "old": old.item.key,
                    "new": new.key,
                    "old_score": score[old.item.code],
                    "new_score": score[new.code],
                    "age": t - old.start,
                    "remaining": change.remaining,
                    "due": due,
                }
            )
        return out
