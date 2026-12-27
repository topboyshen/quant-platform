"""Study same-open selections and realizable, self-financed handoffs independently."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from qp.research import precursor
from qp.research.industry import BANDS, GROUPS
from qp.research.industry.panel import build_panel
from qp.research.industry.signals import observe
from qp.research.leaders.__main__ import cell
from qp.research.leaders.signals import Event, Sample, sample
from qp.research.leaders.tape import Tape
from qp.research.persistence.signals import form as parent_form
from qp.research.personal.ledger import INITIAL, MONTHLY
from qp.research.personal.report import Row
from qp.research.precursor.signals import freeze as early
from qp.research.precursor.study import Replay as BaseReplay
from qp.research.precursor.study import Study, identities
from qp.research.return_sources.diagnostics import BLOCK, DRAWS, SEED
from qp.research.rotation import signals as previous
from qp.research.rotation.exposure import explain, match
from qp.research.rotation.portfolio import Ledger
from qp.research.trend.signals import digest

from . import BOOKS, CASES, FORMAT, PROTOCOL
from .outcomes import describe, score
from .portfolio import random_control, run
from .signals import freeze

TABLES = (
    "signals",
    "events",
    "forecasts",
    "comparisons",
    "switches",
    "breadth",
    "roles",
    "diagnostics",
    "robustness",
    "legs",
    "matched",
    "accounts",
    "monthly",
    "daily",
    "trades",
    "issues",
    "holdings",
    "windows",
    "costs",
    "seats",
    "attribution",
    "random",
)
LINKED = ("I",)


class Replay(BaseReplay):
    books: ClassVar[tuple[str, ...]] = BOOKS
    primary = "H"
    control = "O"

    def execute(
        self, lo: int, hi: int, events: list[Event], book: str, case: str, draw: bool, trace: bool
    ) -> tuple[Row, Ledger]:
        return run(self.tape, lo, hi, events, self.ends, self.tickets, book, case, draw=draw, trace=trace)

    def contributions(self, events: list[Event], logs: dict[str, Ledger], stats: dict[str, Row]) -> list[Row]:
        return attribute(events, logs, stats)

    def supplement(self, values: dict[str, list[Row]], case: str) -> Row:
        paired = [match(x, y) for x, y in zip(values["D"], values["K"], strict=True)]
        self.study.add("matched", paired, band=self.name, case=case, book="DK")
        return dict(switch_equal=explain(paired, list(self.band.complete), intervals=True))


def switches(
    rows: list[Row], holdings: list[Row], trades: list[Row], issues: list[Row], calendar: list[str], delay: int
) -> list[Row]:
    """Distinguish late or unavailable funding, negative fills, and successful replacement bids."""
    held = {(x["event"], x["code"]) for x in holdings}
    sold = {(x["event"], x["code"], x["day"]): x for x in trades if x["side"] == "sell"}
    bought = {(x["event"], x["code"], x["day"]): x for x in trades if x["side"] == "buy"}
    failed = {(x["event"], x["code"], x["day"]): x["reason"] for x in issues if x["kind"] in ("buy", "sell")}
    indices = {v: i for i, v in enumerate(calendar)}
    result = []
    for r in rows:
        if r["admission"] != "admitted" or not r["pairs"]:
            continue
        i = indices[r["entry"]] + 5 + delay
        sale = calendar[i] if i < len(calendar) else None
        bid = calendar[i + 1] if i + 1 < len(calendar) else None
        for p in r["pairs"]:
            key = r["event"]
            old, new = p["out"], p["into"]
            exit_order = sold.get((key, old, sale))
            purchase = bought.get((key, new, bid))

            def net(x: Row, sign: int) -> int:
                return round(x["amount"] * 100) + sign * sum(
                    round(x[k] * 100) for k in ("commission", "stamp", "transfer", "slippage")
                )

            funding = net(exit_order, -1) if exit_order else None
            paid = net(purchase, 1) if purchase else None
            if paid is not None and (funding is None or paid > funding):
                raise ValueError("unfunded replacement")
            if not sale:
                state = "censored_exit"
            elif (key, old) not in held:
                state = "no_position"
            elif not exit_order:
                state = "sell_" + failed[key, old, sale]
            elif not bid:
                state = "censored_bid"
            elif not purchase:
                state = "buy_" + failed[key, new, bid]
            else:
                state = "filled"
            result.append(
                dict(
                    event=key,
                    **p,
                    sale=sale,
                    bid=bid,
                    status=state,
                    funding=None if funding is None else funding / 100,
                    paid=None if paid is None else paid / 100,
                )
            )
    return result


def attribute(events: list[Event], logs: dict[str, Ledger], stats: dict[str, Row]) -> list[Row]:
    holdings = {b: {(r["event"], r["code"]): r["net"] for r in j.holdings} for b, j in logs.items()}
    rows = []
    for e in events:
        sums = {b: round(sum(v for (key, _), v in values.items() if key == e.key), 2) for b, values in holdings.items()}
        rows.append(
            dict(
                event=e.key,
                group=e.group,
                **sums,
                selection=round(sums["H"] - sums["O"], 2),
                price=round(sums["M"] - sums["O"], 2),
                share=round(sums["H"] - sums["M"], 2),
                switch=round(sums["D"] - sums["K"], 2),
            )
        )
    if any(round(sum(r[b] for r in rows), 2) != stats[b]["profit"] for b in BOOKS):
        raise ValueError("unexplained event profit")
    return rows


def verdict(z: Row, test: Row, control: Row) -> Row:
    stats = z["stats"]
    spread = z["economics"]["spread"]
    matched = z["equal"]["O"]["matched"]
    profit = stats["H"]["profit"]
    stop = min(profit, spread, matched) <= 0
    return dict(
        status="stop" if stop else "insufficient",
        promotion_allowed=False,
        stop=stop,
        switch=round(stats["D"]["profit"] - stats["K"]["profit"], 2),
        direction=spread,
        matched=matched,
        profit=profit,
        sparse=test["sparse"],
        above_random=profit > control["median"],
        above_simple=all(profit > stats[k]["profit"] for k in ("O", "M")),
        drawdown_flag=stats["H"]["drawdown"] > min(stats["O"]["drawdown"], 0.15),
    )


def analyze(tape: Tape, study: Study, name: str, band: Sample, identity: Row) -> Row:
    if len(band.complete) < 12 or next(iter(band.complete.values()))[0] != band.start:
        raise ValueError("insufficient full months")
    facts, _, prior = parent_form(tape.stocks, band)
    predictions, breadth, old = previous.form(tape, band, prior)
    if (
        band.daily[-1]["seal"] != identity["signal_root"]
        or digest(facts) != identity["events"]
        or digest(predictions) != identity["predictions"]
    ):
        raise ValueError("changed parent events or reviews")
    decisions = {r["event"]: r["admission"] for r in facts}
    chosen = [e for e in band.events if decisions[e.key] == "admitted"]
    study.add("signals", band.daily, band=name)
    study.add("events", facts, band=name)
    opportunities = [e for e in band.events if e.picks]
    windows: dict[str, dict[str, list[float]]] = {}
    for p in breadth:
        windows.setdefault(p["event"], {})[p["code"]] = p["prices"]
    study.add("breadth", breadth, band=name)
    prior_orders = {}
    for e in opportunities:
        peers = windows.get(e.key, {c: [] for c in e.eligible() if c not in e.picks["A"]})
        prior_orders[e.key] = early(tape, e, old[e.key], peers, band.end, decisions[e.key])
    if digest(prior_orders) != identity["confirmation"]:
        raise ValueError("changed fifth-day control")
    tickets = {e.key: freeze(tape, e, prior_orders[e.key], band.end) for e in opportunities}
    study.add("forecasts", list(tickets.values()), band=name)
    root = digest(tickets)
    rows = [score(tape, e, band.end, tickets[e.key]) for e in opportunities]
    tests, checks = describe(rows, list(band.complete))
    for scope, test in tests.items():
        study.add("diagnostics", [dict(scope=scope, **test)], band=name)
        study.add("roles", test["roles"], band=name, scope=scope)
    study.add("robustness", checks, band=name)
    runner = Replay(tape, study, name, band, tickets, {hi for _, hi in band.complete.values()})
    cases = {case: runner.compare(chosen, case) for case in CASES}
    for case in CASES:

        def collect(table: str, scenario: str = case) -> list[Row]:
            return [x for x in study.tables[table] if x["band"] == name and x["case"] == scenario and x["book"] == "D"]

        items = switches(
            rows,
            collect("holdings"),
            collect("trades"),
            collect("issues"),
            [x["execution"] for x in band.daily],
            int(case == "lag_all"),
        )
        study.add("switches", items, band=name, case=case)
        cases[case]["switches"] = items
        if case == "standard":
            for r in rows:
                r["exits"] = sum(x["event"] == r["event"] and x["funding"] is not None for x in items)
                r["swaps"] = sum(x["event"] == r["event"] and x["paid"] is not None for x in items)
    z = cases["standard"]
    fills = [
        {k: str(cell(v)) for k, v in r.items()}
        for r in study.tables["trades"]
        if r["book"] in LINKED and r["band"] == name and r["case"] == "standard"
    ]
    if (
        digest({k: (z["stats"][k], z["daily"][k]) for k in LINKED}) != identity["accounts"]
        or digest(sorted(fills, key=lambda x: LINKED.index(x["book"]))) != identity["fills"]
    ):
        raise ValueError("parent daily ledger or trades mismatch")
    control, paths = random_control(tape, band.start, band.end, chosen, tickets, z["stats"]["H"]["profit"])
    study.add("random", paths, band=name)
    holdings = {
        (x["event"], x["code"], x["book"]): x["net"]
        for x in study.tables["holdings"]
        if x["band"] == name and x["case"] == "standard"
    }
    for row in rows:
        for seat in row["seats"]:
            seat["by_book"] = {k: holdings.get((row["event"], seat["code"], k)) for k in BOOKS}
        study.add("seats", [dict(event=row["event"], seal=row["seal"], **s) for s in row["seats"]], band=name)
        study.add("comparisons", [{k: v for k, v in row.items() if k not in ("seats", "orders")}], band=name)
    if digest(tickets) != root:
        raise ValueError("decision changed after scoring")
    return {
        "from": tape.stamp(band.start),
        "through": tape.stamp(band.end),
        "parent": identity,
        "sessions": len(band.daily),
        "onsets": len(facts),
        "admitted": len(chosen),
        "forecast_root": root,
        "events": rows,
        "test": tests["admitted"],
        "all_test": tests["all"],
        "robustness": checks,
        "cases": cases,
        "random": control,
        "verdict": verdict(z, tests["admitted"], control),
    }


def build(tape: Tape, source: Row, signal_root: str, parent: Path, parent_pin: str, trades_pin: str) -> Study:
    upstream = {
        **source,
        "execution_digest": tape.pin,
        "industry_root": signal_root,
    }
    anchors = identities(parent, parent_pin, upstream, trades_pin, precursor.FORMAT, precursor.PROTOCOL, LINKED)
    panel = build_panel(tape.stocks)
    observations = observe(tape.market, panel)
    if observations[-1].record["seal"] != signal_root:
        raise ValueError("changed industry signal chain")
    bands = {name: sample(tape, panel, observations, bounds) for name, bounds in BANDS.items()}
    del panel, observations
    study = Study(
        dict(
            format=FORMAT,
            protocol=PROTOCOL,
            source={
                **upstream,
                "precursor_digest": parent_pin,
                "precursor_protocol": precursor.PROTOCOL,
                "trades_digest": trades_pin,
            },
            books=BOOKS,
            groups=GROUPS,
            initial=INITIAL,
            withdrawal=MONTHLY,
            seed=SEED,
            block=BLOCK,
            draws=DRAWS,
            historical=True,
            forward_samples=0,
            actual_expenses=False,
            promotion_allowed=False,
        ),
        tables={k: [] for k in TABLES},
    )
    r = study.report
    r["bands"] = {name: analyze(tape, study, name, band, anchors[name]) for name, band in bands.items()}
    r["table_roots"] = {key: digest(rows) for key, rows in study.tables.items()}
    r["verdict"] = dict(r["bands"]["recent"]["verdict"], early_direction=r["bands"]["early"]["verdict"]["direction"])
    return study
