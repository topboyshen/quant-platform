"""Independent DuckDB SQL engine for C13 rotation reconciliation."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

import duckdb

from qp.research.freeze import FrozenDataset

from .common import SQLExecutor, ValidationEngineError, ValidationInputError, as_dataset
from .parameters import (
    BENCHMARK_CODE,
    C13_PARAMETERS,
)


def _double(value: float) -> str:
    return repr(float(value))


def _date_literal(value: Any) -> str:
    return f"DATE '{value}'"


def _mode_literal(mode: str) -> str:
    return "'" + str(mode).replace("'", "''") + "'"


def _required_row(connection: SQLExecutor, query: str) -> tuple[Any, ...]:
    row = connection.execute(query).fetchone()
    if row is None:
        raise ValidationEngineError("C13 query returned no row for a required result")
    return row


def _create_setup(connection: SQLExecutor, parameters: Mapping[str, Any], window: Mapping[str, Any]) -> dict[str, Any]:
    start = str(window["start"])
    end = str(window["end"])
    history_start = str(parameters.get("history_start", "2013-01-01"))
    bar_start = str(parameters.get("bar_start", "2013-01-01"))
    bar_end = str(parameters.get("bar_end", "2026-12-31"))
    benchmark = str(parameters.get("benchmark_code", BENCHMARK_CODE))
    lookback = int(parameters["lookback"])
    rebalance = int(parameters["rebalance_sessions"])
    top_k = int(parameters["top_k"])
    min_amount = float(parameters["min_amount"])
    if start < "2020-01-02":
        raise ValidationInputError(
            "C13 validation covers the qp-calendar window starting 2020-01-02 or later",
        )
    connection.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE cal AS
        SELECT date, CAST(ROW_NUMBER() OVER (ORDER BY date) - 1 AS BIGINT) AS cal_idx
        FROM calendar
        WHERE is_open = TRUE AND date >= DATE '{start}' AND date <= DATE '{end}'
        """
    )
    if _required_row(connection, "SELECT COUNT(*) FROM cal")[0] == 0:
        raise ValidationInputError("C13 calendar is empty")
    connection.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE series AS
        SELECT code, date, open, close, volume, amount,
               CAST(ROW_NUMBER() OVER (PARTITION BY code ORDER BY date) - 1 AS BIGINT) AS j,
               CAST(
                 SUM(CASE WHEN close IS NOT NULL AND isfinite(close) AND close > 0 THEN 1 ELSE 0 END)
                 OVER (PARTITION BY code ORDER BY date ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
                 - 1 AS BIGINT
               ) AS valid_rn,
               CASE WHEN close IS NOT NULL AND isfinite(close) AND close > 0 THEN TRUE ELSE FALSE END AS close_valid
        FROM (
            SELECT b.code, b.date, b.open, b.close,
                   COALESCE(b.raw_volume, 0.0) AS volume,
                   COALESCE(b.raw_amount, 0.0) AS amount
            FROM bars_adjusted b
            JOIN (SELECT DISTINCT code FROM instruments) i ON i.code = b.code
            WHERE b.date >= DATE '{bar_start}' AND b.date <= DATE '{bar_end}'
              AND b.open IS NOT NULL AND isfinite(b.open) AND b.open > 0
        ) filtered
        """
    )
    connection.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE history AS
        SELECT DISTINCT date
        FROM bars_raw
        WHERE code = '{benchmark.replace("'", "''")}'
          AND volume > 0
          AND date >= DATE '{history_start}'
          AND date <= LEAST(DATE '2019-12-31', DATE '{start}' - INTERVAL 1 DAY)
        UNION
        SELECT date
        FROM calendar
        WHERE is_open = TRUE
          AND date >= DATE '2020-01-02'
          AND date <= DATE '{start}' - INTERVAL 1 DAY
        """
    )
    connection.execute(
        """
        CREATE OR REPLACE TEMP TABLE sessions AS
        SELECT date, CAST(ROW_NUMBER() OVER (ORDER BY date) - 1 AS BIGINT) AS session_idx
        FROM (
            SELECT date FROM history
            UNION
            SELECT date FROM cal
        ) all_sessions
        """
    )
    first_idx = _required_row(
        connection,
        "SELECT MIN(session_idx) FROM sessions WHERE date IN (SELECT date FROM cal)",
    )[0]
    if first_idx is None or int(first_idx) == 0:
        raise ValidationInputError("missing session before first C13 execution")
    connection.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE plan AS
        WITH execs AS (
            SELECT date AS execute_date, cal_idx AS exec_cal_idx
            FROM cal
            WHERE cal_idx % {rebalance} = 0
        )
        SELECT e.execute_date, e.exec_cal_idx,
               CAST({int(first_idx)} + e.exec_cal_idx - 1 AS BIGINT) AS signal_session_idx,
               s.date AS signal_date
        FROM execs e
        LEFT JOIN sessions s ON s.session_idx = {int(first_idx)} + e.exec_cal_idx - 1
        ORDER BY e.exec_cal_idx
        """
    )
    missing_signal = _required_row(connection, "SELECT COUNT(*) FROM plan WHERE signal_date IS NULL")[0]
    if missing_signal:
        raise ValidationInputError("plan has execution days without a signal session")
    connection.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE pool_broad AS
        WITH signal_rows AS (
            SELECT p.signal_date, s.code, s.j, s.valid_rn
            FROM plan p
            JOIN series s ON s.date = p.signal_date
            WHERE s.close_valid AND s.j >= 19 AND s.valid_rn >= 19
        ),
        amounts AS (
            SELECT sr.signal_date, sr.code, AVG(s.amount) AS amount_avg, COUNT(*) AS n_rows
            FROM signal_rows sr
            JOIN series s
              ON s.code = sr.code
             AND s.close_valid
             AND s.valid_rn BETWEEN sr.valid_rn - 19 AND sr.valid_rn
            GROUP BY sr.signal_date, sr.code
        )
        SELECT signal_date, code, amount_avg
        FROM amounts
        WHERE n_rows = 20 AND isfinite(amount_avg) AND amount_avg >= {_double(min_amount)}
        """
    )
    connection.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE pool_ranked AS
        WITH expected AS (
            SELECT p.signal_date, p.signal_session_idx, sess.session_idx, sess.date AS session_date
            FROM plan p
            JOIN sessions sess
              ON sess.session_idx BETWEEN p.signal_session_idx - {lookback} AND p.signal_session_idx
            WHERE p.signal_session_idx >= {lookback}
        ),
        expected_info AS (
            SELECT signal_date, COUNT(*) AS n_expected,
                   MIN(session_date) AS start_date, MAX(session_date) AS end_date
            FROM expected GROUP BY signal_date
        ),
        present AS (
            SELECT ei.signal_date, pb.code,
                   COUNT(s.date) AS present_rows,
                   COUNT(*) FILTER (WHERE s.close_valid) AS present_valid
            FROM expected_info ei
            JOIN pool_broad pb ON pb.signal_date = ei.signal_date
            JOIN expected e ON e.signal_date = ei.signal_date
            LEFT JOIN series s ON s.code = pb.code AND s.date = e.session_date
            WHERE ei.n_expected = {lookback + 1}
            GROUP BY ei.signal_date, pb.code
        ),
        interval_stats AS (
            SELECT ei.signal_date, pb.code, COUNT(s.date) AS total_rows
            FROM expected_info ei
            JOIN pool_broad pb ON pb.signal_date = ei.signal_date
            JOIN series s ON s.code = pb.code AND s.date BETWEEN ei.start_date AND ei.end_date
            WHERE ei.n_expected = {lookback + 1}
            GROUP BY ei.signal_date, pb.code
        ),
        ranked_raw AS (
            SELECT ei.signal_date, pb.code,
                   ss.close / st.close - 1.0 AS score
            FROM expected_info ei
            JOIN pool_broad pb ON pb.signal_date = ei.signal_date
            JOIN present pr ON pr.signal_date = pb.signal_date AND pr.code = pb.code
            JOIN interval_stats ist ON ist.signal_date = pb.signal_date AND ist.code = pb.code
            JOIN series st ON st.code = pb.code AND st.date = ei.start_date
            JOIN series ss ON ss.code = pb.code AND ss.date = ei.end_date
            WHERE ei.n_expected = {lookback + 1}
              AND pr.present_rows = {lookback + 1}
              AND pr.present_valid = {lookback + 1}
              AND ist.total_rows = {lookback + 1}
              AND st.close_valid AND ss.close_valid
        )
        SELECT signal_date, code, score,
               CAST(ROW_NUMBER() OVER (PARTITION BY signal_date ORDER BY score DESC, code DESC) AS BIGINT) AS rank
        FROM ranked_raw
        """
    )
    connection.execute(
        """
        CREATE OR REPLACE TEMP TABLE signal_counts AS
        SELECT p.signal_date,
               (SELECT COUNT(*) FROM pool_ranked r WHERE r.signal_date = p.signal_date) AS n_ranked,
               (SELECT COUNT(*) FROM pool_broad b WHERE b.signal_date = p.signal_date) AS n_broad
        FROM plan p
        """
    )
    short = connection.execute(
        f"SELECT signal_date FROM signal_counts WHERE n_ranked < {top_k} ORDER BY signal_date LIMIT 1"
    ).fetchone()
    if short:
        raise ValidationEngineError(f"{short[0]}: fewer than {top_k} eligible ETFs in C13 ranked pool")
    connection.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE mode_targets AS
        SELECT 'c13'::VARCHAR AS portfolio, p.execute_date, p.signal_date, r.code,
               CAST(1.0 / {top_k} AS DOUBLE) AS weight
        FROM plan p JOIN pool_ranked r ON r.signal_date = p.signal_date AND r.rank <= {top_k}
        UNION ALL
        SELECT 'ew_same_pool_20d'::VARCHAR, p.execute_date, p.signal_date, r.code,
               CAST(1.0 / c.n_ranked AS DOUBLE)
        FROM plan p
        JOIN pool_ranked r ON r.signal_date = p.signal_date
        JOIN signal_counts c ON c.signal_date = p.signal_date
        UNION ALL
        SELECT 'ew_broad_20d'::VARCHAR, p.execute_date, p.signal_date, b.code,
               CAST(1.0 / c.n_broad AS DOUBLE)
        FROM plan p
        JOIN pool_broad b ON b.signal_date = p.signal_date
        JOIN signal_counts c ON c.signal_date = p.signal_date
        UNION ALL
        SELECT 'benchmark_510300'::VARCHAR, p.execute_date, p.signal_date, '{benchmark}',
               CAST(1.0 AS DOUBLE)
        FROM plan p WHERE p.exec_cal_idx = 0
        """
    )
    connection.execute(
        """
        CREATE OR REPLACE TEMP TABLE mode_eligible AS
        SELECT DISTINCT 'c13'::VARCHAR AS portfolio, p.execute_date, r.code
        FROM plan p JOIN pool_ranked r ON r.signal_date = p.signal_date
        UNION ALL
        SELECT DISTINCT 'ew_same_pool_20d'::VARCHAR, p.execute_date, r.code
        FROM plan p JOIN pool_ranked r ON r.signal_date = p.signal_date
        UNION ALL
        SELECT DISTINCT 'ew_broad_20d'::VARCHAR, p.execute_date, b.code
        FROM plan p JOIN pool_broad b ON b.signal_date = p.signal_date
        UNION ALL
        SELECT 'benchmark_510300'::VARCHAR, p.execute_date, '510300'
        FROM plan p WHERE p.exec_cal_idx = 0
        """
    )
    connection.execute(
        """
        CREATE OR REPLACE TEMP TABLE mode_steps (
            portfolio VARCHAR, signal_date DATE, execute_date DATE,
            value_open DOUBLE, traded DOUBLE, turnover DOUBLE,
            cash_after DOUBLE, nav_close DOUBLE
        )
        """
    )
    connection.execute(
        """
        CREATE OR REPLACE TEMP TABLE nav_rows (
            portfolio VARCHAR, seq BIGINT, date DATE, nav DOUBLE,
            exposure DOUBLE, positions BIGINT, is_initial BOOLEAN
        )
        """
    )
    return {
        "start": start,
        "end": end,
        "rebalance": rebalance,
        "lookback": lookback,
        "top_k": top_k,
        "benchmark": benchmark,
    }


def _create_trade_bars(connection: SQLExecutor, mode: str, day: str) -> None:
    connection.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE trade_bars AS
        WITH day_targets AS (
            SELECT code, weight FROM mode_targets
            WHERE portfolio = {_mode_literal(mode)} AND execute_date = {_date_literal(day)}
        ),
        needed AS (
            SELECT code FROM state_shares
            UNION
            SELECT code FROM day_targets
        )
        SELECT n.code,
               CASE WHEN s.code IS NOT NULL THEN TRUE ELSE FALSE END AS bar_present,
               s.open AS open_price,
               s.close AS close_price,
               s.volume AS volume,
               dt.weight AS target_weight,
               CASE
                 WHEN s.code IS NOT NULL AND s.volume IS NOT NULL
                  AND isfinite(s.volume) AND s.volume > 0
                 THEN TRUE ELSE FALSE
               END AS tradable
        FROM needed n
        LEFT JOIN series s ON s.code = n.code AND s.date = {_date_literal(day)}
        LEFT JOIN day_targets dt ON dt.code = n.code
        """
    )
    connection.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE trade_mark_open AS
        SELECT sh.code, sh.qty,
               CASE
                 WHEN tb.bar_present THEN tb.open_price
                 ELSE (
                     SELECT s2.close FROM series s2
                     WHERE s2.code = sh.code AND s2.date < {_date_literal(day)}
                     ORDER BY s2.date DESC LIMIT 1
                 )
               END AS mark_price
        FROM state_shares sh
        JOIN trade_bars tb ON tb.code = sh.code
        """
    )
    invalid = connection.execute(
        """
        SELECT code FROM trade_mark_open
        WHERE mark_price IS NULL OR NOT isfinite(mark_price) OR mark_price <= 0
        ORDER BY code LIMIT 5
        """
    ).fetchall()
    if invalid:
        raise ValidationEngineError(f"{invalid[0][0]} {day}: invalid open for held position")
    connection.execute(
        """
        CREATE OR REPLACE TEMP TABLE trade_context AS
        SELECT (SELECT cash FROM state_cash)
             + COALESCE((SELECT SUM(qty * mark_price) FROM trade_mark_open), 0.0) AS value_open
        """
    )


def _create_trade_fills(
    connection: SQLExecutor,
    parameters: Mapping[str, Any],
) -> None:
    rate = float(parameters["commission"])
    min_commission = float(parameters["min_commission"])
    slippage = float(parameters["slippage"])
    lot = int(parameters["lot"])
    connection.execute(
        f"""
        CREATE OR REPLACE TEMP MACRO c13_buy_qty(open_price, cash, diff) AS
        LEAST(
            diff,
            CAST(FLOOR(GREATEST(0.0, cash - {_double(min_commission)})
                       / (open_price * (1.0 + {_double(slippage)})
                          * (1.0 + {_double(rate)})) / {float(lot)}) AS BIGINT) * {int(lot)}
        )
        """
    )
    connection.execute(
        f"""
        CREATE OR REPLACE TEMP MACRO c13_desired_qty(budget, weight, open_price) AS
        CAST(FLOOR(budget * weight / (open_price * (1.0 + {_double(slippage)})) / {float(lot)}) AS BIGINT) * {int(lot)}
        """
    )
    rate_d = _double(rate)
    min_comm_d = _double(min_commission)
    slip_d = _double(slippage)
    connection.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE trade_fills AS
        WITH RECURSIVE
        ordered AS (
            SELECT tb.code,
                   COALESCE(sh.qty, 0)::BIGINT AS current_qty,
                   CASE
                     WHEN tb.tradable AND tb.target_weight IS NOT NULL
                     THEN c13_desired_qty(
                        (SELECT value_open * (1.0 - 2.0 * ({rate_d} + {slip_d})) FROM trade_context),
                        tb.target_weight, tb.open_price)
                     ELSE 0::BIGINT
                   END AS desired_qty
            FROM trade_bars tb
            LEFT JOIN state_shares sh ON sh.code = tb.code
            WHERE tb.tradable
        ),
        candidates AS (
            SELECT o.code, o.current_qty, o.desired_qty,
                   (o.desired_qty - o.current_qty) AS diff,
                   CASE WHEN o.desired_qty < o.current_qty THEN 0 ELSE 1 END AS side_rank,
                   CASE WHEN o.desired_qty < o.current_qty THEN 'sell' ELSE 'buy' END AS side,
                   tb.open_price
            FROM ordered o
            JOIN trade_bars tb ON tb.code = o.code
            WHERE o.desired_qty <> o.current_qty
        ),
        numbered AS (
            SELECT *, CAST(ROW_NUMBER() OVER (ORDER BY side_rank, code) AS BIGINT) AS seq
            FROM candidates
        ),
        base_input AS (
            SELECT n.seq, n.code, n.side, n.diff, n.current_qty, n.desired_qty, n.open_price,
                   CAST((SELECT cash FROM state_cash) AS DOUBLE) AS cash_before,
                   CASE WHEN n.side = 'sell' THEN n.open_price * (1.0 - {slip_d})
                        ELSE n.open_price * (1.0 + {slip_d}) END AS price
            FROM numbered n WHERE n.seq = 1
        ),
        base AS (
            SELECT x.seq, x.code, x.side, x.diff, x.current_qty, x.desired_qty,
                   x.open_price, x.price, x.cash_before, y.qty,
                   CASE WHEN y.qty > 0 THEN TRUE ELSE FALSE END AS executed,
                   CASE WHEN y.qty > 0 THEN y.qty * x.price ELSE 0.0 END AS amount,
                   CASE WHEN y.qty > 0
                        THEN GREATEST(y.qty * x.price * {rate_d}, {min_comm_d}) ELSE 0.0 END AS fee,
                   CASE WHEN y.qty > 0
                        THEN round_even(CAST(
                            CASE WHEN x.side = 'sell'
                                 THEN x.cash_before + y.qty * x.price
                                      - GREATEST(y.qty * x.price * {rate_d}, {min_comm_d})
                                 ELSE x.cash_before - y.qty * x.price
                                      - GREATEST(y.qty * x.price * {rate_d}, {min_comm_d})
                            END AS DOUBLE), 4)
                        ELSE x.cash_before END AS cash_after
            FROM base_input x
            CROSS JOIN LATERAL (
                SELECT CASE WHEN x.side = 'sell' THEN -x.diff
                            ELSE c13_buy_qty(x.open_price, x.cash_before, x.diff) END AS qty
            ) y
        ),
        steps AS (
            SELECT * FROM base
            UNION ALL
            SELECT x.seq, x.code, x.side, x.diff, x.current_qty, x.desired_qty,
                   x.open_price, x.price, x.cash_before, y.qty,
                   CASE WHEN y.qty > 0 THEN TRUE ELSE FALSE END,
                   CASE WHEN y.qty > 0 THEN y.qty * x.price ELSE 0.0 END,
                   CASE WHEN y.qty > 0
                        THEN GREATEST(y.qty * x.price * {rate_d}, {min_comm_d}) ELSE 0.0 END,
                   CASE WHEN y.qty > 0
                        THEN round_even(CAST(
                            CASE WHEN x.side = 'sell'
                                 THEN x.cash_before + y.qty * x.price
                                      - GREATEST(y.qty * x.price * {rate_d}, {min_comm_d})
                                 ELSE x.cash_before - y.qty * x.price
                                      - GREATEST(y.qty * x.price * {rate_d}, {min_comm_d})
                            END AS DOUBLE), 4)
                        ELSE x.cash_before END
            FROM (
                SELECT n.seq, n.code, n.side, n.diff, n.current_qty, n.desired_qty,
                       n.open_price,
                       CASE WHEN n.side = 'sell' THEN n.open_price * (1.0 - {slip_d})
                            ELSE n.open_price * (1.0 + {slip_d}) END AS price,
                       CAST(p.cash_after AS DOUBLE) AS cash_before
                FROM steps p
                JOIN numbered n ON n.seq = p.seq + 1
            ) x
            CROSS JOIN LATERAL (
                SELECT CASE WHEN x.side = 'sell' THEN -x.diff
                            ELSE c13_buy_qty(x.open_price, x.cash_before, x.diff) END AS qty
            ) y
        )
        SELECT seq, code, side, current_qty, desired_qty, qty, price,
               CAST(amount AS DOUBLE) AS amount, CAST(fee AS DOUBLE) AS fee,
               CAST(cash_before AS DOUBLE) AS cash_before,
               CAST(cash_after AS DOUBLE) AS cash_after, executed
        FROM steps ORDER BY seq
        """
    )
    connection.execute(
        """
        CREATE OR REPLACE TEMP TABLE trade_meta AS
        SELECT tc.value_open,
               COALESCE((SELECT SUM(amount) FROM trade_fills WHERE executed), 0.0) AS traded,
               CASE WHEN tc.value_open > 0
                    THEN COALESCE((SELECT SUM(amount) FROM trade_fills WHERE executed), 0.0) / tc.value_open
                    ELSE NULL END AS turnover,
               COALESCE(
                 (SELECT cash_after FROM trade_fills ORDER BY seq DESC LIMIT 1),
                 (SELECT cash FROM state_cash)
               ) AS cash_after
        FROM trade_context tc
        """
    )


def _update_state_and_nav(
    connection: SQLExecutor,
    mode: str,
    day: str,
    signal_date: str,
    segment_start_idx: int,
    segment_end_idx: int,
) -> None:
    connection.execute(
        f"""
        INSERT INTO mode_steps(portfolio, signal_date, execute_date, value_open, traded, turnover, cash_after)
        SELECT {_mode_literal(mode)}, {_date_literal(signal_date)}, {_date_literal(day)},
               value_open, traded, turnover, cash_after
        FROM trade_meta
        """
    )
    connection.execute(
        """
        CREATE OR REPLACE TEMP TABLE state_shares AS
        WITH changes AS (
            SELECT code,
                   SUM(CASE WHEN side = 'buy' THEN qty ELSE -qty END) AS delta
            FROM trade_fills
            WHERE executed
            GROUP BY code
        ),
        combined AS (
            SELECT sh.code, sh.qty + COALESCE(c.delta, 0) AS qty
            FROM state_shares sh
            LEFT JOIN changes c ON c.code = sh.code
            UNION ALL
            SELECT c.code, c.delta AS qty
            FROM changes c
            LEFT JOIN state_shares sh ON sh.code = c.code
            WHERE sh.code IS NULL
        )
        SELECT code, CAST(qty AS BIGINT) AS qty FROM combined WHERE qty > 0
        """
    )
    connection.execute(
        "CREATE OR REPLACE TEMP TABLE state_cash AS SELECT CAST(cash_after AS DOUBLE) AS cash FROM trade_meta"
    )
    connection.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE nav_marks AS
        WITH days AS (
            SELECT date, cal_idx FROM cal
            WHERE cal_idx BETWEEN {int(segment_start_idx)} AND {int(segment_end_idx) - 1}
        ),
        held AS (SELECT code, qty FROM state_shares)
        SELECT d.cal_idx, d.date, h.code, h.qty,
               CASE
                 WHEN EXISTS (SELECT 1 FROM series s WHERE s.code = h.code AND s.date = d.date)
                 THEN (SELECT s.close FROM series s WHERE s.code = h.code AND s.date = d.date LIMIT 1)
                 ELSE (
                     SELECT s.close FROM series s
                     WHERE s.code = h.code AND s.date < d.date
                     ORDER BY s.date DESC LIMIT 1
                 )
               END AS price
        FROM days d CROSS JOIN held h
        """
    )
    invalid = connection.execute(
        """
        SELECT code, date FROM nav_marks
        WHERE price IS NULL OR NOT isfinite(price) OR price <= 0
        ORDER BY date, code LIMIT 5
        """
    ).fetchall()
    if invalid:
        code, day_value = invalid[0]
        raise ValidationEngineError(f"{code} {day_value.isoformat()}: invalid close for held position")
    connection.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE nav_segment AS
        WITH days AS (
            SELECT date, cal_idx FROM cal
            WHERE cal_idx BETWEEN {int(segment_start_idx)} AND {int(segment_end_idx) - 1}
        ),
        agg AS (
            SELECT d.cal_idx, d.date,
                   COALESCE(SUM(m.qty * m.price), 0.0) AS invested,
                   COUNT(m.code) AS positions
            FROM days d
            LEFT JOIN nav_marks m ON m.cal_idx = d.cal_idx
            GROUP BY d.cal_idx, d.date
        )
        SELECT cal_idx, date,
               CAST((SELECT cash FROM state_cash) AS DOUBLE) AS cash,
               CAST(invested AS DOUBLE) AS invested,
               CAST(positions AS BIGINT) AS positions,
               CAST((SELECT cash FROM state_cash) + invested AS DOUBLE) AS nav,
               CASE WHEN (SELECT cash FROM state_cash) + invested > 0
                    THEN invested / ((SELECT cash FROM state_cash) + invested)
                    ELSE 0.0 END AS exposure
        FROM agg
        """
    )
    connection.execute(
        f"""
        INSERT INTO nav_rows
        SELECT {_mode_literal(mode)} AS portfolio,
               (SELECT COALESCE(MAX(seq), 0) FROM nav_rows WHERE portfolio = {_mode_literal(mode)})
                 + CAST(ROW_NUMBER() OVER (ORDER BY cal_idx) AS BIGINT) AS seq,
               date, nav, exposure, positions, FALSE AS is_initial
        FROM nav_segment
        ORDER BY cal_idx
        """
    )


def _summary_sql(mode: str, *, available: bool, calendar_years: list[int], windows_param: Mapping[str, Any]) -> str:
    # All numeric summary formulas are evaluated in DuckDB SQL.
    mode_lit = _mode_literal(mode)
    return f"""
    WITH ordered AS (
        SELECT seq, date, nav, exposure, positions, is_initial
        FROM nav_rows
        WHERE portfolio = {mode_lit}
        ORDER BY seq
    ),
    initial AS (SELECT nav AS initial_nav, date AS first_date FROM ordered WHERE is_initial),
    final AS (SELECT nav AS final_nav, date AS last_date FROM ordered ORDER BY seq DESC LIMIT 1),
    basics AS (
        SELECT (SELECT initial_nav FROM initial) AS initial_nav,
               (SELECT final_nav FROM final) AS final_nav,
               (SELECT first_date FROM initial) AS first_date,
               (SELECT last_date FROM final) AS last_date,
               COUNT(*) AS nav_count,
               MIN(nav) AS nav_min,
               MAX(nav) AS nav_max
        FROM ordered
    ),
    returns AS (
        SELECT nav / LAG(nav) OVER (ORDER BY seq) - 1.0 AS r
        FROM ordered
    ),
    ret_stats AS (
        SELECT COUNT(*) AS n_returns, AVG(r) AS mean_ret,
               CASE WHEN COUNT(*) > 1 THEN STDDEV_POP(r) * SQRT(252.0) ELSE NULL END AS vol
        FROM returns WHERE r IS NOT NULL
    ),
    drawdown_rows AS (
        SELECT 1.0 - nav / MAX(nav) OVER (
                   ORDER BY seq ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
               ) AS dd
        FROM ordered
    ),
    drawdown AS (
        SELECT MAX(dd) AS max_drawdown
        FROM drawdown_rows
    ),
    year_rows AS (
        SELECT CAST(EXTRACT(year FROM date) AS INTEGER) AS year,
               ARG_MAX(nav, seq) AS end_nav
        FROM ordered
        WHERE CAST(EXTRACT(year FROM date) AS INTEGER) IN (
            SELECT DISTINCT CAST(EXTRACT(year FROM date) AS INTEGER)
            FROM ordered WHERE NOT is_initial
        )
        GROUP BY 1
    ),
    year_returns AS (
        SELECT year, end_nav / COALESCE(
                   LAG(end_nav) OVER (ORDER BY year),
                   (SELECT initial_nav FROM initial)
               ) - 1.0 AS yearly_return,
               end_nav
        FROM year_rows
    ),
    rolling_base AS (
        SELECT seq, date, nav,
               LAG(date) OVER (ORDER BY seq) AS prev_date
        FROM ordered
    ),
    rolling_targets AS (
        SELECT seq, date, nav, prev_date,
               CASE
                 WHEN EXTRACT(month FROM date) = 2 AND EXTRACT(day FROM date) = 29
                 THEN make_date(CAST(EXTRACT(year FROM date) AS INTEGER) + 3, 2, 28)
                 ELSE date + INTERVAL 3 YEAR
               END AS target_date
        FROM rolling_base
    ),
    rolling_samples AS (
        SELECT POWER(
                   (SELECT j.nav FROM ordered j WHERE j.date >= rt.target_date ORDER BY j.date LIMIT 1)
                   / rt.nav,
                   1.0 / 3.0
               ) - 1.0 AS value
        FROM rolling_targets rt
        WHERE {str(bool(available)).upper()}
          AND EXISTS (SELECT 1 FROM ordered j WHERE j.date >= rt.target_date)
          AND (
              rt.seq = 0
              OR EXTRACT(month FROM rt.date) <> EXTRACT(month FROM rt.prev_date)
          )
    ),
    rolling AS (
        SELECT COUNT(*) AS n,
               MIN(value) AS min_value,
               MEDIAN(value) AS median_value,
               MAX(value) AS max_value
        FROM rolling_samples
    ),
    daily_stats AS (
        SELECT AVG(exposure) AS avg_exposure,
               AVG(CAST(positions AS DOUBLE)) AS avg_positions,
               MIN(positions) AS min_positions,
               MAX(positions) AS max_positions
        FROM ordered WHERE NOT is_initial
    ),
    turnover_stats AS (
        SELECT AVG(turnover) AS avg_turnover
        FROM mode_steps
        WHERE portfolio = {mode_lit} AND turnover IS NOT NULL
    ),
    step_count AS (
        SELECT COUNT(*) AS rebalances_count FROM mode_steps WHERE portfolio = {mode_lit}
    )
    SELECT b.initial_nav, b.final_nav, b.nav_count, b.nav_min, b.nav_max,
           CASE WHEN {str(bool(available)).upper()} THEN b.final_nav / b.initial_nav - 1.0 ELSE NULL END AS total_return,
           r.mean_ret, r.vol, r.n_returns,
           d.max_drawdown,
           CASE
             WHEN {str(bool(available)).upper()} AND CAST(DATE_DIFF('day', b.first_date, b.last_date) AS DOUBLE) >= 365.0
             THEN POWER(b.final_nav / b.initial_nav, 365.25 / CAST(DATE_DIFF('day', b.first_date, b.last_date) AS DOUBLE)) - 1.0
             ELSE NULL
           END AS cagr,
           CASE WHEN {str(bool(available)).upper()} AND r.n_returns >= 20 AND r.vol IS NOT NULL AND r.vol <> 0
                THEN r.mean_ret * 252.0 / r.vol ELSE NULL END AS sharpe,
           CASE WHEN {str(bool(available)).upper()} THEN r.mean_ret ELSE NULL END AS _unused_mean,
           d.max_drawdown AS drawdown_value,
           yr.year, yr.yearly_return,
           ro.n AS roll_n, ro.min_value AS roll_min, ro.median_value AS roll_median, ro.max_value AS roll_max,
           ds.avg_exposure, ds.avg_positions, ds.min_positions, ds.max_positions,
           ts.avg_turnover, sc.rebalances_count
    FROM basics b
    CROSS JOIN ret_stats r
    CROSS JOIN drawdown d
    CROSS JOIN rolling ro
    CROSS JOIN daily_stats ds
    CROSS JOIN turnover_stats ts
    CROSS JOIN step_count sc
    CROSS JOIN year_returns yr
    """


def run_c13_sql(
    dataset: FrozenDataset | Any,
    *,
    parameters: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    handle = as_dataset(dataset)
    params = dict(C13_PARAMETERS if parameters is None else C13_PARAMETERS | dict(parameters))
    window = handle.manifest["parameters"]["research_window"]
    if str(window["end"]) > str(params.get("bar_end", "2026-12-31")):
        params = {**params, "bar_end": str(window["end"])}
    output_rows: list[dict[str, Any]] = []
    query_hashes: dict[str, str] = {}
    with handle.connect() as connection:
        connection.execute("SET threads=1")
        setup = _create_setup(connection, params, window)
        modes = tuple(params["portfolio_modes"])
        benchmark_mode = "benchmark_510300"
        for mode in modes:
            connection.execute(f"DELETE FROM mode_steps WHERE portfolio = {_mode_literal(mode)}")
            connection.execute(f"DELETE FROM nav_rows WHERE portfolio = {_mode_literal(mode)}")
            connection.execute(
                f"CREATE OR REPLACE TEMP TABLE state_cash AS SELECT CAST({_double(float(params['initial']))} AS DOUBLE) AS cash"
            )
            connection.execute(
                "CREATE OR REPLACE TEMP TABLE state_shares AS "
                "SELECT CAST(NULL AS VARCHAR) AS code, CAST(NULL AS BIGINT) AS qty WHERE FALSE"
            )
            plan_rows = connection.execute(
                f"""
                SELECT execute_date, signal_date, exec_cal_idx
                FROM plan
                WHERE ({_mode_literal(mode)} <> {_mode_literal(benchmark_mode)}
                       OR exec_cal_idx = 0)
                ORDER BY exec_cal_idx
                """
            ).fetchall()
            if not plan_rows:
                continue
            first_signal = plan_rows[0][1]
            # Initial NAV row uses the first signal date and initial cash (before any trade).
            connection.execute(
                f"""
                INSERT INTO nav_rows
                VALUES ({_mode_literal(mode)}, 0, {_date_literal(first_signal.isoformat())},
                        CAST({_double(float(params["initial"]))} AS DOUBLE), 0.0, 0, TRUE)
                """
            )
            calendar_len = _required_row(connection, "SELECT COUNT(*) FROM cal")[0]
            max_cal_idx = int(calendar_len) - 1
            step_records: list[dict[str, Any]] = []
            for step_index, (execute_date, signal_date, exec_cal_idx) in enumerate(plan_rows):
                day = execute_date.isoformat()
                _create_trade_bars(connection, mode, day)
                _create_trade_fills(connection, params)
                missing = [
                    row[0]
                    for row in connection.execute(
                        "SELECT code FROM trade_bars WHERE NOT tradable ORDER BY code"
                    ).fetchall()
                ]
                fills = [
                    {
                        "code": row[0],
                        "side": row[1],
                        "qty": int(row[2]),
                        "price": float(row[3]),
                        "fee": float(row[4]),
                    }
                    for row in connection.execute(
                        """
                        SELECT code, side, qty,
                               round_even(CAST(price AS DOUBLE), 8) AS price_out,
                               round_even(CAST(fee AS DOUBLE), 4) AS fee_out
                        FROM trade_fills WHERE executed ORDER BY seq
                        """
                    ).fetchall()
                ]
                meta = _required_row(connection, "SELECT value_open, traded, turnover, cash_after FROM trade_meta")
                target_codes = [
                    row[0]
                    for row in connection.execute(
                        f"""
                        SELECT code FROM mode_targets
                        WHERE portfolio = {_mode_literal(mode)}
                          AND execute_date = {_date_literal(day)}
                        ORDER BY code
                        """
                    ).fetchall()
                ]
                eligible_codes = [
                    row[0]
                    for row in connection.execute(
                        f"""
                        SELECT code FROM mode_eligible
                        WHERE portfolio = {_mode_literal(mode)}
                          AND execute_date = {_date_literal(day)}
                        ORDER BY code
                        """
                    ).fetchall()
                ]
                next_exec_idx = (
                    int(plan_rows[step_index + 1][2]) if step_index + 1 < len(plan_rows) else max_cal_idx + 1
                )
                _update_state_and_nav(
                    connection,
                    mode,
                    day,
                    signal_date.isoformat(),
                    int(exec_cal_idx),
                    next_exec_idx,
                )
                shares_after = [
                    [row[0], int(row[1])]
                    for row in connection.execute("SELECT code, qty FROM state_shares ORDER BY code").fetchall()
                ]
                nav_close = _required_row(
                    connection,
                    f"""
                    SELECT nav FROM nav_rows
                    WHERE portfolio = {_mode_literal(mode)}
                      AND NOT is_initial AND date = {_date_literal(day)}
                    LIMIT 1
                    """,
                )[0]
                step_records.append(
                    {
                        "portfolio": mode,
                        "signal_date": signal_date.isoformat(),
                        "execute_date": day,
                        "target": target_codes,
                        "eligible": eligible_codes,
                        "missing": missing,
                        "fills": fills,
                        "traded": float(meta[1]),
                        "value_open": float(meta[0]),
                        "turnover": float(meta[2]) if meta[2] is not None else None,
                        "n_target": len(target_codes),
                        "n_eligible": len(eligible_codes),
                        "cash_after": float(meta[3]),
                        "shares_after": shares_after,
                        "nav_close": float(nav_close),
                    }
                )
            connection.execute(
                f"""
                UPDATE mode_steps
                SET nav_close = (
                    SELECT nav FROM nav_rows n
                    WHERE n.portfolio = mode_steps.portfolio
                      AND NOT n.is_initial AND n.date = mode_steps.execute_date
                    LIMIT 1
                )
                WHERE portfolio = {_mode_literal(mode)}
                """
            )
            # Verify recorded SQL step values agree with fetched step records (same SQL values).
            for record, step_row in zip(
                step_records,
                connection.execute(
                    f"""
                    SELECT signal_date, execute_date, value_open, traded, turnover, cash_after, nav_close
                    FROM mode_steps WHERE portfolio = {_mode_literal(mode)}
                    ORDER BY execute_date
                    """
                ).fetchall(),
                strict=True,
            ):
                if str(step_row[0]) != record["signal_date"] or str(step_row[1]) != record["execute_date"]:
                    raise ValidationEngineError("C13 step metadata mismatch")
                record["traded"] = float(step_row[3])
                record["value_open"] = float(step_row[2])
                record["turnover"] = float(step_row[4]) if step_row[4] is not None else None
                record["cash_after"] = float(step_row[5])
                record["nav_close"] = float(step_row[6])
            output_rows.extend(
                {
                    "record_type": "rebalance",
                    "portfolio": mode,
                    "signal_date": row["signal_date"],
                    "execute_date": row["execute_date"],
                    "target": row["target"],
                    "eligible": row["eligible"],
                    "missing": row["missing"],
                    "fills": row["fills"],
                    "traded": row["traded"],
                    "value_open": row["value_open"],
                    "turnover": row["turnover"],
                    "n_target": row["n_target"],
                    "n_eligible": row["n_eligible"],
                    "cash_after": row["cash_after"],
                    "shares_after": row["shares_after"],
                    "nav_close": row["nav_close"],
                    **{
                        key: None
                        for key in (
                            "return_status",
                            "total_return",
                            "cagr",
                            "vol",
                            "sharpe",
                            "max_drawdown",
                            "yearly",
                            "rolling_3y",
                            "avg_exposure",
                            "avg_positions",
                            "min_positions",
                            "max_positions",
                            "avg_turnover",
                            "initial_nav",
                            "final_nav",
                            "nav_count",
                            "nav_min",
                            "nav_max",
                            "rebalances_count",
                            "missing_events",
                        )
                    },
                }
                for row in step_records
            )
            first_positions = _required_row(
                connection,
                f"""
                SELECT positions FROM nav_rows
                WHERE portfolio = {_mode_literal(mode)} AND NOT is_initial
                ORDER BY seq LIMIT 1
                """,
            )[0]
            available = mode != benchmark_mode or int(first_positions) > 0
            calendar_years = [
                int(row[0])
                for row in connection.execute(
                    "SELECT DISTINCT CAST(EXTRACT(year FROM date) AS INTEGER) AS y FROM cal ORDER BY y"
                ).fetchall()
            ]
            summary_rows = connection.execute(
                _summary_sql(
                    mode,
                    available=available,
                    calendar_years=calendar_years,
                    windows_param=params,
                )
            ).fetchall()
            summary_columns = [item[0] for item in connection.description]
            metrics_values = None
            yearly_values: dict[str, float | None] = {}
            rolling_values: dict[str, float | None] = {"n": 0, "min": None, "median": None, "max": None}
            for summary_row in summary_rows:
                record = dict(zip(summary_columns, summary_row, strict=True))
                metrics_values = record
                if available:
                    yearly_values[str(record["year"])] = float(record["yearly_return"])
                rolling_values = {
                    "n": int(record["roll_n"]),
                    "min": float(record["roll_min"]) if record["roll_min"] is not None else None,
                    "median": float(record["roll_median"]) if record["roll_median"] is not None else None,
                    "max": float(record["roll_max"]) if record["roll_max"] is not None else None,
                }
            assert metrics_values is not None
            if not available:
                yearly_values = {str(year): None for year in calendar_years}
            metrics = {
                "total_return": float(metrics_values["total_return"])
                if available and metrics_values["total_return"] is not None
                else None,
                "cagr": float(metrics_values["cagr"]) if available and metrics_values["cagr"] is not None else None,
                "vol": float(metrics_values["vol"]) if available and metrics_values["vol"] is not None else None,
                "sharpe": float(metrics_values["sharpe"])
                if available and metrics_values["sharpe"] is not None
                else None,
                "max_drawdown": float(metrics_values["max_drawdown"]) if available else None,
            }
            missing_events = [
                {"execute": row["execute_date"], "missing": row["missing"]} for row in step_records if row["missing"]
            ]
            summary = {
                "record_type": "summary",
                "portfolio": mode,
                "signal_date": None,
                "execute_date": None,
                "target": None,
                "eligible": None,
                "missing": None,
                "fills": None,
                "traded": None,
                "value_open": None,
                "turnover": None,
                "n_target": None,
                "n_eligible": None,
                "cash_after": None,
                "shares_after": None,
                "nav_close": None,
                "return_status": "available" if available else "benchmark_entry_unfilled",
                **metrics,
                "yearly": yearly_values,
                "rolling_3y": rolling_values,
                "avg_exposure": float(metrics_values["avg_exposure"])
                if metrics_values["avg_exposure"] is not None
                else None,
                "avg_positions": float(metrics_values["avg_positions"])
                if metrics_values["avg_positions"] is not None
                else None,
                "min_positions": int(metrics_values["min_positions"])
                if metrics_values["min_positions"] is not None
                else None,
                "max_positions": int(metrics_values["max_positions"])
                if metrics_values["max_positions"] is not None
                else None,
                "avg_turnover": float(metrics_values["avg_turnover"])
                if metrics_values["avg_turnover"] is not None
                else None,
                "initial_nav": float(metrics_values["initial_nav"]),
                "final_nav": float(metrics_values["final_nav"]),
                "nav_count": int(metrics_values["nav_count"]),
                "nav_min": float(metrics_values["nav_min"]),
                "nav_max": float(metrics_values["nav_max"]),
                "rebalances_count": int(metrics_values["rebalances_count"]),
                "missing_events": missing_events,
            }
            output_rows.append(summary)
        query_hashes["setup"] = hashlib.sha256(repr(setup).encode("utf-8")).hexdigest()
    return {
        "name": "duckdb_sql_c13",
        "implementation": "qp.research.validation.sql_c13 DuckDB SQL orchestration engine",
        "version": {"duckdb": duckdb.__version__, "query_sha256": query_hashes},
        "rows": output_rows,
        "counts": {
            "rebalances_by_portfolio": {
                mode: sum(1 for row in output_rows if row["record_type"] == "rebalance" and row["portfolio"] == mode)
                for mode in modes
            }
        },
    }
