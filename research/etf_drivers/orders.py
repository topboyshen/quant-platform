"""Build first attempts one close at a time, then allocate the available seats."""

from dataclasses import dataclass, field

from research.etf_capture.engine import Candidate, check

BREAKOUT, RANK, TRAIL, WAIT = 1, 2, 4, 8
SCENARIOS = ("standard", "slip", "late", "both")


def breakout(rows, t, code):
    check(t >= 20, "missing breakout history")
    return rows[t]["etfs"][code][5] > max(r["etfs"][code][5] for r in rows[t - 20 : t])


def first_attempts(rows, original, confirm, lag):
    """A signal seen at close t has original[t + 1] as its earliest order."""
    check(len(rows) == len(original) and lag in (0, 1), "bad order window")
    queue = [[] for _ in rows]
    waiting = []
    records = []
    # A final close can settle a five-close window even when the next
    # opening is outside the tape. Never fabricate the missing fill.
    for day in range(len(rows)):
        orders = original[day + 1] if day + 1 < len(rows) else ()
        for item in orders:
            if item.stock:
                queue[day + 1].append(item)
                continue
            entry = {
                "id": item.key,
                "signal": day,
                "decision": None,
                "attempt": None,
                "state": "pending",
            }
            records.append(entry)
            waiting.append((item, entry))
        remaining = []
        for item, entry in waiting:
            if not confirm or breakout(rows, day, item.code):
                due = day + 1 + lag
                entry["decision"] = day
                if due < len(rows):
                    queue[due].append(item)
                    entry.update(attempt=due, state="attempt")
            elif day == entry["signal"] + 4:
                entry["state"] = "expired"
            else:
                remaining.append((item, entry))
        waiting = remaining
    return queue, records


@dataclass
class Priority:
    """Only one second chance, and no advance sale of an incumbent."""

    mask: int
    scores: list
    above: list
    pending: tuple[int, Candidate] | None = None
    tickets: list[dict] = field(default_factory=list)

    def __call__(self, t, orders, seats):
        score = self.scores[t - 1]
        funds = [i for i in orders if not i.stock]
        stocks = [i for i in orders if i.stock]

        def strongest(i):
            return -score[i.code], i.code, i.source

        funds.sort(key=strongest if self.mask & RANK else lambda i: (i.code, i.source))
        out = funds + stocks
        if self.pending:
            due, queued = self.pending
            check(due >= t, "missed retry")
            if t == due:
                self.pending = None
                return [queued, *out]
            return out
        if not self.mask & WAIT or not funds or len(seats) != 3:
            return out
        due = min(start for _, start in seats) + 20
        if not 1 <= due - t <= 3:
            return out
        held = {code for code, _ in seats}
        eligible = [
            i
            for i in funds
            if i.code not in held and score[i.code] > 0 and self.above[t - 1][i.code]
        ]
        if eligible:
            queued = min(eligible, key=strongest)
            self.pending = (due, queued)
            self.tickets.append({"id": queued.key, "first": t, "due": due})
        return out
