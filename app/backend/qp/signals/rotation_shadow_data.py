"""C13 paper portfolio: 250-session momentum, Top8, every 20 open sessions.

Dedicated shadow tables only. Historical raw bars warm up indicators; they are
NOT prospective evidence. A forward account starts with fresh cash and its own
rebalance clock. Plans are persisted at the signal close (including the newest
close) and simulated at the *next* open, never regenerated from that day's close.

The previous exploratory backtest's split heuristic is used for ranking only.
Execution/positions always use raw prices and real share units. A new extreme
price discontinuity blocks the paper ledger rather than fabricating a zero return.
Both benchmarks are separately funded, costed paper portfolios: buy-and-hold
510300 and all-eligible equal weight rebalanced on the same 20-session clock.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from qp.market.http import FetchError, fetch
from qp.market.kline import DailyBar, exchange_prefixed_code
from qp.models.signals import (
    RotationShadowBar,
    RotationShadowDay,
)
from qp.signals.risk import is_growth_risk_target
from qp.signals.universe import TARGETS


def _now_cst() -> dt.datetime:
    """Call the facade clock so tests can patch ``rotation_shadow.now_cst``."""
    from qp.signals import rotation_shadow

    return rotation_shadow.now_cst()


RULE = "qp-rotation.v1"
FORWARD_START = dt.date(2026, 11, 16)
START_DATE = dt.date(2015, 1, 5)  # exploratory history, never the forward start
BENCHMARK = "510300"
LOOKBACK = 250
TOP_K = 8
REBALANCE = 20
INITIAL = 1_000_000.0
COMMISSION = 0.0003
MIN_COMMISSION = 5.0
SLIPPAGE = 0.0005
LOT = 100
MIN_AMOUNT = 5_000_000.0
NAMES = {target.code: target.name for target in TARGETS}
SECTORS = {target.code: target.sector for target in TARGETS}
CODES = tuple(NAMES)
GROWTH_CODES = {code for code in CODES if is_growth_risk_target(SECTORS.get(code), NAMES.get(code))}
NO_NEW_RISK = frozenset({"critical", "warning", "unavailable"})
# Risk observations older than this window are reported as stale. Calendar days,
# not trading days, and not extended across weekends or holidays.
RISK_FRESH_CALENDAR_DAYS = 4
RISK_RULE_VERSION = "qp-rotation-risk.v1"
# Repo timers, not an assumed 15:00 close. EOD writes RiskState.observed_at from its
# own clock. The rotation job freezes the plan later the same afternoon.
SCHEDULE_CONTRACT = {
    "risk_observation": "signals.eod Mon-Fri 15:30 CST, retry 15:48; observed_at is the now captured at run_eod entry",
    "plan_freeze": (
        "signals.rotation_shadow Mon-Fri 15:50 and 16:40 CST; a new REPEATABLE READ snapshot "
        "is established before decided_at = _now_cst(); only rows in that snapshot can be bound"
    ),
    "execution": "next open session, using only the risk binding stored when the plan was frozen",
}
VISIBILITY_LIMITATION = (
    "The bound row is one returned by the REPEATABLE READ snapshot taken before decided_at. "
    "A commit after that snapshot is not bound, even if its timestamps are earlier. "
    "created_at is the writer's transaction_timestamp(), not a publication receipt and not commit order. "
    "Historical plans without a stored decided_at are unverified; their clocks are not reconstructed."
)


class DataIssue(ValueError):
    """Safe evidence failure, not a reason to advance the portfolio."""


@dataclass
class Frame:
    bars: list[DailyBar]  # raw tradable prices, never synthetic share units
    idx: dict[dt.date, int]
    closes: list[float]  # causally split-normalized prices for ranking only
    amount20: list[float | None]  # actual CNY turnover, raw volume in board lots


def parameters(codes: Sequence[str] = CODES) -> dict[str, Any]:
    return {
        "lookback": LOOKBACK,
        "top_k": TOP_K,
        "rebalance": REBALANCE,
        "initial": INITIAL,
        "commission_rate": COMMISSION,
        "minimum_commission": MIN_COMMISSION,
        "slippage_rate": SLIPPAGE,
        "minimum_amount": MIN_AMOUNT,
        "lot": LOT,
        "universe_codes": list(codes),
        "ranking": "causal_split_normalized_price_return",
        "ranking_split_thresholds": [-0.25, 0.40],
        "dividends": "excluded_price_only",
        "clock": "first_execution_then_20_sessions",
        "ew": "all_eligible_20_session_equal_weight_same_costs",
    }


def _digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _lock(session: Session, rule: str, phase: str) -> None:
    key = zlib.crc32(f"{rule}:{phase}".encode()) & 0x7FFFFFFF
    session.execute(text("select pg_advisory_xact_lock(20818, :key)"), {"key": key})


def _normalise(bars: Sequence[DailyBar], until: dt.date | None = None) -> list[DailyBar]:
    unique: dict[dt.date, DailyBar] = {}
    for bar in bars:
        if until is not None and bar.date > until:
            continue
        values = (bar.open, bar.high, bar.low, bar.close, bar.volume)
        if (
            not all(math.isfinite(float(v)) for v in values)
            or min(values[:4]) <= 0
            or bar.volume < 0
            or bar.high < bar.low
        ):
            raise DataIssue("invalid_raw_bar")
        if bar.date in unique and unique[bar.date] != bar:
            raise DataIssue("conflicting_duplicate_bar")
        unique[bar.date] = bar
    return [unique[day] for day in sorted(unique)]


def repair_bars(bars: Sequence[DailyBar]) -> list[DailyBar]:
    """Causal split heuristic for *ranking*, never for account P&L/turnover."""
    ordered = _normalise(bars)
    if not ordered:
        return []
    out = [ordered[0]]
    factor = 1.0
    for previous, bar in zip(ordered, ordered[1:], strict=False):
        change = bar.close / previous.close - 1
        if change < -0.25 or change > 0.40:
            factor *= previous.close / bar.close
        out.append(
            DailyBar(
                bar.date,
                bar.open * factor,
                bar.high * factor,
                bar.low * factor,
                bar.close * factor,
                bar.volume / factor,
            )
        )
    return out


def _frame(bars: Sequence[DailyBar]) -> Frame:
    raw = _normalise(bars)
    closes = [bar.close for bar in repair_bars(raw)]
    amount: list[float | None] = [None] * len(raw)
    total = 0.0
    for i, bar in enumerate(raw):
        total += bar.volume * bar.close * 100
        if i >= 20:
            total -= raw[i - 20].volume * raw[i - 20].close * 100
        if i >= 19:
            amount[i] = total / 20
    return Frame(raw, {b.date: i for i, b in enumerate(raw)}, closes, amount)


def seed_bars(session: Session, payload: Any, *, source: str = "tencent_day_seed") -> dict[str, Any]:
    """Append raw frames.json bars. Never silently overwrite ledger input history."""
    frames = payload.get("frames", payload) if isinstance(payload, dict) else None
    if not isinstance(frames, dict):
        raise DataIssue("invalid_seed_payload")
    count = 0
    codes = 0
    frozen_through = session.scalar(select(func.max(RotationShadowDay.trade_date)))
    for code, rows in frames.items():
        if code not in CODES:
            continue
        bars = _normalise(
            [
                DailyBar(
                    dt.date.fromisoformat(str(r[0])[:10]),
                    float(r[1]),
                    float(r[3]),
                    float(r[4]),
                    float(r[2]),
                    float(r[5]),
                )
                for r in rows
            ]
        )
        if not bars:
            continue
        existing = {
            r.trade_date: tuple(float(v) for v in r[1:])
            for r in session.execute(
                select(
                    RotationShadowBar.trade_date,
                    RotationShadowBar.open,
                    RotationShadowBar.high,
                    RotationShadowBar.low,
                    RotationShadowBar.close,
                    RotationShadowBar.volume,
                ).where(RotationShadowBar.code == code)
            )
        }
        new = []
        for bar in bars:
            values = (bar.open, bar.high, bar.low, bar.close, bar.volume)
            previous = existing.get(bar.date)
            if previous is not None:
                if any(abs(a - b) > 0.00011 for a, b in zip(values, previous, strict=False)):
                    raise DataIssue(f"raw_history_revision:{code}:{bar.date}")
                continue
            if frozen_through is not None and bar.date <= frozen_through:
                raise DataIssue(f"raw_history_extension_after_freeze:{code}:{bar.date}")
            new.append(
                {
                    "code": code,
                    "trade_date": bar.date,
                    "open": bar.open,
                    "high": bar.high,
                    "low": bar.low,
                    "close": bar.close,
                    "volume": bar.volume,
                    "source": source,
                }
            )
        for i in range(0, len(new), 1000):
            stmt = pg_insert(RotationShadowBar).values(new[i : i + 1000])
            session.execute(stmt.on_conflict_do_nothing(index_elements=["code", "trade_date"]))
            count += len(new[i : i + 1000])
        codes += 1
    session.flush()
    return {"ok": True, "codes": codes, "bars": count}


def _tencent_raw(code: str, days: int = 320) -> list[DailyBar]:
    symbol = exchange_prefixed_code(code)
    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={symbol},day,,,{days},day"
    payload = fetch(url, proxy=False, timeout=15, headers={"Referer": "https://gu.qq.com/"}).json()
    if payload.get("code") != 0:
        raise DataIssue("tencent_bad_code")
    # qfqday is deliberately NOT a fallback: cannot mix adjusted and raw history.
    rows = (payload.get("data", {}).get(symbol) or {}).get("day")
    if not rows:
        raise DataIssue("tencent_raw_missing")
    return _normalise(
        [
            DailyBar(
                dt.date.fromisoformat(str(r[0])[:10]), float(r[1]), float(r[3]), float(r[4]), float(r[2]), float(r[5])
            )
            for r in rows
        ]
    )


def _sina_raw(code: str) -> list[DailyBar]:
    url = "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData"
    rows = fetch(
        url,
        params={"symbol": exchange_prefixed_code(code), "scale": 240, "ma": "no", "datalen": 320},
        proxy=False,
        timeout=15,
        headers={"Referer": "https://finance.sina.com.cn/"},
    ).json()
    if not isinstance(rows, list) or not rows:
        raise DataIssue("sina_raw_missing")
    # Sina reports individual shares, Tencent reports lots. Persist Tencent units.
    return _normalise(
        [
            DailyBar(
                dt.date.fromisoformat(r["day"]),
                float(r["open"]),
                float(r["high"]),
                float(r["low"]),
                float(r["close"]),
                float(r["volume"]) / 100,
            )
            for r in rows
        ]
    )


def sync_bars(
    session: Session, *, as_of: dt.date | None = None, codes: Sequence[str] = CODES, fetcher: Any | None = None
) -> dict[str, Any]:
    """Append raw recent data, detecting revision and publication lag explicitly."""
    as_of = as_of or _now_cst().date()
    failed: dict[str, str] = {}
    updated = 0
    sources: dict[str, str] = {}
    for code in codes:
        source = "tencent_day"
        try:
            if fetcher is not None:
                bars = _normalise(list(fetcher.get(code).bars), as_of)
            else:
                try:
                    bars = _normalise(_tencent_raw(code), as_of)
                    if not bars or bars[-1].date < as_of:
                        raise DataIssue("tencent_publication_lag")
                except (DataIssue, FetchError, ValueError, KeyError, TypeError):
                    bars = _normalise(_sina_raw(code), as_of)
                    source = "sina_day"
            if not bars or bars[-1].date != as_of:
                raise DataIssue("publication_lag")
            # Cross-vendor old rows may differ slightly. Verify recent overlap,
            # append *only new dates*, never revise warm-up or priced ledger inputs.
            latest = session.scalar(
                select(func.max(RotationShadowBar.trade_date)).where(RotationShadowBar.code == code)
            )
            if latest is not None:
                overlap = next((b for b in bars if b.date == latest), None)
                old = session.get(RotationShadowBar, (code, latest))
                if overlap is not None and old is not None:
                    for field in ("open", "high", "low", "close"):
                        if abs(getattr(overlap, field) - float(getattr(old, field))) > 0.0021:
                            raise DataIssue("overlap_price_revision")
                stored_dates = set(
                    session.scalars(
                        select(RotationShadowBar.trade_date).where(
                            RotationShadowBar.code == code, RotationShadowBar.trade_date >= bars[0].date
                        )
                    )
                )
                # Publication gaps older than max(date) must be recoverable too.
                bars = [b for b in bars if b.date not in stored_dates]
            if bars:
                payload = {code: [[b.date.isoformat(), b.open, b.close, b.high, b.low, b.volume] for b in bars]}
                updated += seed_bars(session, payload, source=source)["bars"]
            sources[code] = source
        except (DataIssue, FetchError, ValueError, KeyError, TypeError) as exc:
            failed[code] = str(exc) if isinstance(exc, (DataIssue, FetchError)) else type(exc).__name__
    return {
        "ok": not failed,
        "codes": len(codes),
        "bars": updated,
        "failed": failed,
        "sources": sources,
        "as_of": as_of.isoformat(),
    }
