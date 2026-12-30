"""Independent DuckDB SQL engine for C3 T+20 event validation.

Candidate screening, trading-day indexing, maturity, fill evidence, whole-lot
sizing, fees, slippage, cash ledger, returns, benchmark and drawdown are all
computed by DuckDB SQL queries over the frozen Parquet views.  Python only
formats SQL parameters and serializes query results.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

import duckdb

from qp.research.freeze import FrozenDataset, Issue

from .common import ValidationInputError, as_dataset
from .parameters import (
    BENCHMARK_CODE,
    C3_HORIZON,
    COST_MODELS,
    LOT,
    NOTIONAL,
)
from .python_engine import manifest_window


def _escape(text: str) -> str:
    return str(text).replace("'", "''")


def _double(value: float) -> str:
    number = float(value)
    return repr(number)


def _decimal(value: float) -> str:
    return "CAST('" + format(Decimal(str(float(value))), "f") + "' AS DECIMAL(38,14))"


def assert_unique_c3_events(connection: duckdb.DuckDBPyConnection) -> None:
    duplicates = connection.execute(
        """
        SELECT code, data_date, count(*) AS n
        FROM events
        WHERE event_set = 'weekly_macd'
        GROUP BY code, data_date
        HAVING count(*) > 1
        ORDER BY code, data_date
        """
    ).fetchall()
    if duplicates:
        issues = [
            Issue(
                "duplicate_event",
                "error",
                "events",
                f"duplicate weekly_macd event in frozen input: {code}@{day} ({count} rows)",
                {"event_set": "weekly_macd", "code": code, "data_date": str(day), "count": int(count)},
            )
            for code, day, count in duplicates
        ]
        raise ValidationInputError(
            f"duplicate weekly_macd event keys found: {len(duplicates)}",
            issues=issues,
        )


def _validate_event_consistency(connection: duckdb.DuckDBPyConnection) -> None:
    inconsistent = connection.execute(
        """
        SELECT event_id, code, data_date, first_decision_date, allowed_any, allowed_first, allowed_dates
        FROM events
        WHERE event_set = 'weekly_macd'
          AND (
            allowed_any <> (len(allowed_dates) > 0)
            OR allowed_first <> list_contains(allowed_dates, first_decision_date)
          )
        ORDER BY code, data_date
        """
    ).fetchall()
    if inconsistent:
        issues = [
            Issue(
                "event_allowed_inconsistent",
                "error",
                "events",
                "weekly event allowed flags disagree with allowed_dates",
                {
                    "event_id": row[0],
                    "code": row[1],
                    "data_date": str(row[2]),
                    "first_decision_date": str(row[3]),
                },
            )
            for row in inconsistent
        ]
        raise ValidationInputError(
            f"inconsistent weekly_macd event rows found: {len(inconsistent)}",
            issues=issues,
        )


def _core_sql(
    *,
    cost_name: str,
    cost: Mapping[str, Any],
    notional: float,
    lot: int,
    horizon: int,
    benchmark_code: str,
    window_start: str,
    window_end: str,
    events_cte: str | None = None,
) -> str:
    rate = float(cost["commission_rate"])
    min_commission = float(cost["min_commission"])
    slippage = float(cost["slippage"])
    capital_dec = _decimal(notional)
    min_comm_dec = _decimal(min_commission)
    slip_dec = _decimal(slippage)
    rate_dec = _decimal(rate)
    lot_dec = f"CAST('{int(lot)}' AS DECIMAL(38,0))"
    cost_literal = _escape(cost_name)
    benchmark_literal = _escape(benchmark_code)
    notional_d = _double(notional)
    min_comm_d = _double(min_commission)
    rate_d = _double(rate)
    slip_d = _double(slippage)
    lot_d = str(int(lot))
    source_cte = (
        events_cte
        or """
    SELECT event_id, code, data_date, first_decision_date AS decision_date,
           allowed_any, allowed_first, allowed_dates,
           CASE WHEN allowed_first = FALSE THEN TRUE ELSE FALSE END AS selected,
           CASE WHEN allowed_first = FALSE THEN NULL ELSE 'allowed_first_true' END AS exclusion_reason
    FROM events
    WHERE event_set = 'weekly_macd'
"""
    )
    return f"""
WITH
cal AS (
    SELECT date, CAST(ROW_NUMBER() OVER (ORDER BY date) - 1 AS BIGINT) AS idx
    FROM calendar
    WHERE is_open = TRUE AND date >= DATE '{window_start}' AND date <= DATE '{window_end}'
),
weekly AS (
{source_cte}
),
with_cal AS (
    SELECT w.*,
           (SELECT MIN(idx) FROM cal WHERE cal.date > w.decision_date) AS entry_idx
    FROM weekly w
),
dated AS (
    SELECT w.*,
           ec.date AS entry_date,
           xc.date AS exit_date,
           CAST(w.entry_idx + {int(horizon) - 1} AS BIGINT) AS exit_idx
    FROM with_cal w
    LEFT JOIN cal ec ON ec.idx = w.entry_idx
    LEFT JOIN cal xc ON xc.idx = w.entry_idx + {int(horizon) - 1}
),
with_entry AS (
    SELECT d.*,
           eb.code AS entry_bar_code,
           eb.open AS entry_open_raw,
           eb.raw_volume AS entry_volume,
           CASE WHEN eb.code IS NOT NULL THEN TRUE ELSE FALSE END AS entry_bar_present,
           CASE
             WHEN eb.code IS NOT NULL
              AND eb.open IS NOT NULL AND isfinite(eb.open) AND eb.open > 0
              AND eb.raw_volume IS NOT NULL AND isfinite(eb.raw_volume) AND eb.raw_volume > 0
             THEN TRUE ELSE FALSE
           END AS entry_tradable
    FROM dated d
    LEFT JOIN bars_adjusted eb ON eb.code = d.code AND eb.date = d.entry_date
),
with_entry_price AS (
    SELECT e.*,
           e.entry_open_raw * (1.0 + {slip_d}) AS entry_buy_price_calc,
           CASE
             WHEN e.entry_tradable
              AND e.entry_open_raw * (1.0 + {slip_d}) > 0
              AND isfinite(e.entry_open_raw * (1.0 + {slip_d}))
              AND ({notional_d} / (e.entry_open_raw * (1.0 + {slip_d}))) <= 9007199254740992.0
             THEN TRUE ELSE FALSE
           END AS entry_price_ok
    FROM with_entry e
),
with_lots AS (
    SELECT p.*,
           CASE
             WHEN p.entry_price_ok
             THEN CAST(
                    CAST(CAST(p.entry_open_raw AS VARCHAR) AS DECIMAL(38,14))
                    * (1 + {slip_dec}) AS DECIMAL(38,14)
                  ) * {lot_dec}
             ELSE NULL
           END AS lot_cost_dec
    FROM with_entry_price p
),
with_lots2 AS (
    SELECT l.*,
           CASE
             WHEN l.entry_price_ok AND l.lot_cost_dec IS NOT NULL
             THEN GREATEST(
                   0,
                   LEAST(
                     FLOOR(({capital_dec} - {min_comm_dec}) / l.lot_cost_dec),
                     FLOOR({capital_dec} / CAST(l.lot_cost_dec * (1 + {rate_dec}) AS DECIMAL(38,14)))
                   )
                  )
             ELSE NULL
           END AS lots
    FROM with_lots l
),
with_buy AS (
    SELECT l.*,
           CASE
             WHEN l.entry_price_ok AND l.lots IS NOT NULL AND l.lots >= 1
             THEN CAST(l.lots AS BIGINT) * {lot_d}
             ELSE NULL
           END AS shares_bought
    FROM with_lots2 l
),
sized AS (
    SELECT b.*,
           CASE
             WHEN b.selected AND b.entry_idx IS NOT NULL
              AND b.entry_tradable AND b.entry_price_ok
              AND b.shares_bought IS NOT NULL
             THEN TRUE ELSE FALSE
           END AS entry_filled
    FROM with_buy b
),
with_exit AS (
    SELECT s.*,
           xb.code AS exit_bar_code,
           xb.close AS exit_close_raw,
           xb.raw_volume AS exit_volume,
           CASE WHEN xb.code IS NOT NULL THEN TRUE ELSE FALSE END AS exit_bar_present,
           CASE
             WHEN xb.code IS NOT NULL
              AND xb.close IS NOT NULL AND isfinite(xb.close) AND xb.close > 0
              AND xb.raw_volume IS NOT NULL AND isfinite(xb.raw_volume) AND xb.raw_volume > 0
             THEN TRUE ELSE FALSE
           END AS exit_tradable
    FROM sized s
    LEFT JOIN bars_adjusted xb ON xb.code = s.code AND xb.date = s.exit_date
),
statused AS (
    SELECT w.*,
           CASE
             WHEN NOT w.selected THEN 'excluded'
             WHEN w.entry_idx IS NULL THEN 'pending'
             WHEN NOT w.entry_bar_present THEN 'missing_price'
             WHEN NOT w.entry_tradable THEN 'unfillable'
             WHEN NOT w.entry_filled THEN 'unfillable'
             WHEN w.exit_date IS NULL THEN 'pending'
             WHEN NOT w.exit_bar_present THEN 'missing_price'
             WHEN NOT w.exit_tradable THEN 'unfillable'
             ELSE 'matured'
           END AS status
    FROM with_exit w
),
with_bench AS (
    SELECT st.*,
           bm_e.open AS bm_entry_open_raw,
           bm_e.raw_volume AS bm_entry_volume,
           bm_x.close AS bm_exit_close_raw,
           bm_x.raw_volume AS bm_exit_volume,
           CASE
             WHEN bm_e.code IS NOT NULL
              AND bm_e.open IS NOT NULL AND isfinite(bm_e.open) AND bm_e.open > 0
              AND bm_e.raw_volume IS NOT NULL AND isfinite(bm_e.raw_volume) AND bm_e.raw_volume > 0
             THEN TRUE ELSE FALSE
           END AS bm_entry_tradable,
           CASE
             WHEN bm_x.code IS NOT NULL
              AND bm_x.close IS NOT NULL AND isfinite(bm_x.close) AND bm_x.close > 0
              AND bm_x.raw_volume IS NOT NULL AND isfinite(bm_x.raw_volume) AND bm_x.raw_volume > 0
             THEN TRUE ELSE FALSE
           END AS bm_exit_tradable
    FROM statused st
    LEFT JOIN bars_adjusted bm_e
      ON bm_e.code = '{benchmark_literal}' AND bm_e.date = st.entry_date
    LEFT JOIN bars_adjusted bm_x
      ON bm_x.code = '{benchmark_literal}' AND bm_x.date = st.exit_date
),
with_bm_price AS (
    SELECT b.*,
           CASE
             WHEN b.status = 'matured' AND b.bm_entry_tradable
              AND b.bm_entry_open_raw * (1.0 + {slip_d}) > 0
              AND isfinite(b.bm_entry_open_raw * (1.0 + {slip_d}))
              AND ({notional_d} / (b.bm_entry_open_raw * (1.0 + {slip_d}))) <= 9007199254740992.0
             THEN TRUE ELSE FALSE
           END AS bm_price_ok
    FROM with_bench b
),
with_bm_lots AS (
    SELECT b.*,
           CASE
             WHEN b.bm_price_ok
             THEN CAST(
                    CAST(CAST(b.bm_entry_open_raw AS VARCHAR) AS DECIMAL(38,14))
                    * (1 + {slip_dec}) AS DECIMAL(38,14)
                  ) * {lot_dec}
             ELSE NULL
           END AS bm_lot_cost_dec
    FROM with_bm_price b
),
with_bm_lots2 AS (
    SELECT b.*,
           CASE
             WHEN b.bm_price_ok AND b.bm_lot_cost_dec IS NOT NULL
             THEN GREATEST(
                   0,
                   LEAST(
                     FLOOR(({capital_dec} - {min_comm_dec}) / b.bm_lot_cost_dec),
                     FLOOR({capital_dec} / CAST(b.bm_lot_cost_dec * (1 + {rate_dec}) AS DECIMAL(38,14)))
                   )
                  )
             ELSE NULL
           END AS bm_lots
    FROM with_bm_lots b
),
with_bm_shares AS (
    SELECT b.*,
           CASE
             WHEN b.bm_price_ok AND b.bm_lots IS NOT NULL AND b.bm_lots >= 1
             THEN CAST(b.bm_lots AS BIGINT) * {lot_d}
             ELSE NULL
           END AS bm_shares
    FROM with_bm_lots2 b
),
flags AS (
    SELECT b.*,
           CASE
             WHEN b.selected AND b.entry_filled
             THEN b.entry_open_raw
             ELSE NULL
           END AS entry_price,
           CASE
             WHEN b.selected AND b.entry_filled
             THEN b.entry_open_raw * (1.0 + {slip_d})
             ELSE NULL
           END AS buy_price,
           CASE
             WHEN b.selected AND b.entry_filled
             THEN b.shares_bought
             ELSE NULL
           END AS shares,
           CASE
             WHEN b.status = 'matured'
             THEN b.exit_close_raw
             ELSE NULL
           END AS exit_price,
           CASE
             WHEN b.status = 'matured'
             THEN b.exit_close_raw * (1.0 - {slip_d})
             ELSE NULL
           END AS sell_price,
           CASE
             WHEN b.status = 'matured' AND b.bm_entry_tradable AND b.bm_exit_tradable
              AND b.bm_shares IS NOT NULL
             THEN TRUE ELSE FALSE
           END AS benchmark_holding,
           CASE
             WHEN b.status = 'matured' AND b.bm_entry_tradable AND b.bm_exit_tradable
              AND b.bm_shares IS NOT NULL
             THEN b.bm_shares
             ELSE NULL
           END AS bm_shares_holding,
           CASE
             WHEN b.status = 'matured' AND b.bm_entry_tradable AND b.bm_exit_tradable
              AND b.bm_shares IS NOT NULL
             THEN b.bm_entry_open_raw
             ELSE NULL
           END AS bm_entry_price,
           CASE
             WHEN b.status = 'matured' AND b.bm_entry_tradable AND b.bm_exit_tradable
              AND b.bm_shares IS NOT NULL
             THEN b.bm_entry_open_raw * (1.0 + {slip_d})
             ELSE NULL
           END AS bm_buy_price,
           CASE
             WHEN b.status = 'matured' AND b.bm_entry_tradable AND b.bm_exit_tradable
              AND b.bm_shares IS NOT NULL
             THEN b.bm_exit_close_raw
             ELSE NULL
           END AS bm_exit_price,
           CASE
             WHEN b.status = 'matured' AND b.bm_entry_tradable AND b.bm_exit_tradable
              AND b.bm_shares IS NOT NULL
             THEN b.bm_exit_close_raw * (1.0 - {slip_d})
             ELSE NULL
           END AS bm_sell_price
    FROM with_bm_shares b
),
amounts AS (
    SELECT f.*,
           CASE WHEN f.shares IS NOT NULL THEN f.shares * f.buy_price ELSE NULL END AS buy_amount,
           CASE WHEN f.shares IS NOT NULL THEN f.shares * f.sell_price ELSE NULL END AS sell_amount,
           CASE WHEN f.bm_shares_holding IS NOT NULL
                THEN f.bm_shares_holding * f.bm_buy_price ELSE NULL END AS bm_buy_amount,
           CASE WHEN f.bm_shares_holding IS NOT NULL
                THEN f.bm_shares_holding * f.bm_sell_price ELSE NULL END AS bm_sell_amount
    FROM flags f
),
fees AS (
    SELECT a.*,
           CASE WHEN a.buy_amount IS NOT NULL
                THEN GREATEST({min_comm_d}, a.buy_amount * {rate_d}) ELSE NULL END AS buy_fee,
           CASE WHEN a.sell_amount IS NOT NULL
                THEN GREATEST({min_comm_d}, a.sell_amount * {rate_d}) ELSE NULL END AS sell_fee,
           CASE WHEN a.bm_buy_amount IS NOT NULL
                THEN GREATEST({min_comm_d}, a.bm_buy_amount * {rate_d}) ELSE NULL END AS bm_buy_fee,
           CASE WHEN a.bm_sell_amount IS NOT NULL
                THEN GREATEST({min_comm_d}, a.bm_sell_amount * {rate_d}) ELSE NULL END AS bm_sell_fee
    FROM amounts a
),
cash AS (
    SELECT f.*,
           CASE WHEN f.buy_amount IS NOT NULL
                THEN GREATEST(0.0, {notional_d} - f.buy_amount - f.buy_fee) ELSE NULL END AS cash_after_buy,
           CASE WHEN f.sell_amount IS NOT NULL
                THEN GREATEST(0.0, {notional_d} - f.buy_amount - f.buy_fee)
                     + f.sell_amount - f.sell_fee
                ELSE NULL END AS cash_final,
           CASE WHEN f.bm_buy_amount IS NOT NULL
                THEN GREATEST(0.0, {notional_d} - f.bm_buy_amount - f.bm_buy_fee) ELSE NULL END AS bm_cash_after_buy,
           CASE WHEN f.bm_sell_amount IS NOT NULL
                THEN GREATEST(0.0, {notional_d} - f.bm_buy_amount - f.bm_buy_fee)
                     + f.bm_sell_amount - f.bm_sell_fee
                ELSE NULL END AS bm_cash_final
    FROM fees f
),
returns AS (
    SELECT c.*,
           CASE WHEN c.cash_final IS NOT NULL THEN c.cash_final / {notional_d} - 1.0 ELSE NULL END AS net_return,
           CASE WHEN c.exit_price IS NOT NULL AND c.entry_price IS NOT NULL AND c.entry_price > 0
                THEN c.exit_price / c.entry_price - 1.0 ELSE NULL END AS gross_return,
           CASE WHEN c.bm_cash_final IS NOT NULL
                THEN c.bm_cash_final / {notional_d} - 1.0 ELSE NULL END AS benchmark_net_return
    FROM cash c
),
final AS (
    SELECT r.*,
           CASE WHEN r.net_return IS NOT NULL AND r.benchmark_net_return IS NOT NULL
                THEN r.net_return - r.benchmark_net_return ELSE NULL END AS excess_return
    FROM returns r
)
SELECT
    event_id,
    code,
    data_date,
    decision_date,
    '{cost_literal}' AS cost_model,
    selected,
    exclusion_reason,
    status,
    entry_idx,
    exit_idx,
    CASE WHEN selected THEN entry_date ELSE NULL END AS entry_date,
    CASE WHEN selected THEN exit_date ELSE NULL END AS exit_date,
    entry_price,
    buy_price,
    shares,
    buy_amount,
    buy_fee,
    cash_after_buy,
    exit_price,
    sell_price,
    sell_amount,
    sell_fee,
    cash_final,
    gross_return,
    net_return,
    benchmark_net_return,
    excess_return,
    entry_filled,
    benchmark_holding,
    entry_open_raw,
    bm_entry_price,
    code AS instrument_code
FROM final
"""


def _mdd_sql(*, benchmark_code: str, window_start: str, window_end: str) -> str:
    benchmark_literal = _escape(benchmark_code)
    return f"""
WITH
cal AS (
    SELECT date, CAST(ROW_NUMBER() OVER (ORDER BY date) - 1 AS BIGINT) AS idx
    FROM calendar
    WHERE is_open = TRUE AND date >= DATE '{window_start}' AND date <= DATE '{window_end}'
),
event_days AS (
    SELECT c.event_id, c.cost_model, c.code, c.entry_open_raw,
           cal.idx, cal.date
    FROM core c
    JOIN cal ON cal.idx BETWEEN c.entry_idx AND c.exit_idx
    WHERE c.selected AND c.entry_filled AND c.status = 'matured'
),
event_bars AS (
    SELECT ed.event_id, ed.cost_model, ed.idx, ed.entry_open_raw, b.close AS close,
           CASE
             WHEN b.code IS NOT NULL AND b.close IS NOT NULL
              AND isfinite(b.close) AND b.close > 0
             THEN TRUE ELSE FALSE
           END AS valid
    FROM event_days ed
    LEFT JOIN bars_adjusted b ON b.code = ed.code AND b.date = ed.date
),
event_peak AS (
    SELECT *,
           GREATEST(
             entry_open_raw,
             MAX(CASE WHEN valid THEN close ELSE NULL END) OVER (
               PARTITION BY event_id, cost_model ORDER BY idx
               ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
             )
           ) AS peak
    FROM event_bars
),
event_mdd AS (
    SELECT event_id, cost_model,
           CASE WHEN BOOL_AND(valid)
                THEN MAX(CASE WHEN valid THEN (peak - close) / peak ELSE NULL END)
                ELSE NULL
           END AS mdd
    FROM event_peak
    GROUP BY event_id, cost_model
),
bm_days AS (
    SELECT c.event_id, c.cost_model, c.bm_entry_price, cal.idx, cal.date
    FROM core c
    JOIN cal ON cal.idx BETWEEN c.entry_idx AND c.exit_idx
    WHERE c.selected AND c.status = 'matured' AND c.benchmark_holding
),
bm_bars AS (
    SELECT bd.event_id, bd.cost_model, bd.idx, bd.bm_entry_price, b.close AS close,
           CASE
             WHEN b.code IS NOT NULL AND b.close IS NOT NULL
              AND isfinite(b.close) AND b.close > 0
             THEN TRUE ELSE FALSE
           END AS valid
    FROM bm_days bd
    LEFT JOIN bars_adjusted b ON b.code = '{benchmark_literal}' AND b.date = bd.date
),
bm_peak AS (
    SELECT *,
           GREATEST(
             bm_entry_price,
             MAX(CASE WHEN valid THEN close ELSE NULL END) OVER (
               PARTITION BY event_id, cost_model ORDER BY idx
               ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
             )
           ) AS peak
    FROM bm_bars
),
bm_mdd AS (
    SELECT event_id, cost_model,
           CASE WHEN BOOL_AND(valid)
                THEN MAX(CASE WHEN valid THEN (peak - close) / peak ELSE NULL END)
                ELSE NULL
           END AS benchmark_mdd
    FROM bm_peak
    GROUP BY event_id, cost_model
)
SELECT c.event_id, c.cost_model,
       em.mdd AS mdd,
       bm.benchmark_mdd AS benchmark_mdd
FROM core c
LEFT JOIN event_mdd em ON em.event_id = c.event_id AND em.cost_model = c.cost_model
LEFT JOIN bm_mdd bm ON bm.event_id = c.event_id AND bm.cost_model = c.cost_model
"""


def run_c3_sql(
    dataset: FrozenDataset | Any,
    *,
    cost_models: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    handle = as_dataset(dataset)
    models = COST_MODELS if cost_models is None else cost_models
    window_start, window_end = (value.isoformat() for value in manifest_window(handle))
    output_rows: list[dict[str, Any]] = []
    query_hashes: dict[str, str] = {}
    counts: dict[str, int] = {}
    with handle.connect() as connection:
        assert_unique_c3_events(connection)
        _validate_event_consistency(connection)
        for cost_name, cost in models.items():
            core_sql = _core_sql(
                cost_name=cost_name,
                cost=cost,
                notional=float(NOTIONAL),
                lot=int(LOT),
                horizon=int(C3_HORIZON),
                benchmark_code=str(BENCHMARK_CODE),
                window_start=window_start,
                window_end=window_end,
            )
            connection.execute("DROP TABLE IF EXISTS core")
            connection.execute(f"CREATE TEMP TABLE core AS {core_sql}")
            query_hashes[f"{cost_name}.core"] = hashlib.sha256(core_sql.encode("utf-8")).hexdigest()
            mdd_sql = _mdd_sql(
                benchmark_code=str(BENCHMARK_CODE),
                window_start=window_start,
                window_end=window_end,
            )
            query_hashes[f"{cost_name}.mdd"] = hashlib.sha256(mdd_sql.encode("utf-8")).hexdigest()
            mdd_rows = connection.execute(mdd_sql).fetchall()
            mdd_map = {(row[0], row[1]): (row[2], row[3]) for row in mdd_rows}
            cursor = connection.execute(
                """
                SELECT event_id, code, data_date, decision_date, cost_model,
                       selected, exclusion_reason, status, entry_date, exit_date,
                       entry_price, buy_price, shares, buy_amount, buy_fee,
                       cash_after_buy, exit_price, sell_price, sell_amount,
                       sell_fee, cash_final, gross_return, net_return,
                       benchmark_net_return, excess_return
                FROM core
                ORDER BY code, data_date
                """
            )
            columns = [description[0] for description in cursor.description]
            selected_count = 0
            for raw_row in cursor.fetchall():
                record = dict(zip(columns, raw_row, strict=True))
                mdd, benchmark_mdd = mdd_map.get((record["event_id"], record["cost_model"]), (None, None))
                record["mdd"] = mdd
                record["benchmark_mdd"] = benchmark_mdd
                for field in ("data_date", "decision_date", "entry_date", "exit_date"):
                    value = record[field]
                    record[field] = value.isoformat() if hasattr(value, "isoformat") else value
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
                    "mdd",
                    "benchmark_mdd",
                ):
                    if record.get(field) is not None:
                        record[field] = float(record[field])
                if record.get("shares") is not None:
                    record["shares"] = int(record["shares"])
                if record["selected"]:
                    selected_count += 1
                output_rows.append(record)
            counts[cost_name] = selected_count
            connection.execute("DROP TABLE IF EXISTS core")
    output_rows.sort(key=lambda row: (row["code"], row["data_date"], row["cost_model"]))
    return {
        "name": "duckdb_sql",
        "implementation": "qp.research.validation.sql_c3 DuckDB SQL CTE engine",
        "version": {"duckdb": duckdb.__version__, "query_sha256": query_hashes},
        "rows": output_rows,
        "counts": {"selected_by_cost_model": counts},
    }
