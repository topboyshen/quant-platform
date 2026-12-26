"""Independent DuckDB SQL engine for phase-4 C1-C4 candidate validation rows."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

import duckdb

from qp.research.freeze import FrozenDataset, Issue

from .common import SQLExecutor, ValidationInputError, as_dataset
from .parameters import BENCHMARK_CODE, C3_HORIZON, COST_MODELS, LOT, NOTIONAL
from .python_engine import manifest_window
from .sql_c3 import _core_sql, _mdd_sql

PHASE4_CANDIDATES: dict[str, tuple[str, str, str]] = {
    "C1": ("weekly_macd", "allowed_any = TRUE", "list_extract(allowed_dates, 1)"),
    "C2": (
        "weekly_macd",
        "allowed_any = TRUE AND first_level = 'critical'",
        "list_extract(allowed_dates, 1)",
    ),
    "C3": ("weekly_macd", "allowed_first = FALSE", "first_decision_date"),
    "C4": ("daily_macd", "allowed_any = TRUE", "first_decision_date"),
}


def _events_cte(candidate: str) -> str:
    event_set, predicate, decision_expr = PHASE4_CANDIDATES[candidate]
    return f"""
    SELECT event_id, code, data_date, {decision_expr} AS decision_date,
           TRUE AS selected, CAST(NULL AS VARCHAR) AS exclusion_reason
    FROM events
    WHERE event_set = '{event_set}' AND {predicate}
"""


def _assert_unique_events(connection: SQLExecutor) -> None:
    duplicates = connection.execute(
        """
        SELECT event_set, code, data_date, count(*) AS n
        FROM events
        WHERE event_set IN ('weekly_macd', 'daily_macd')
        GROUP BY event_set, code, data_date
        HAVING count(*) > 1
        ORDER BY event_set, code, data_date
        """
    ).fetchall()
    if duplicates:
        issues = [
            Issue(
                "duplicate_event",
                "error",
                "events",
                f"duplicate {event_set} event in frozen input: {code}@{day} ({count} rows)",
                {"event_set": event_set, "code": code, "data_date": str(day), "count": int(count)},
            )
            for event_set, code, day, count in duplicates
        ]
        raise ValidationInputError(f"duplicate event keys found: {len(duplicates)}", issues=issues)


def _normalise_row(raw: Mapping[str, Any], candidate: str, mdd: tuple[Any, Any]) -> dict[str, Any]:
    record = dict(raw)
    record["candidate"] = candidate
    for field in ("data_date", "decision_date", "entry_date", "exit_date"):
        value = record.get(field)
        record[field] = value.isoformat() if value is not None and hasattr(value, "isoformat") else value
    for field in (
        "entry_price",
        "buy_price",
        "buy_amount",
        "buy_fee",
        "cash_after_buy",
        "exit_price",
        "sell_price",
        "sell_amount",
        "sell_fee",
        "cash_final",
        "gross_return",
        "net_return",
        "benchmark_net_return",
        "excess_return",
    ):
        if record.get(field) is not None:
            record[field] = float(record[field])
    for field, value in zip(("mdd", "benchmark_mdd"), mdd, strict=True):
        record[field] = float(value) if value is not None else None
    if record.get("shares") is not None:
        record["shares"] = int(record["shares"])
    return record


def run_phase4_sql(dataset: FrozenDataset | Any) -> dict[str, Any]:
    handle = as_dataset(dataset)
    window_start, window_end = (value.isoformat() for value in manifest_window(handle))
    output_rows: list[dict[str, Any]] = []
    query_hashes: dict[str, str] = {}
    counts: dict[str, int] = {}
    with handle.connect() as connection:
        _assert_unique_events(connection)
        for candidate in PHASE4_CANDIDATES:
            cte = _events_cte(candidate)
            for cost_name, cost in COST_MODELS.items():
                core_sql = _core_sql(
                    cost_name=cost_name,
                    cost=cost,
                    notional=float(NOTIONAL),
                    lot=int(LOT),
                    horizon=int(C3_HORIZON),
                    benchmark_code=str(BENCHMARK_CODE),
                    window_start=window_start,
                    window_end=window_end,
                    events_cte=cte,
                )
                connection.execute("DROP TABLE IF EXISTS core")
                connection.execute(f"CREATE TEMP TABLE core AS {core_sql}")
                query_hashes[f"{candidate}.{cost_name}.core"] = hashlib.sha256(core_sql.encode("utf-8")).hexdigest()
                mdd_sql = _mdd_sql(
                    benchmark_code=str(BENCHMARK_CODE),
                    window_start=window_start,
                    window_end=window_end,
                )
                query_hashes[f"{candidate}.{cost_name}.mdd"] = hashlib.sha256(mdd_sql.encode("utf-8")).hexdigest()
                mdd_map = {(row[0], row[1]): (row[2], row[3]) for row in connection.execute(mdd_sql).fetchall()}
                cursor = connection.execute(
                    """
                    SELECT event_id, code, data_date, decision_date, cost_model, status,
                           entry_date, exit_date, entry_price, buy_price, shares,
                           buy_amount, buy_fee, cash_after_buy, exit_price, sell_price,
                           sell_amount, sell_fee, cash_final, gross_return, net_return,
                           benchmark_net_return, excess_return
                    FROM core
                    ORDER BY code, data_date
                    """
                )
                columns = [description[0] for description in cursor.description]
                candidate_count = 0
                for raw_row in cursor.fetchall():
                    record = dict(zip(columns, raw_row, strict=True))
                    mdd = mdd_map.get((record["event_id"], record["cost_model"]), (None, None))
                    output_rows.append(_normalise_row(record, candidate, mdd))
                    candidate_count += 1
                counts[f"{candidate}.{cost_name}"] = candidate_count
                connection.execute("DROP TABLE IF EXISTS core")
    output_rows.sort(key=lambda row: (row["candidate"], row["cost_model"], row["code"], row["data_date"]))
    return {
        "name": "duckdb_sql_phase4",
        "implementation": "qp.research.validation.sql_phase4 DuckDB SQL CTE engine",
        "version": {"duckdb": duckdb.__version__, "query_sha256": query_hashes},
        "rows": output_rows,
        "counts": counts,
    }
