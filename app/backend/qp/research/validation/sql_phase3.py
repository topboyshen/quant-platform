"""Independent DuckDB SQL engine for phase-3 weekly MACD T+5/T+10/T+20 rows."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

import duckdb

from qp.research.freeze import FrozenDataset

from .common import as_dataset
from .parameters import BENCHMARK_CODE, COST_MODELS, LOT, NOTIONAL
from .python_engine import manifest_window
from .python_phase3 import PHASE3_HORIZONS
from .sql_c3 import _decimal, _double, _escape


def _phase3_sql(
    *,
    horizon: int,
    cost_name: str,
    cost: Mapping[str, Any],
    window_start: str,
    window_end: str,
) -> str:
    rate = float(cost["commission_rate"])
    min_commission = float(cost["min_commission"])
    slippage = float(cost["slippage"])
    stamp_duty = float(cost.get("stamp_duty", 0.0))
    capital_dec = _decimal(NOTIONAL)
    min_comm_dec = _decimal(min_commission)
    slip_dec = _decimal(slippage)
    rate_dec = _decimal(rate)
    lot_dec = f"CAST('{int(LOT)}' AS DECIMAL(38,0))"
    cost_literal = _escape(cost_name)
    benchmark_literal = _escape(BENCHMARK_CODE)
    notional_d = _double(NOTIONAL)
    min_comm_d = _double(min_commission)
    rate_d = _double(rate)
    slip_d = _double(slippage)
    stamp_d = _double(stamp_duty)
    lot_d = str(int(LOT))
    return f"""
WITH
cal AS (
    SELECT date, CAST(ROW_NUMBER() OVER (ORDER BY date) - 1 AS BIGINT) AS idx
    FROM calendar
    WHERE is_open = TRUE AND date >= DATE '{window_start}' AND date <= DATE '{window_end}'
),
events_src AS (
    SELECT event_id, code, data_date, list_extract(allowed_dates, 1) AS decision_date
    FROM events
    WHERE event_set = 'weekly_macd' AND allowed_any = TRUE
),
with_cal AS (
    SELECT e.*,
           (SELECT MIN(idx) FROM cal WHERE cal.date > e.decision_date) AS entry_idx
    FROM events_src e
),
dated AS (
    SELECT w.*,
           xc.date AS exit_date,
           CAST(w.entry_idx + {int(horizon) - 1} AS BIGINT) AS exit_idx,
           CASE WHEN w.entry_idx IS NOT NULL AND xc.date IS NOT NULL THEN TRUE ELSE FALSE END AS in_window
    FROM with_cal w
    LEFT JOIN cal xc ON xc.idx = w.entry_idx + {int(horizon) - 1}
),
joined AS (
    SELECT d.*,
           ec.date AS entry_date,
           eb.code AS entry_bar_code,
           eb.open AS entry_open,
           xb.code AS exit_bar_code,
           xb.close AS exit_close,
           CASE
             WHEN eb.code IS NOT NULL AND xb.code IS NOT NULL
              AND eb.open IS NOT NULL AND isfinite(eb.open) AND eb.open > 0
              AND eb.high IS NOT NULL AND isfinite(eb.high) AND eb.high > 0
              AND eb.low IS NOT NULL AND isfinite(eb.low) AND eb.low > 0
              AND eb.close IS NOT NULL AND isfinite(eb.close) AND eb.close > 0
              AND xb.open IS NOT NULL AND isfinite(xb.open) AND xb.open > 0
              AND xb.high IS NOT NULL AND isfinite(xb.high) AND xb.high > 0
              AND xb.low IS NOT NULL AND isfinite(xb.low) AND xb.low > 0
              AND xb.close IS NOT NULL AND isfinite(xb.close) AND xb.close > 0
             THEN TRUE ELSE FALSE
           END AS bars_present
    FROM dated d
    LEFT JOIN cal ec ON ec.idx = d.entry_idx
    LEFT JOIN bars_adjusted eb ON eb.code = d.code AND eb.date = ec.date
    LEFT JOIN bars_adjusted xb ON xb.code = d.code AND xb.date = d.exit_date
),
priced AS (
    SELECT j.*,
           CASE
             WHEN j.in_window AND j.bars_present
              AND j.entry_open IS NOT NULL AND isfinite(j.entry_open) AND j.entry_open > 0
              AND j.exit_close IS NOT NULL AND isfinite(j.exit_close) AND j.exit_close > 0
             THEN TRUE ELSE FALSE
           END AS price_ok
    FROM joined j
),
lots AS (
    SELECT p.*,
           CASE
             WHEN p.price_ok
             THEN CAST(
                    CAST(CAST(p.entry_open AS VARCHAR) AS DECIMAL(38,14)) * (1 + {slip_dec})
                    AS DECIMAL(38,14)
                  ) * {lot_dec}
             ELSE NULL
           END AS lot_cost_dec
    FROM priced p
),
lots2 AS (
    SELECT l.*,
           CASE
             WHEN l.lot_cost_dec IS NOT NULL
             THEN GREATEST(
                    0,
                    LEAST(
                      FLOOR(({capital_dec} - {min_comm_dec}) / l.lot_cost_dec),
                      FLOOR({capital_dec} / CAST(l.lot_cost_dec * (1 + {rate_dec}) AS DECIMAL(38,14)))
                    )
                  )
             ELSE NULL
           END AS lots
    FROM lots l
),
sim AS (
    SELECT l.*,
           CASE WHEN l.lots IS NOT NULL AND l.lots >= 1 THEN CAST(l.lots AS BIGINT) * {lot_d} ELSE NULL END AS shares
    FROM lots2 l
),
sized AS (
    SELECT s.*,
           CASE WHEN s.shares IS NOT NULL THEN TRUE ELSE FALSE END AS sim_ok,
           s.entry_open * (1.0 + {slip_d}) AS entry_fill,
           s.exit_close * (1.0 - {slip_d}) AS exit_sell_price
    FROM sim s
),
amounts AS (
    SELECT s.*,
           CASE WHEN s.sim_ok THEN s.shares * s.entry_fill ELSE NULL END AS buy_amount,
           CASE WHEN s.sim_ok THEN s.shares * s.exit_sell_price ELSE NULL END AS sell_amount
    FROM sized s
),
fees AS (
    SELECT a.*,
           CASE WHEN a.buy_amount IS NOT NULL THEN GREATEST({min_comm_d}, a.buy_amount * {rate_d}) ELSE NULL END AS buy_fee,
           CASE WHEN a.sell_amount IS NOT NULL
                THEN GREATEST({min_comm_d}, a.sell_amount * {rate_d}) + a.sell_amount * {stamp_d}
                ELSE NULL END AS sell_fee
    FROM amounts a
),
cash AS (
    SELECT f.*,
           CASE WHEN f.buy_amount IS NOT NULL
                THEN GREATEST(0.0, {notional_d} - f.buy_amount - f.buy_fee)
                ELSE NULL END AS cash_after_buy,
           CASE WHEN f.sell_amount IS NOT NULL
                THEN GREATEST(0.0, {notional_d} - f.buy_amount - f.buy_fee) + f.sell_amount - f.sell_fee
                ELSE NULL END AS cash_final
    FROM fees f
),
returns AS (
    SELECT c.*,
           CASE WHEN c.cash_final IS NOT NULL THEN c.cash_final / {notional_d} - 1.0 ELSE NULL END AS net_return,
           CASE WHEN c.sim_ok THEN c.exit_close / c.entry_open - 1.0 ELSE NULL END AS gross_return
    FROM cash c
),
with_bm AS (
    SELECT r.*,
           bme.open AS bm_entry_open,
           bmx.close AS bm_exit_close,
           CASE WHEN bme.code IS NOT NULL AND bmx.code IS NOT NULL THEN TRUE ELSE FALSE END AS bm_bars_present,
           CASE
             WHEN bme.code IS NOT NULL AND bmx.code IS NOT NULL
              AND bme.open IS NOT NULL AND isfinite(bme.open) AND bme.open > 0
              AND bmx.close IS NOT NULL AND isfinite(bmx.close) AND bmx.close > 0
             THEN TRUE ELSE FALSE
           END AS bm_price_ok
    FROM returns r
    LEFT JOIN bars_adjusted bme ON bme.code = '{benchmark_literal}' AND bme.date = r.entry_date
    LEFT JOIN bars_adjusted bmx ON bmx.code = '{benchmark_literal}' AND bmx.date = r.exit_date
),
bm_lots AS (
    SELECT b.*,
           CASE
             WHEN b.sim_ok AND b.bm_bars_present AND b.bm_price_ok
             THEN CAST(
                    CAST(CAST(b.bm_entry_open AS VARCHAR) AS DECIMAL(38,14)) * (1 + {slip_dec})
                    AS DECIMAL(38,14)
                  ) * {lot_dec}
             ELSE NULL
           END AS bm_lot_cost_dec
    FROM with_bm b
),
bm_lots2 AS (
    SELECT b.*,
           CASE
             WHEN b.bm_lot_cost_dec IS NOT NULL
             THEN GREATEST(
                    0,
                    LEAST(
                      FLOOR(({capital_dec} - {min_comm_dec}) / b.bm_lot_cost_dec),
                      FLOOR({capital_dec} / CAST(b.bm_lot_cost_dec * (1 + {rate_dec}) AS DECIMAL(38,14)))
                    )
                  )
             ELSE NULL
           END AS bm_lots
    FROM bm_lots b
),
bm_sized AS (
    SELECT b.*,
           CASE WHEN b.bm_lots IS NOT NULL AND b.bm_lots >= 1
                THEN CAST(b.bm_lots AS BIGINT) * {lot_d} ELSE NULL END AS bm_shares
    FROM bm_lots2 b
),
bm_cash AS (
    SELECT b.*,
           CASE WHEN b.bm_shares IS NOT NULL
                THEN b.bm_shares * (b.bm_entry_open * (1.0 + {slip_d})) ELSE NULL END AS bm_buy_amount,
           CASE WHEN b.bm_shares IS NOT NULL
                THEN b.bm_shares * (b.bm_exit_close * (1.0 - {slip_d})) ELSE NULL END AS bm_sell_amount
    FROM bm_sized b
),
bm_fees AS (
    SELECT b.*,
           CASE WHEN b.bm_buy_amount IS NOT NULL
                THEN GREATEST({min_comm_d}, b.bm_buy_amount * {rate_d}) ELSE NULL END AS bm_buy_fee,
           CASE WHEN b.bm_sell_amount IS NOT NULL
                THEN GREATEST({min_comm_d}, b.bm_sell_amount * {rate_d}) + b.bm_sell_amount * {stamp_d}
                ELSE NULL END AS bm_sell_fee
    FROM bm_cash b
),
bm_final AS (
    SELECT b.*,
           CASE WHEN b.bm_sell_amount IS NOT NULL
                THEN GREATEST(0.0, {notional_d} - b.bm_buy_amount - b.bm_buy_fee) + b.bm_sell_amount - b.bm_sell_fee
                ELSE NULL END AS bm_cash_final
    FROM bm_fees b
),
bm_net AS (
    SELECT b.*,
           CASE WHEN b.bm_cash_final IS NOT NULL THEN b.bm_cash_final / {notional_d} - 1.0 ELSE NULL END AS benchmark_net_return
    FROM bm_final b
),
statused AS (
    SELECT b.*,
           CASE
             WHEN NOT b.in_window THEN 'pending'
             WHEN NOT b.bars_present THEN 'missing_price'
             WHEN NOT b.sim_ok THEN 'unfillable'
             WHEN b.benchmark_net_return IS NOT NULL THEN 'matured'
             ELSE 'missing_benchmark'
           END AS status
    FROM bm_net b
),
certified AS (
    SELECT s.* FROM statused s
),
event_days AS (
    SELECT c.event_id, c.code, c.entry_open, cal.idx, cal.date
    FROM certified c
    JOIN cal ON cal.idx BETWEEN c.entry_idx AND c.exit_idx
    WHERE c.sim_ok
),
event_bars AS (
    SELECT ed.event_id, ed.idx, ed.entry_open, b.close AS close,
           CASE WHEN b.code IS NOT NULL AND b.close IS NOT NULL
                 AND isfinite(b.close) AND b.close > 0 THEN TRUE ELSE FALSE END AS valid
    FROM event_days ed
    LEFT JOIN bars_adjusted b ON b.code = ed.code AND b.date = ed.date
),
event_peak AS (
    SELECT *,
           GREATEST(
             entry_open,
             COALESCE(
               MAX(CASE WHEN valid THEN close ELSE NULL END) OVER (
                 PARTITION BY event_id ORDER BY idx
                 ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
               ),
               entry_open
             )
           ) AS peak
    FROM event_bars
),
event_mdd AS (
    SELECT event_id,
           MAX(CASE WHEN valid THEN (peak - close) / peak ELSE NULL END) AS mdd
    FROM event_peak
    GROUP BY event_id
),
bm_days AS (
    SELECT c.event_id, c.bm_entry_open, cal.idx, cal.date
    FROM certified c
    JOIN cal ON cal.idx BETWEEN c.entry_idx AND c.exit_idx
    WHERE c.status = 'matured'
),
bm_bars AS (
    SELECT bd.event_id, bd.idx, bd.bm_entry_open, b.close AS close,
           CASE WHEN b.code IS NOT NULL AND b.close IS NOT NULL
                 AND isfinite(b.close) AND b.close > 0 THEN TRUE ELSE FALSE END AS valid
    FROM bm_days bd
    LEFT JOIN bars_adjusted b ON b.code = '{benchmark_literal}' AND b.date = bd.date
),
bm_peak AS (
    SELECT *,
           GREATEST(
             bm_entry_open,
             COALESCE(
               MAX(CASE WHEN valid THEN close ELSE NULL END) OVER (
                 PARTITION BY event_id ORDER BY idx
                 ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
               ),
               bm_entry_open
             )
           ) AS peak
    FROM bm_bars
),
bm_mdd AS (
    SELECT event_id,
           MAX(CASE WHEN valid THEN (peak - close) / peak ELSE NULL END) AS benchmark_mdd
    FROM bm_peak
    GROUP BY event_id
),
final AS (
    SELECT s.*,
           CASE WHEN s.status IN ('matured', 'missing_benchmark') THEN s.sim_ok ELSE FALSE END AS ledger_ok,
           CASE WHEN s.status IN ('matured', 'missing_benchmark')
                THEN s.shares ELSE NULL END AS out_shares
    FROM certified s
)
SELECT
    {int(horizon)} AS horizon,
    '{cost_literal}' AS cost_model,
    f.code,
    f.data_date,
    f.decision_date,
    f.status,
    CASE WHEN f.status = 'pending' THEN NULL ELSE f.entry_date END AS entry_date,
    CASE WHEN f.status = 'pending' THEN NULL ELSE f.exit_date END AS exit_date,
    CASE WHEN f.status IN ('pending', 'missing_price') THEN NULL ELSE f.entry_open END AS entry_price,
    CASE WHEN f.status IN ('pending', 'missing_price') THEN NULL ELSE f.exit_close END AS exit_price,
    CASE WHEN f.ledger_ok THEN f.entry_fill ELSE NULL END AS buy_price,
    CASE WHEN f.ledger_ok THEN f.out_shares ELSE NULL END AS shares,
    CASE WHEN f.ledger_ok THEN f.buy_amount ELSE NULL END AS buy_amount,
    CASE WHEN f.ledger_ok THEN f.buy_fee ELSE NULL END AS buy_fee,
    CASE WHEN f.ledger_ok THEN f.cash_after_buy ELSE NULL END AS cash_after_buy,
    CASE WHEN f.ledger_ok THEN f.exit_sell_price ELSE NULL END AS sell_price,
    CASE WHEN f.ledger_ok THEN f.sell_amount ELSE NULL END AS sell_amount,
    CASE WHEN f.ledger_ok THEN f.sell_fee ELSE NULL END AS sell_fee,
    CASE WHEN f.ledger_ok THEN f.cash_final ELSE NULL END AS cash_final,
    CASE WHEN f.ledger_ok THEN f.gross_return ELSE NULL END AS gross_return,
    CASE WHEN f.ledger_ok THEN f.net_return ELSE NULL END AS net_return,
    CASE WHEN f.status = 'matured' THEN f.benchmark_net_return ELSE NULL END AS benchmark_net_return,
    CASE WHEN f.status = 'matured' AND f.net_return IS NOT NULL AND f.benchmark_net_return IS NOT NULL
         THEN f.net_return - f.benchmark_net_return ELSE NULL END AS excess_return,
    CASE WHEN f.ledger_ok THEN em.mdd ELSE NULL END AS mdd,
    CASE WHEN f.status = 'matured' THEN bm.benchmark_mdd ELSE NULL END AS benchmark_mdd
FROM final f
LEFT JOIN event_mdd em ON em.event_id = f.event_id
LEFT JOIN bm_mdd bm ON bm.event_id = f.event_id
ORDER BY horizon, cost_model, f.code, f.data_date
"""


def run_phase3_sql(dataset: FrozenDataset | Any) -> dict[str, Any]:
    handle = as_dataset(dataset)
    window_start, window_end = (value.isoformat() for value in manifest_window(handle))
    output_rows: list[dict[str, Any]] = []
    query_hashes: dict[str, str] = {}
    with handle.connect() as connection:
        connection.execute("SET threads=1")
        for horizon in PHASE3_HORIZONS:
            for cost_name, cost in COST_MODELS.items():
                sql = _phase3_sql(
                    horizon=horizon,
                    cost_name=cost_name,
                    cost=cost,
                    window_start=window_start,
                    window_end=window_end,
                )
                query_hashes[f"{horizon}.{cost_name}"] = hashlib.sha256(sql.encode("utf-8")).hexdigest()
                cursor = connection.execute(sql)
                columns = [description[0] for description in cursor.description]
                for raw in cursor.fetchall():
                    record = dict(zip(columns, raw, strict=True))
                    for field in ("data_date", "decision_date", "entry_date", "exit_date"):
                        value = record.get(field)
                        record[field] = (
                            value.isoformat() if value is not None and hasattr(value, "isoformat") else value
                        )
                    for field in (
                        "entry_price",
                        "exit_price",
                        "buy_price",
                        "buy_amount",
                        "buy_fee",
                        "cash_after_buy",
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
                    record["horizon"] = int(record["horizon"])
                    output_rows.append(record)
    output_rows.sort(key=lambda row: (row["horizon"], row["cost_model"], row["code"], row["data_date"]))
    return {
        "name": "duckdb_sql_phase3",
        "implementation": "qp.research.validation.sql_phase3 DuckDB SQL CTE engine",
        "version": {"duckdb": duckdb.__version__, "query_sha256": query_hashes},
        "rows": output_rows,
        "counts": {"rows": len(output_rows)},
    }
