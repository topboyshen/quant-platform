"""Synthetic frozen datasets for research validation reconciliation tests."""

from __future__ import annotations

import csv
import datetime as dt
import sqlite3
from pathlib import Path

from _research_freeze_support import DAILY_COLUMNS, SCHEMA_SQL, WEEKLY_COLUMNS, write_events_csv  # noqa: F401

from qp.research.freeze import build_frozen_dataset

TARGET_CODES = ("510300", "510500", "159915")
NAMES = {
    "510300": ("沪深300ETF", "宽基"),
    "510500": ("中证500ETF", "宽基"),
    "159915": ("创业板ETF", "成长"),
}


def open_days(start: dt.date, end: dt.date) -> list[dt.date]:
    result = []
    day = start
    while day <= end:
        if day.weekday() < 5:
            result.append(day)
        day += dt.timedelta(days=1)
    return result


def make_weekly_event(
    code: str,
    first_decision_date: dt.date,
    *,
    allowed_first: bool = False,
    allowed_dates: list[dt.date] | None = None,
    allowed_any: bool | None = None,
    data_date: dt.date | None = None,
    first_level: str | None = None,
    last_decision_date: dt.date | None = None,
    days_triggered: int | None = None,
) -> dict[str, str]:
    dates = sorted(allowed_dates or [])
    if allowed_any is None:
        allowed_any = bool(dates) if not allowed_first else True
    if allowed_first and not dates:
        dates = [first_decision_date]
        allowed_any = True
    if first_level is None:
        first_level = "ok" if allowed_first else "critical"
    last = last_decision_date or max([first_decision_date, *dates])
    name, sector = NAMES.get(code, ("测试ETF", "行业"))
    return {
        "code": code,
        "name": name,
        "sector": sector,
        "data_date": (data_date or first_decision_date).isoformat(),
        "first_decision_date": first_decision_date.isoformat(),
        "last_decision_date": last.isoformat(),
        "days_triggered": str(days_triggered if days_triggered is not None else max(1, len(dates))),
        "allowed_any": "True" if allowed_any else "False",
        "allowed_first": "True" if allowed_first else "False",
        "allowed_dates": "|".join(day.isoformat() for day in dates),
        "first_level": first_level,
        "levels": first_level,
        "gates": "allowed" if allowed_first else "blocked",
        "dif": "0.01",
        "dea": "0.005",
        "weekly_close": "1.5",
        "oil_ambiguous": "False",
    }


def write_events(path: Path, rows: list[dict[str, str]]) -> Path:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=WEEKLY_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def default_bars(
    days: list[dt.date],
    codes: tuple[str, ...],
    *,
    bar_overrides: dict[tuple[str, dt.date], dict] | None = None,
    omit_bars: set[tuple[str, dt.date]] | None = None,
) -> dict[tuple[str, dt.date], dict]:
    overrides = bar_overrides or {}
    omitted = omit_bars or set()
    bars: dict[tuple[str, dt.date], dict] = {}
    for _code_index, code in enumerate(codes):
        for index, day in enumerate(days):
            if (code, day) in omitted:
                continue
            base = 1.0 + _code_index * 0.5 + index * 0.01
            row = {
                "code": code,
                "date": day.isoformat(),
                "open": round(base, 4),
                "high": round(base + 0.02, 4),
                "low": round(base - 0.02, 4),
                "close": round(base + 0.005, 4),
                "volume": 100000.0 + index * 500.0,
                "amount": round((100000.0 + index * 500.0) * (base + 0.005), 2),
                "source": "synthetic",
            }
            if (code, day) in overrides:
                row.update(overrides[(code, day)])
            bars[(code, day)] = row
    return bars


def build_validation_dataset(
    tmp_path: Path,
    *,
    subdir: str = "case",
    start: dt.date = dt.date(2020, 1, 2),
    end: dt.date = dt.date(2020, 3, 31),
    codes: tuple[str, ...] = TARGET_CODES,
    events: list[dict[str, str]] | None = None,
    bar_overrides: dict[tuple[str, dt.date], dict] | None = None,
    adjust_overrides: dict[tuple[str, dt.date], dict] | None = None,
    omit_bars: set[tuple[str, dt.date]] | None = None,
    omit_adjust: set[tuple[str, dt.date]] | None = None,
    future_days: list[dt.date] | None = None,
    shuffle_insert: bool = False,
    research_start: dt.date | None = None,
    research_end: dt.date | None = None,
    dataset_name: str = "validation",
) -> dict:
    root = tmp_path / subdir
    root.mkdir(parents=True, exist_ok=True)
    days = open_days(start, end)
    if len(days) < 21:
        raise ValueError("need at least 21 open days for T+20 tests")
    bars_map = default_bars(days, codes, bar_overrides=bar_overrides, omit_bars=omit_bars)
    # Add future rows after the research window end (still present in the raw snapshot).
    future_bar_rows = []
    for code in codes:
        for offset, day in enumerate(future_days or []):
            base = 9.0 + offset * 0.01
            future_bar_rows.append(
                {
                    "code": code,
                    "date": day.isoformat(),
                    "open": round(base, 4),
                    "high": round(base + 0.02, 4),
                    "low": round(base - 0.02, 4),
                    "close": round(base + 0.005, 4),
                    "volume": 200000.0,
                    "amount": round(200000.0 * (base + 0.005), 2),
                    "source": "synthetic_future",
                }
            )
    all_bars = list(bars_map.values()) + future_bar_rows
    if shuffle_insert:
        # Deterministic reordering that still preserves every (code, date) row.
        all_bars = all_bars[::-1]

    adjust_rows = []
    for _code_index, code in enumerate(codes):
        factor = 0.9 if code == "159915" else 1.0
        for day in days:
            if (code, day) in (omit_bars or set()):
                continue
            if (code, day) in (omit_adjust or set()):
                continue
            bar = bars_map[(code, day)]
            row = {
                "code": code,
                "date": day.isoformat(),
                "split_factor": factor,
                "adj_close": bar["close"] * factor,
                "adj_open": bar["open"] * factor,
                "adj_high": bar["high"] * factor,
                "adj_low": bar["low"] * factor,
                "total_return_factor": 1.0,
                "method": "synthetic",
            }
            if adjust_overrides and (code, day) in adjust_overrides:
                row.update(adjust_overrides[(code, day)])
            adjust_rows.append(row)
    # Future adjustments are consistent with the future bars.
    for bar in future_bar_rows:
        factor = 0.9 if bar["code"] == "159915" else 1.0
        adjust_rows.append(
            {
                "code": bar["code"],
                "date": bar["date"],
                "split_factor": factor,
                "adj_close": bar["close"] * factor,
                "adj_open": bar["open"] * factor,
                "adj_high": bar["high"] * factor,
                "adj_low": bar["low"] * factor,
                "total_return_factor": 1.0,
                "method": "synthetic_future",
            }
        )
    if shuffle_insert:
        adjust_rows = adjust_rows[::-1]

    if events is None:
        events = [
            make_weekly_event(codes[1], days[0], allowed_first=False),
            make_weekly_event(codes[2], days[1], allowed_first=False),
            make_weekly_event(codes[0], days[0], allowed_first=True),
        ]

    snapshot = root / "etf_master.sqlite"
    connection = sqlite3.connect(snapshot)
    try:
        connection.executescript(SCHEMA_SQL)
        connection.executemany(
            "INSERT INTO calendar VALUES (?,?,?)",
            [(day.isoformat(), 1, "synthetic") for day in days],
        )
        connection.executemany(
            "INSERT INTO bar VALUES (:code,:date,:open,:high,:low,:close,:volume,:amount,:source)",
            all_bars,
        )
        connection.executemany(
            "INSERT INTO adjust_factor VALUES ("
            ":code,:date,:split_factor,:adj_close,:adj_open,:adj_high,:adj_low,:total_return_factor,:method)",
            adjust_rows,
        )
        in_window = {}
        for code, _day in bars_map:
            in_window[code] = in_window.get(code, 0) + 1
        for code in codes:
            code_days = sorted(day for (c, day) in bars_map if c == code)
            first_date = code_days[0].isoformat() if code_days else None
            last_date = code_days[-1].isoformat() if code_days else None
            connection.execute(
                "INSERT INTO instrument VALUES (?,?,?,?,?,?,?,?)",
                (
                    code,
                    NAMES.get(code, ("测试ETF", "行业"))[0],
                    "SH" if code == "510300" else "SZ",
                    "sector_theme",
                    first_date,
                    last_date,
                    in_window.get(code, 0),
                    "active",
                ),
            )
            connection.execute(
                "INSERT INTO universe VALUES (?,?,?,?,?,?)",
                (end.isoformat(), code, 1, first_date, last_date, first_date),
            )
            connection.execute(
                "INSERT INTO quality VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    code,
                    in_window.get(code, 0),
                    in_window.get(code, 0),
                    0,
                    0.0,
                    0,
                    0,
                    0,
                    0.0,
                    "research_ready",
                    "synthetic_validation_fixture",
                ),
            )
        connection.execute(
            "INSERT INTO corporate_action VALUES (?,?,?,?,?,?,?,?)",
            ("159915", days[2].isoformat(), "dividend", None, 0.01, 0.01, "synthetic", "medium"),
        )
        connection.execute("INSERT INTO meta VALUES ('snapshot_id','synthetic-validation')")
        connection.commit()
    finally:
        connection.close()

    events_path = write_events(root / "events.csv", events)
    calendar_file = root / "calendar_qp.csv"
    calendar_file.write_text(
        "\n".join(["date", *(day.isoformat() for day in days)]) + "\n",
        encoding="utf-8",
    )
    out_dir = root / "frozen"
    dataset = build_frozen_dataset(
        snapshot=snapshot,
        weekly_events=events_path,
        daily_events=None,
        calendar_file=calendar_file,
        out_dir=out_dir,
        research_start=research_start or start,
        research_end=research_end or end,
        dataset_name=dataset_name,
    )
    return {
        "dataset": dataset,
        "days": days,
        "codes": codes,
        "events": events,
        "bars": bars_map,
        "snapshot": snapshot,
        "events_path": events_path,
        "out_dir": out_dir,
    }


C13_CODES = (
    "510300",
    "510500",
    "159915",
    "588000",
    "512480",
    "512890",
    "513180",
    "512000",
    "512170",
)


def build_c13_dataset(
    tmp_path: Path,
    *,
    subdir: str = "c13",
    start: dt.date = dt.date(2020, 1, 2),
    end: dt.date = dt.date(2020, 3, 31),
    prehistory_start: dt.date = dt.date(2018, 6, 1),
    codes: tuple[str, ...] = C13_CODES,
    bar_overrides: dict[tuple[str, dt.date], dict] | None = None,
    adjust_overrides: dict[tuple[str, dt.date], dict] | None = None,
    omit_bars: set[tuple[str, dt.date]] | None = None,
    dataset_name: str = "validation-c13",
    weekly_events_rows: list[dict[str, str]] | None = None,
    daily_events_rows: list[dict[str, str]] | None = None,
    code_version: dict | None = None,
    include_closed_days: bool = False,
) -> dict:
    root = tmp_path / subdir
    root.mkdir(parents=True, exist_ok=True)
    window_days = open_days(start, end)
    pre_days = [day for day in open_days(prehistory_start, start - dt.timedelta(days=1)) if day != dt.date(2020, 1, 1)]
    all_days = pre_days + window_days
    overrides = bar_overrides or {}
    omitted = omit_bars or set()
    bars_map: dict[tuple[str, dt.date], dict] = {}
    for _code_index, code in enumerate(codes):
        base = 1.0 + _code_index * 0.2
        slope = (len(codes) - _code_index) * 0.00004
        for index, day in enumerate(all_days):
            if (code, day) in omitted:
                continue
            price = round(base * (1.0 + slope * index), 4)
            row = {
                "code": code,
                "date": day.isoformat(),
                "open": price,
                "high": round(price + 0.02, 4),
                "low": round(price - 0.02, 4),
                "close": round(price + 0.005, 4),
                "volume": 100000.0 + index * 100.0,
                "amount": 6_000_000.0 + index * 100.0,
                "source": "synthetic",
            }
            if (code, day) in overrides:
                row.update(overrides[(code, day)])
            bars_map[(code, day)] = row
    adjust_rows = []
    for _code_index, code in enumerate(codes):
        factor = 0.9 if code == codes[-1] else 1.0
        for day in all_days:
            if (code, day) in omitted:
                continue
            bar = bars_map[(code, day)]
            adj = {
                "code": code,
                "date": day.isoformat(),
                "split_factor": factor,
                "adj_close": bar["close"] * factor,
                "adj_open": bar["open"] * factor,
                "adj_high": bar["high"] * factor,
                "adj_low": bar["low"] * factor,
                "total_return_factor": 1.0,
                "method": "synthetic",
            }
            if adjust_overrides and (code, day) in adjust_overrides:
                adj.update(adjust_overrides[(code, day)])
            adjust_rows.append(adj)
    events = (
        weekly_events_rows
        if weekly_events_rows is not None
        else [
            make_weekly_event(
                codes[0],
                window_days[0],
                allowed_first=True,
                data_date=window_days[0],
                allowed_dates=[window_days[0]],
            )
        ]
    )
    snapshot = root / "etf_master.sqlite"
    connection = sqlite3.connect(snapshot)
    try:
        connection.executescript(SCHEMA_SQL)
        connection.executemany(
            "INSERT INTO calendar VALUES (?,?,?)",
            [(day.isoformat(), 1, "synthetic") for day in all_days],
        )
        if include_closed_days:
            closed = {start + dt.timedelta(days=i) for i in range((end - start).days + 1)} - set(window_days)
            connection.executemany(
                "INSERT INTO calendar VALUES (?,?,?)",
                [(day.isoformat(), 0, "synthetic") for day in sorted(closed)],
            )
        connection.executemany(
            "INSERT INTO bar VALUES (:code,:date,:open,:high,:low,:close,:volume,:amount,:source)",
            list(bars_map.values()),
        )
        connection.executemany(
            "INSERT INTO adjust_factor VALUES ("
            ":code,:date,:split_factor,:adj_close,:adj_open,:adj_high,:adj_low,:total_return_factor,:method)",
            adjust_rows,
        )
        counts: dict[str, int] = {}
        for code, _day in bars_map:
            counts[code] = counts.get(code, 0) + 1
        for code in codes:
            code_days = sorted(day for (c, day) in bars_map if c == code)
            first_date = code_days[0].isoformat() if code_days else None
            last_date = code_days[-1].isoformat() if code_days else None
            connection.execute(
                "INSERT INTO instrument VALUES (?,?,?,?,?,?,?,?)",
                (
                    code,
                    NAMES.get(code, ("测试ETF", "行业"))[0],
                    "SH" if code == "510300" else "SZ",
                    "sector_theme",
                    first_date,
                    last_date,
                    counts.get(code, 0),
                    "active",
                ),
            )
            connection.execute(
                "INSERT INTO universe VALUES (?,?,?,?,?,?)",
                (end.isoformat(), code, 1, first_date, last_date, first_date),
            )
            connection.execute(
                "INSERT INTO quality VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    code,
                    counts.get(code, 0),
                    counts.get(code, 0),
                    0,
                    0.0,
                    0,
                    0,
                    0,
                    0.0,
                    "research_ready",
                    "synthetic_validation_fixture",
                ),
            )
        connection.execute(
            "INSERT INTO corporate_action VALUES (?,?,?,?,?,?,?,?)",
            (codes[-1], window_days[2].isoformat(), "dividend", None, 0.01, 0.01, "synthetic", "medium"),
        )
        connection.execute("INSERT INTO meta VALUES ('snapshot_id','synthetic-c13')")
        connection.commit()
    finally:
        connection.close()
    events_path = write_events(root / "events.csv", events)
    daily_path = None
    if daily_events_rows is not None:
        daily_path = write_events_csv(root / "daily_macd_events.csv", daily_events_rows, DAILY_COLUMNS)
    calendar_file = root / "calendar_qp.csv"
    calendar_file.write_text(
        "\n".join(["date", *(day.isoformat() for day in window_days)]) + "\n",
        encoding="utf-8",
    )
    out_dir = root / "frozen"
    dataset = build_frozen_dataset(
        snapshot=snapshot,
        weekly_events=events_path,
        daily_events=daily_path,
        calendar_file=calendar_file,
        out_dir=out_dir,
        research_start=start,
        research_end=end,
        dataset_name=dataset_name,
        code_version=code_version,
    )
    return {
        "dataset": dataset,
        "days": window_days,
        "pre_days": pre_days,
        "all_days": all_days,
        "codes": codes,
        "bars": bars_map,
        "out_dir": out_dir,
        "daily_events_path": daily_path,
    }
