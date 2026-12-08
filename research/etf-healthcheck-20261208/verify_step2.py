#!/usr/bin/env python3
"""Independent recomputation of the 5d Step 2 numbers."""

from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path("/home/quant/quant-runs/etf-healthcheck-20261208")
ARCHIVE = ROOT / "inputs" / "etf-score"
MASTER = ROOT / "inputs" / "etf_master.sqlite"
CALENDAR = ROOT / "inputs" / "qp-score" / "trading-calendar.tsv"
SUMMARY = json.loads((ROOT / "results" / "step2_summary.json").read_text())

NOTIONAL = 1_000_000.0
COMMISSION = 0.0003
MIN_COMMISSION = 5.0
SLIPPAGE = 0.0005
LOT = 100


def sessions() -> list[str]:
    frame = pd.read_csv(CALENDAR, sep="\t", header=None, names=["date", "is_open"])
    return sorted(frame[frame["is_open"].str.lower() == "t"]["date"].astype(str))


ALL = sessions()
INDEX = {date: index for index, date in enumerate(ALL)}


def nth_later(date: str, n: int) -> str:
    return ALL[INDEX[date] + n]


def load_scores(date: str) -> pd.DataFrame:
    payload = json.loads((ARCHIVE / f"etf-score-5d-{date}.json").read_text())
    return pd.DataFrame(
        [
            {"code": str(row["code"]), "score": float(row["score"]), "rank": int(row["rank"])}
            for row in payload["scores"]
            if row["eligible"]
        ]
    ).sort_values("rank")


def main() -> None:
    con = sqlite3.connect(MASTER)
    adj = pd.read_sql_query("select code,date,adj_open,adj_close from adjust_factor", con)
    con.close()
    adj["date"] = adj["date"].astype(str)
    open_map = adj.set_index(["date", "code"])["adj_open"].to_dict()
    close_map = adj.set_index(["date", "code"])["adj_close"].to_dict()

    for date in ("2026-11-16", "2026-11-23", "2026-11-30"):
        entry = nth_later(date, 1)
        exit_date = nth_later(date, 5)
        scores = load_scores(date)
        codes = scores["code"].tolist()
        gross = np.array([close_map[(exit_date, code)] / open_map[(entry, code)] - 1 for code in codes])
        ic = pd.Series(scores["score"].to_numpy()).corr(pd.Series(gross), method="spearman")
        top = codes[:8]

        def portfolio(selected: list[str]) -> float:
            budget = NOTIONAL / len(selected)
            cash = NOTIONAL
            for code in selected:
                fill = open_map[(entry, code)] * (1 + SLIPPAGE)
                shares = math.floor(budget / fill / LOT) * LOT
                while shares > 0:
                    amount = shares * fill
                    fee = max(amount * COMMISSION, MIN_COMMISSION)
                    if amount + fee <= budget + 1e-9:
                        break
                    shares -= LOT
                amount = shares * fill
                fee = max(amount * COMMISSION, MIN_COMMISSION)
                cash -= amount + fee
                sell = shares * close_map[(exit_date, code)] * (1 - SLIPPAGE)
                cash += sell - max(sell * COMMISSION, MIN_COMMISSION)
            return cash / NOTIONAL - 1

        high = portfolio(top)
        base = portfolio(codes)
        expected = next(
            block
            for block in SUMMARY["horizons"]["5d"]["periods"]
            if block["score_date"] == date
        )
        print(
            date,
            "ic", round(ic, 12), "expected", round(expected["ic"], 12),
            "high", round(high, 12), "expected", round(expected["high_net"], 12),
            "base", round(base, 12), "expected", round(expected["base_net"], 12),
            "excess", round(high - base, 12), "expected", round(expected["net_excess"], 12),
            "top", top,
        )
        assert abs(ic - expected["ic"]) < 1e-12
        assert abs(high - expected["high_net"]) < 1e-12
        assert abs(base - expected["base_net"]) < 1e-12
        assert top == expected["top_codes"]

    # Pending 20d progress.
    pending = SUMMARY["horizons"]["20d"]["periods"][0]
    last_bar = "2026-12-08"
    elapsed = INDEX[last_bar] - INDEX[pending["entry_date"]]
    inclusive = elapsed + 1
    print(
        "20d pending",
        pending["score_date"],
        pending["entry_date"],
        pending["exit_date"],
        "inclusive_sessions_observed", inclusive,
        "of", 20,
        "remaining", 20 - inclusive,
    )
    assert pending["status"] == "pending"
    assert inclusive == 16 and 20 - inclusive == 4

    print("OK")


if __name__ == "__main__":
    main()
