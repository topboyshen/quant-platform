#!/usr/bin/env python3
"""Holding-period completeness and training/selection boundary inventory."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pandas as pd

ROOT = Path("/home/quant/quant-runs/etf-healthcheck-20261208")
CALENDAR = Path("/home/quant/quant-runs/etf-training-20261124/inputs/trading-calendar.tsv")
MASTER = ROOT / "inputs" / "etf_master.sqlite"
TRAIN_MASTER = Path("/home/quant/quant-runs/etf-training-20261124/inputs/etf_master.sqlite")
OUT = ROOT / "results"

ROWS = json.loads((OUT / "archive_rows.json").read_text())


def sessions() -> list[str]:
    frame = pd.read_csv(CALENDAR, sep="\t", header=None, names=["date", "is_open"])
    frame = frame[frame["is_open"].astype(str).str.strip().str.lower() == "t"]
    return sorted(frame["date"].astype(str))


def next_session(all_sessions: list[str], date: str, offset: int = 0) -> str | None:
    later = [item for item in all_sessions if item > date]
    if offset >= len(later):
        return None
    return later[offset]


def main() -> None:
    all_sessions = sessions()
    con = sqlite3.connect(MASTER)
    adj = pd.read_sql_query(
        "select code,date,adj_open,adj_close from adjust_factor", con
    )
    con.close()
    adj["date"] = adj["date"].astype(str)
    open_by = adj.set_index(["date", "code"])["adj_open"]
    close_by = adj.set_index(["date", "code"])["adj_close"]
    bar_dates = set(adj["date"])

    last_bar = max(bar_dates)
    output = {
        "last_bar_date": last_bar,
        "calendar_last_session": all_sessions[-1],
        "horizons": {},
    }

    for horizon_name, horizon in (("5d", 5), ("20d", 20)):
        part = [row for row in ROWS if row["horizon"] == horizon_name]
        score_dates = [row["score_date"] for row in part]
        by_date = {row["score_date"]: row for row in part}
        daily = []
        for score_date in score_dates:
            entry = next_session(all_sessions, score_date)
            exit_date = (
                next_session(all_sessions, score_date, offset=horizon - 1)
                if entry
                else None
            )
            eligible = by_date[score_date]["eligible_codes"]
            missing_entry = [code for code in eligible if (entry, code) not in open_by.index or pd.isna(open_by.get((entry, code)))]
            missing_exit = [code for code in eligible if (exit_date, code) not in close_by.index or pd.isna(close_by.get((exit_date, code)))]
            complete = (
                entry is not None
                and exit_date is not None
                and exit_date <= last_bar
                and not missing_entry
                and not missing_exit
            )
            daily.append(
                {
                    "score_date": score_date,
                    "entry_date": entry,
                    "exit_date": exit_date,
                    "exit_observable": bool(exit_date and exit_date <= last_bar),
                    "eligible": len(eligible),
                    "complete": bool(complete),
                    "missing_entry": missing_entry,
                    "missing_exit": missing_exit,
                }
            )

        # Fixed-start, every-H-session schedule on trading sessions.
        schedule = []
        cursor = score_dates[0]
        while cursor <= score_dates[-1]:
            schedule.append(cursor)
            cursor = next_session(all_sessions, cursor, offset=horizon - 1)
            if cursor is None:
                break
        schedule_rows = []
        for score_date in schedule:
            row = next(item for item in daily if item["score_date"] == score_date)
            schedule_rows.append(row)

        output["horizons"][horizon_name] = {
            "horizon_sessions": horizon,
            "score_dates": score_dates,
            "n_score_dates": len(score_dates),
            "daily_complete": sum(1 for row in daily if row["complete"]),
            "daily_incomplete": [row for row in daily if not row["complete"]],
            "fixed_schedule": schedule,
            "fixed_complete": sum(1 for row in schedule_rows if row["complete"]),
            "fixed_rows": schedule_rows,
            "daily_rows": daily,
        }

    # Training / selection boundaries from the artifact evidence.
    train_end = {"5d": "2025-12-23", "20d": "2025-12-24"}
    boundaries = {}
    for name, end in train_end.items():
        horizon = 5 if name == "5d" else 20
        boundaries[name] = {
            "train_end_feature_date": end,
            # fwdH uses the H-th later session's close: offset H-1.
            "calendar_label_end": next_session(all_sessions, end, offset=horizon - 1),
        }

    # 20d legacy label basis: 20 subsequent observations per instrument.
    con = sqlite3.connect(TRAIN_MASTER)
    bars = pd.read_sql_query("select code,date from bar order by code,date", con)
    con.close()
    bars["date"] = bars["date"].astype(str)
    ends = {}
    for code, group in bars.groupby("code"):
        dates = group["date"].tolist()
        if "2025-12-24" not in dates:
            continue
        index = dates.index("2025-12-24")
        target = index + 20
        if target < len(dates):
            ends[code] = dates[target]
    boundaries["20d"]["legacy_observation_label_end_by_code"] = ends
    boundaries["20d"]["legacy_observation_label_end_max"] = max(ends.values()) if ends else None
    boundaries["20d"]["legacy_observation_label_end_min"] = min(ends.values()) if ends else None
    boundaries["20d"]["legacy_observation_codes"] = len(ends)

    output["boundaries"] = boundaries
    output["selection"] = {
        "5d": {
            "documented_holdout_period": "2026-01-02..2026-11-13",
            "last_matured_label_in_holdout": "2026-11-06",
            "conservative_selection_cutoff": "2026-11-13",
        },
        "20d": {
            "documented_metrics_period": "2023-01-04..2026-11-13",
            "annual_walk_forward_2026_test_end": "2026-11-13",
            "last_matured_label_in_2026_test": "2026-10-16",
            "conservative_selection_cutoff": "2026-11-13",
        },
        "oos_start_after_cutoff": next_session(all_sessions, "2026-11-13"),
    }

    (OUT / "holding_inventory.json").write_text(
        json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({k: output[k] for k in ("last_bar_date", "boundaries", "selection")}, ensure_ascii=False, indent=2))
    for name in ("5d", "20d"):
        block = output["horizons"][name]
        print(
            name,
            "score_dates", block["n_score_dates"],
            "daily_complete", block["daily_complete"],
            "fixed_schedule", block["fixed_schedule"],
            "fixed_complete", block["fixed_complete"],
        )
        for row in block["fixed_rows"]:
            print("  fixed", row["score_date"], row["entry_date"], row["exit_date"], row["complete"])


if __name__ == "__main__":
    main()
