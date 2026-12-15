"""Synthetic source builders for the research freeze layer tests.

These fixtures intentionally mirror the sqlite snapshot schema and the phase-2 /
phase-4 event CSV columns without committing any market data.
"""

from __future__ import annotations

import csv
import datetime as dt
import sqlite3
from pathlib import Path

WEEKLY_COLUMNS = [
    "code",
    "name",
    "sector",
    "data_date",
    "first_decision_date",
    "last_decision_date",
    "days_triggered",
    "allowed_any",
    "allowed_first",
    "allowed_dates",
    "first_level",
    "levels",
    "gates",
    "dif",
    "dea",
    "weekly_close",
    "oil_ambiguous",
]

DAILY_COLUMNS = [
    "code",
    "name",
    "sector",
    "data_date",
    "first_decision_date",
    "last_decision_date",
    "days_triggered",
    "signal_type",
    "period",
    "dif",
    "dea",
    "close",
    "first_level",
    "gate",
    "allowed_any",
    "allowed_first",
]

SCHEMA_SQL = """
CREATE TABLE instrument(code text primary key,name text,exchange text,asset_class text,first_bar text,last_bar text,bars integer,status text);
CREATE TABLE calendar(date text primary key,is_open integer,source text);
CREATE TABLE bar(code text,date text,open real,high real,low real,close real,volume real,amount real,source text,primary key(code,date));
CREATE TABLE corporate_action(code text,ex_date text,type text,price_ratio real,dividend real,cumulative_delta real,source text,confidence text,primary key(code,ex_date,type));
CREATE TABLE adjust_factor(code text,date text,split_factor real,adj_close real,adj_open real,adj_high real,adj_low real,total_return_factor real,method text,primary key(code,date));
CREATE TABLE universe(as_of text,code text,in_universe integer,first_bar text,last_bar text,eligible_from text,primary key(as_of,code));
CREATE TABLE quality(code text primary key,bars integer,expected_sessions integer,missing_sessions integer,missing_pct real,dividends integer,splits integer,unmatched_raw_jumps integer,max_adj_jump real,status text,gate_blockers text);
CREATE TABLE meta(key text primary key,value text);
"""

CODES = ("510300", "AAA", "BBB")
NAMES = {"510300": ("沪深300ETF", "宽基"), "AAA": ("测试ETF", "行业"), "BBB": ("样本ETF", "成长")}


def weekdays(start: dt.date, end: dt.date) -> list[dt.date]:
    days = []
    day = start
    while day <= end:
        if day.weekday() < 5:
            days.append(day)
        day += dt.timedelta(days=1)
    return days


def default_calendar() -> list[dt.date]:
    return [dt.date(2020, 1, 2)] + weekdays(dt.date(2020, 1, 3), dt.date(2020, 3, 31))


def default_bars(days: list[dt.date]):
    rows = []
    for code_index, code in enumerate(CODES):
        for index, day in enumerate(days):
            base = 1.0 + code_index * 0.25 + index * 0.004
            open_ = round(base, 3)
            close = round(base + 0.01, 3)
            rows.append(
                {
                    "code": code,
                    "date": day.isoformat(),
                    "open": open_,
                    "high": round(base + 0.02, 3),
                    "low": round(base - 0.02, 3),
                    "close": close,
                    "volume": 100000.0 + index * 1000.0,
                    "amount": round((100000.0 + index * 1000.0) * close, 2),
                    "source": "synthetic",
                }
            )
    return rows


def default_adjust(bars):
    rows = []
    for bar in bars:
        factor = 0.9 if bar["code"] == "AAA" else 1.0
        rows.append(
            {
                "code": bar["code"],
                "date": bar["date"],
                "split_factor": 0.9 if bar["code"] == "AAA" else 1.0,
                "adj_close": bar["close"] * factor,
                "adj_open": bar["open"] * factor,
                "adj_high": bar["high"] * factor,
                "adj_low": bar["low"] * factor,
                "total_return_factor": 1.0,
                "method": "synthetic",
            }
        )
    return rows


def default_weekly_events():
    return [
        {
            "code": "510300",
            "name": "沪深300ETF",
            "sector": "宽基",
            "data_date": "2019-12-27",
            "first_decision_date": "2020-01-02",
            "last_decision_date": "2020-01-02",
            "days_triggered": "1",
            "allowed_any": "True",
            "allowed_first": "True",
            "allowed_dates": "2020-01-02",
            "first_level": "ok",
            "levels": "ok",
            "gates": "allowed",
            "dif": "0.076918",
            "dea": "0.076218",
            "weekly_close": "4.542694",
            "oil_ambiguous": "False",
        },
        {
            "code": "AAA",
            "name": "测试ETF",
            "sector": "行业",
            "data_date": "2019-12-27",
            "first_decision_date": "2020-01-02",
            "last_decision_date": "2020-01-02",
            "days_triggered": "1",
            "allowed_any": "False",
            "allowed_first": "False",
            "allowed_dates": "",
            "first_level": "critical",
            "levels": "critical",
            "gates": "blocked",
            "dif": "-0.01",
            "dea": "-0.02",
            "weekly_close": "1.234",
            "oil_ambiguous": "False",
        },
        {
            "code": "BBB",
            "name": "样本ETF",
            "sector": "成长",
            "data_date": "2019-12-27",
            "first_decision_date": "2020-01-02",
            "last_decision_date": "2020-01-08",
            "days_triggered": "5",
            "allowed_any": "True",
            "allowed_first": "False",
            "allowed_dates": "2020-01-07|2020-01-08",
            "first_level": "critical",
            "levels": "critical|ok",
            "gates": "blocked|allowed",
            "dif": "0.02",
            "dea": "0.01",
            "weekly_close": "1.111",
            "oil_ambiguous": "True",
        },
    ]


def default_daily_events():
    return [
        {
            "code": "510300",
            "name": "沪深300ETF",
            "sector": "宽基",
            "data_date": "2020-01-02",
            "first_decision_date": "2020-01-02",
            "last_decision_date": "2020-01-02",
            "days_triggered": "1",
            "signal_type": "daily_macd_golden_cross",
            "period": "D",
            "dif": "0.001",
            "dea": "0.0005",
            "close": "1.100",
            "first_level": "ok",
            "gate": "allowed",
            "allowed_any": "True",
            "allowed_first": "True",
        },
        {
            "code": "AAA",
            "name": "测试ETF",
            "sector": "行业",
            "data_date": "2020-01-03",
            "first_decision_date": "2020-01-03",
            "last_decision_date": "2020-01-03",
            "days_triggered": "1",
            "signal_type": "daily_macd_golden_cross",
            "period": "D",
            "dif": "-0.001",
            "dea": "0.0005",
            "close": "1.200",
            "first_level": "critical",
            "gate": "blocked",
            "allowed_any": "False",
            "allowed_first": "False",
        },
    ]


def write_events_csv(path: Path, rows, columns, *, bom: bool = True) -> Path:
    encoding = "utf-8-sig" if bom else "utf-8"
    with path.open("w", encoding=encoding, newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def write_snapshot(
    path: Path,
    *,
    calendar_days: list[dt.date] | None = None,
    bars=None,
    adjust=None,
    research_end: str = "2020-03-31",
    include_future_bars: int = 0,
) -> Path:
    days = default_calendar() if calendar_days is None else list(calendar_days)
    if bars is None:
        bars = default_bars(days)
    if adjust is None:
        adjust = default_adjust(bars)
    if include_future_bars:
        last_day = days[-1]
        extra_days = []
        day = last_day + dt.timedelta(days=1)
        while len(extra_days) < include_future_bars:
            if day.weekday() < 5:
                extra_days.append(day)
            day += dt.timedelta(days=1)
        index = len(days)
        for code_index, code in enumerate(CODES):
            for offset, day in enumerate(extra_days):
                base = 2.0 + code_index * 0.25 + (index + offset) * 0.004
                bar = {
                    "code": code,
                    "date": day.isoformat(),
                    "open": round(base, 3),
                    "high": round(base + 0.02, 3),
                    "low": round(base - 0.02, 3),
                    "close": round(base + 0.01, 3),
                    "volume": 200000.0,
                    "amount": round(200000.0 * (base + 0.01), 2),
                    "source": "synthetic_future",
                }
                bars = [*bars, bar]
                factor = 0.9 if code == "AAA" else 1.0
                adjust = [
                    *adjust,
                    {
                        "code": code,
                        "date": day.isoformat(),
                        "split_factor": factor,
                        "adj_close": bar["close"] * factor,
                        "adj_open": bar["open"] * factor,
                        "adj_high": bar["high"] * factor,
                        "adj_low": bar["low"] * factor,
                        "total_return_factor": 1.0,
                        "method": "synthetic",
                    },
                ]

    connection = sqlite3.connect(path)
    try:
        connection.executescript(SCHEMA_SQL)
        calendar_rows = [(day.isoformat(), 1, "synthetic") for day in days]
        calendar_rows.append(("2020-01-01", 0, "synthetic"))
        connection.executemany("INSERT INTO calendar VALUES (?,?,?)", calendar_rows)
        connection.executemany(
            "INSERT INTO bar VALUES (:code,:date,:open,:high,:low,:close,:volume,:amount,:source)", bars
        )
        connection.executemany(
            "INSERT INTO adjust_factor VALUES ("
            ":code,:date,:split_factor,:adj_close,:adj_open,:adj_high,:adj_low,:total_return_factor,:method)",
            adjust,
        )
        in_window_counts = {}
        for bar in bars:
            if bar["date"] <= research_end:
                in_window_counts[bar["code"]] = in_window_counts.get(bar["code"], 0) + 1
        for code in CODES:
            first_date = min(bar["date"] for bar in bars if bar["code"] == code)
            last_date = max(bar["date"] for bar in bars if bar["code"] == code and bar["date"] <= research_end)
            connection.execute(
                "INSERT INTO instrument VALUES (?,?,?,?,?,?,?,?)",
                (
                    code,
                    NAMES[code][0],
                    "SH" if code == "510300" else "SZ",
                    "sector_theme",
                    first_date,
                    last_date,
                    in_window_counts.get(code, 0),
                    "active",
                ),
            )
            connection.execute(
                "INSERT INTO universe VALUES (?,?,?,?,?,?)",
                (research_end, code, 1, first_date, last_date, first_date),
            )
            connection.execute(
                "INSERT INTO quality VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    code,
                    in_window_counts.get(code, 0),
                    in_window_counts.get(code, 0),
                    0,
                    0.0,
                    0,
                    0,
                    0,
                    0.0,
                    "research_ready",
                    "synthetic_fixture",
                ),
            )
        connection.execute(
            "INSERT INTO corporate_action VALUES (?,?,?,?,?,?,?,?)",
            ("AAA", "2020-01-15", "dividend", None, 0.01, 0.01, "synthetic", "medium"),
        )
        connection.execute("INSERT INTO meta VALUES ('snapshot_id','synthetic-test')")
        connection.execute("INSERT INTO meta VALUES ('created_at','2020-04-01T10:00:00+08:00')")
        connection.commit()
    finally:
        connection.close()
    return path


def build_source(tmp_path: Path, *, subdir: str = "source", weekly_rows=None, daily_rows=None, **snapshot_kwargs):
    root = tmp_path / subdir
    root.mkdir(parents=True, exist_ok=True)
    snapshot = write_snapshot(root / "etf_master.sqlite", **snapshot_kwargs)
    weekly = write_events_csv(
        root / "events.csv",
        default_weekly_events() if weekly_rows is None else weekly_rows,
        WEEKLY_COLUMNS,
    )
    daily = write_events_csv(
        root / "daily_macd_events.csv",
        default_daily_events() if daily_rows is None else daily_rows,
        DAILY_COLUMNS,
    )
    calendar_file = root / "calendar_qp.csv"
    days = snapshot_kwargs.get("calendar_days") or default_calendar()
    calendar_file.write_text("\n".join(["date", *(day.isoformat() for day in days)]) + "\n", encoding="utf-8")
    return {
        "snapshot": snapshot,
        "weekly_events": weekly,
        "daily_events": daily,
        "calendar_file": calendar_file,
    }


def build_args(source: dict[str, Path], out_dir: Path, **overrides):
    args = {
        "snapshot": source["snapshot"],
        "weekly_events": source["weekly_events"],
        "daily_events": source["daily_events"],
        "calendar_file": source["calendar_file"],
        "out_dir": out_dir,
        "research_start": dt.date(2020, 1, 2),
        "research_end": dt.date(2020, 3, 31),
        "dataset_name": "synthetic",
    }
    args.update(overrides)
    return args
