"""Offline E/M/G/A attribution from frozen read-only C13 snapshots."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import random
from pathlib import Path
from statistics import quantiles
from typing import Any

from qp.market.kline import DailyBar
from qp.research.etf_score import _scores_sha256, validate_scores
from qp.research.rotation_snapshot import MODEL, MODEL_HASH, PROTOCOL, require, score_order, unpack
from qp.research.statistics.common import BLOCK_LENGTH, BOOTSTRAP_N, BOOTSTRAP_SEED
from qp.signals.eod import CST
from qp.signals.rotation_shadow_data import CODES, REBALANCE, TOP_K, _digest, parameters
from qp.signals.rotation_shadow_replay import _mark, _trade

FIRST_REVIEW = 12


def _blend(plan: dict, sealed: dict | None) -> tuple[list[str], str]:
    """Rank on the same membership. A missing binding must never import a later prediction."""
    momentum = plan["ranked"]
    if sealed is None:
        return momentum[:TOP_K], "historical_unbound"
    frozen = unpack(sealed)
    require(frozen["plan"] == plan, "research decision has a different source plan")
    when = dt.datetime.fromisoformat(frozen["sealed_at"])
    decided = dt.datetime.fromisoformat(plan["risk"]["decided_at"])
    require(when.tzinfo and decided <= when and str(when.astimezone(CST).date()) == plan["signal"], "invalid seal time")
    score = frozen["score"]
    if score["reason"] != "available":
        require(
            score["reason"]
            in {
                "missing_previous_session",
                "wrong_model",
                "invalid_score_clock",
                "invalid_scores",
                "missing_import_receipt",
                "unverified_archive",
            },
            "unknown fallback",
        )
        return momentum[:TOP_K], score["reason"]
    require(score["cutoff"] == plan["previous"] < plan["signal"], "not D-1 scores")
    require(score["version"] == MODEL and score["model_sha256"] == MODEL_HASH, "wrong score model")
    created = dt.datetime.fromisoformat(score["created_at"])
    generated = dt.datetime.fromisoformat(score["generated_at"])
    receipt = score.get("receipt") or {}
    require(
        type(score.get("id")) is int
        and score["id"] > 0
        and type(receipt.get("job_id")) is int
        and receipt["job_id"] > 0,
        "missing score identity",
    )
    published = dt.datetime.fromisoformat(receipt["finished_at"])
    require(
        generated.tzinfo
        and created.tzinfo
        and published.tzinfo
        and generated <= created <= published <= decided
        and str(generated.astimezone(CST).date()) >= score["cutoff"],
        "invalid score time",
    )
    clean = validate_scores(score["rows"])
    require(score.get("scores_sha256") == _scores_sha256(clean) == receipt["content_sha256"], "score receipt mismatch")
    ai = score_order(clean, momentum)
    require(score["order"] == ai, "incomplete AI order")
    # The sum of ranks is order-equivalent to the 50/50 mean. Break ties by momentum, then code.
    ranked = sorted((m + ai.index(c), m, c) for m, c in enumerate(momentum))
    return [c for _, _, c in ranked[:TOP_K]], "available"


def _bars(row: dict, last: dict[str, DailyBar], execution: bool) -> dict[str, DailyBar]:
    day = dt.date.fromisoformat(row["day"])
    require(set(row["prices"]) == set(CODES), "missing bar")
    require(
        row["input_sha256"] == _digest([[c, str(day), *row["prices"][c]] for c in sorted(CODES)]), "day digest mismatch"
    )
    bars = {c: DailyBar(day, *v) for c, v in row["prices"].items()}
    for code, b in bars.items():
        require(
            all(math.isfinite(v) for v in row["prices"][code])
            and min(b.open, b.low, b.high, b.close) > 0
            and b.volume >= 0
            and b.low <= min(b.open, b.close) <= max(b.open, b.close) <= b.high,
            "invalid price or volume",
        )
        if last:
            close = last[code].close
            require(-0.25 <= b.close / close - 1 <= 0.4, "unresolved price discontinuity")
            if execution:
                require(
                    b.volume > 0 and not (b.high - b.low <= 0.0001 and abs(b.open / close - 1) >= 0.095),
                    "unverifiable execution",
                )
    return bars


def _trade_accounts(accounts: dict, bars: dict, row: dict, previous: str, cost: int) -> dict[str, Any]:
    execution = row["execution"]
    plan = execution["plan"]
    require(plan["signal"] == previous, "off-clock signal")
    ranked = plan["ranked"]
    require(plan["universe"] == len(ranked) and plan["ranking_sha256"] == _digest(ranked), "ranking changed")
    require(len(ranked) >= TOP_K and len(ranked) == len(set(ranked)) and set(ranked) <= set(CODES), "invalid ranking")
    ai, reason = _blend(plan, execution.get("seal"))
    trades = {}
    for key, order in (("E", ranked), ("M", ranked[:TOP_K]), ("G", ranked[:TOP_K]), ("A", ai)):
        book = accounts[key]
        targets = dict.fromkeys(order, 1 / len(order))
        blocked = set(plan["blocked"]) if key in ("G", "A") else set()
        cash, fills, traded, before = _trade(
            book["cash"], book["shares"], targets, bars, increase_blocked=blocked, cost_multiple=cost
        )
        book["cash"] = cash
        turnover = round(traded / before, 4)
        if cost == 1 and key == "G":
            require(fills == execution["fills"], "fill mismatch")
            require(
                round(before, 4) == execution["before"] and turnover == execution["turnover"],
                "execution value mismatch",
            )
            require(execution["after"] == row["nav"], "execution closing value mismatch")
        trades[key] = {
            "fills": fills,
            "turnover": turnover,
            "commission": round(sum(f["fee"] for f in fills), 4),
            "slippage": round(sum(f["qty"] * abs(bars[f["code"]].open - f["price"]) for f in fills), 4),
            "targets": order,
        }
    return {"signal": previous, "execution": row["day"], "score_status": reason, "trades": trades}


def _spreads(returns: dict[str, float]) -> dict[str, float]:
    gaps = {
        f"{left}-{right}": returns[left] - returns[right]
        for left, right in (("M", "E"), ("G", "M"), ("G", "E"), ("A", "G"))
    }
    require(abs(gaps["G-E"] - gaps["M-E"] - gaps["G-M"]) < 1e-12, "return bridge failed")
    return gaps


def _replay(rows: list[dict], cost: int) -> dict:
    first = rows[0]
    accounts = {c: {"cash": first["cash"], "shares": first["shares"].copy()} for c in "EMGA"}
    start = first["nav"]
    require(start > 0 and first["cash"] >= 0, "invalid baseline")
    high = dict.fromkeys(accounts, start)
    drawdown = dict.fromkeys(accounts, 0.0)
    previous: dict[str, DailyBar] = {}
    days: list[dict] = []
    periods: list[dict] = []
    for i, row in enumerate(rows):
        due = i > 0 and (i - 1) % REBALANCE == 0
        require(due == ("execution" in row), "missing or extra execution")
        require(not i or rows[i - 1]["day"] < row["day"], "invalid clock")
        bars = _bars(row, previous, due)
        if due:
            periods.append(_trade_accounts(accounts, bars, row, rows[i - 1]["day"], cost))
        marks = {}
        for key, book in accounts.items():
            cash = book["cash"]
            nav = _mark(cash, book["shares"], bars)
            require(nav > 0 and (i > 0 or nav == start), "baseline mismatch")
            if key == "G" and cost == 1:
                require(
                    (nav, cash, book["shares"]) == (row["nav"], row["cash"], row["shares"]),
                    f"source ledger mismatch {row['day']}",
                )
            high[key] = max(nav, high[key])
            drawdown[key] = min(drawdown[key], nav / high[key] - 1)
            marks[key] = {"nav": nav, "cash": cash, "exposure": 1 - cash / nav}
        days.append({"day": row["day"], "accounts": marks})
        if i:
            n = (i - 1) % REBALANCE + 1
            initial = days[i - n]["accounts"]
            change = {k: marks[k]["nav"] / initial[k]["nav"] - 1 for k in accounts}
            periods[-1].update(
                through=row["day"], sessions=n, complete=n == REBALANCE, returns=change, spreads=_spreads(change)
            )
        previous = bars
    net = {k: days[-1]["accounts"][k]["nav"] / start - 1 for k in accounts}
    return {
        "cost_multiple": cost,
        "returns": net,
        "spreads": _spreads(net),
        "max_drawdown": drawdown,
        "periods": periods,
        "days": days,
        "ending_accounts": accounts,
    }


def _first_review(standard: dict, stress: dict) -> dict:
    """Lock the first evaluation at the end of the twelfth scored period, including fallback returns."""
    periods = standard["periods"]
    eligible = [i for i, p in enumerate(periods, 1) if p["complete"] and p["score_status"] == "available"]
    if len(eligible) < FIRST_REVIEW:
        return {"disposition": "insufficient"}
    n = eligible[FIRST_REVIEW - 1]
    through = periods[n - 1]["through"]
    paired = [(1 + p["returns"]["A"], 1 + p["returns"]["G"]) for p in periods[:n]]
    blocks = [paired[i : i + BLOCK_LENGTH] for i in range(n - BLOCK_LENGTH + 1)]
    rng = random.Random(BOOTSTRAP_SEED)
    draws = []
    for _ in range(BOOTSTRAP_N):
        selected = rng.choices(blocks, k=math.ceil(n / BLOCK_LENGTH))
        sample = [pair for block in selected for pair in block][:n]
        draws.append(math.prod(a for a, _ in sample) - math.prod(g for _, g in sample))
    bounds = quantiles(draws, n=40, method="inclusive")

    def path(book: dict, key: str) -> tuple[float, float]:
        marks = [day["accounts"][key]["nav"] for day in book["days"] if day["day"] <= through]
        peak = marks[0]
        worst = 0.0
        for nav in marks:
            peak = max(peak, nav)
            worst = min(worst, nav / peak - 1)
        return marks[-1] / marks[0] - 1, worst

    a, draw_a = path(standard, "A")
    g, draw_g = path(standard, "G")
    double_gap = path(stress, "A")[0] - path(stress, "G")[0]
    decision = "observe"
    if bounds[-1] < 0:
        decision = "stop_candidate"
    elif bounds[0] > 0 and a > g and double_gap > 0 and draw_a >= draw_g:
        decision = "requires_independent_review"
    return {
        "disposition": decision,
        "first_review": {
            "through": through,
            "all_periods": n,
            "valid_periods": FIRST_REVIEW,
            "fallback_periods": n - FIRST_REVIEW,
            "net_A_minus_G": a - g,
            "ci95": [bounds[0], bounds[-1]],
            "double_cost_A_minus_G": double_gap,
            "max_drawdown": {"A": draw_a, "G": draw_g},
            "block_periods": BLOCK_LENGTH,
            "draws": BOOTSTRAP_N,
            "seed": BOOTSTRAP_SEED,
        },
    }


def analyze(snapshot: dict, expected_digest: str | None = None) -> dict:
    if expected_digest is not None:
        require(snapshot["sha256"] == expected_digest, "wrong registered snapshot")
    data = unpack(snapshot)
    require(data["parameters"] == parameters(), "parameter drift")
    rows = data["days"]
    require(len(rows) >= 2, "no forward sessions")
    require(data["sessions"] == [r["day"] for r in rows], "session list changed")
    start = rows[0]["session"]
    require(
        start >= 0 and (start + 1) % REBALANCE == 0 and all(r["session"] == start + i for i, r in enumerate(rows)),
        "session index mismatch",
    )
    standard, stress = (_replay(rows, c) for c in (1, 2))
    valid = [p for p in standard["periods"] if p["complete"] and p["score_status"] == "available"]
    unbound = sum(p["score_status"] == "historical_unbound" for p in standard["periods"])
    require(unbound == 0 or unbound == len(standard["periods"]), "cannot mix historical and sealed runs")
    if unbound:
        for book in (standard, stress):
            book["spreads"]["A-G"] = None
            for period in book["periods"]:
                period["spreads"]["A-G"] = None
    return {
        "protocol": PROTOCOL,
        "input_sha256": snapshot["sha256"],
        "baseline": rows[0]["day"],
        "through": rows[-1]["day"],
        "sessions": len(rows) - 1,
        "verified_source_marks": len(rows),
        "valid_score_periods": len(valid),
        "historical_unbound_periods": unbound,
        "fallback_periods": sum(p["score_status"] != "available" for p in standard["periods"]) - unbound,
        "valid_paired_spreads": [p["spreads"]["A-G"] for p in valid],
        **_first_review(standard, stress),
        "promotion_allowed": False,
        "standard": standard,
        "stress": stress,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--expected-digest", help="digest pinned when the research input was registered")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = analyze(json.loads(args.snapshot.read_text(encoding="utf-8")), args.expected_digest)
    payload = json.dumps(result, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
    if args.out:
        with args.out.open("x", encoding="utf-8") as handle:
            print(payload, file=handle)
    else:
        print(payload)


if __name__ == "__main__":
    main()
