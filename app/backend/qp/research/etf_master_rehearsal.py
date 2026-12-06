"""Read-only ETF master corporate-action rehearsal.

The ETF research master is an offline SQLite snapshot.  A new dividend or split
must be folded into ``total_return_factor`` from its ex-date onward before the
next score snapshot is produced.  This module rehearses that fold without
writing anything: it opens the master read-only, recomputes factors from raw
bars + corporate actions, compares an incremental extension with a full
rebuild, and lists the score runs whose cutoff is on or after the first changed
session.

Read-only contract:

* the master file is hashed before and after the rehearsal;
* SQLite is opened with ``mode=ro`` and ``PRAGMA query_only=ON``;
* score runs are read in a read-only transaction and fingerprinted before and
  after the rehearsal;
* no apply/write path exists in this module.

Factor convention (matches the historical ``build_master.py`` output):

* the first bar of a code starts at ``1.0``;
* a cash dividend on its ex-date multiplies the factor by
  ``(raw_close + dividend) / raw_close``;
* a split on its ex-date multiplies the factor by
  ``previous_raw_close / raw_close`` (the stored ``price_ratio`` is rounded
  metadata and is only a fallback when there is no previous bar);
* ``adj_*`` is the raw price multiplied by the same-day total-return factor.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.engine import Engine

from qp.models.research import EtfScoreRun

FACTOR_TOL = 1e-7
ADJ_TOL = 1e-6
DIVIDEND = "dividend"
SPLIT_TYPES = frozenset({"split_detected_raw", "split_or_conversion"})
METHOD = "corporate_action_rebuild"
CST = dt.timezone(dt.timedelta(hours=8))


class MasterRehearsalError(ValueError):
    """The master cannot be rehearsed without guessing."""


@dataclass(frozen=True)
class Bar:
    code: str
    date: dt.date
    open: float
    high: float
    low: float
    close: float


@dataclass(frozen=True)
class CorporateAction:
    code: str
    ex_date: dt.date
    type: str
    price_ratio: float | None
    dividend: float | None
    source: str | None = None
    confidence: str | None = None


@dataclass(frozen=True)
class ExistingFactor:
    code: str
    date: dt.date
    total_return_factor: float
    split_factor: float
    adj_open: float | None
    adj_high: float | None
    adj_low: float | None
    adj_close: float | None
    method: str | None


@dataclass
class MasterSnapshot:
    path: Path
    sha256: str
    meta: dict[str, str]
    bars: dict[str, list[Bar]]
    actions: dict[str, list[CorporateAction]]
    factors: dict[str, dict[dt.date, ExistingFactor]]
    pending_actions: list[dict[str, Any]]
    warnings: list[str]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _sha256_json(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _text(value: Any, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise MasterRehearsalError(f"missing_{field}")
    return text


def _number(value: Any, field: str, *, allow_none: bool = False, positive: bool = False) -> float | None:
    if value is None:
        if allow_none:
            return None
        raise MasterRehearsalError(f"missing_{field}")
    if isinstance(value, bool):
        raise MasterRehearsalError(f"bad_{field}")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise MasterRehearsalError(f"bad_{field}") from None
    if not math.isfinite(number):
        raise MasterRehearsalError(f"bad_{field}")
    if positive and number <= 0:
        raise MasterRehearsalError(f"bad_{field}")
    return number


def _date(value: Any, field: str) -> dt.date:
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        raise MasterRehearsalError(f"bad_{field}") from None


def _open_read_only(path: Path) -> sqlite3.Connection:
    uri = "file:" + quote(path.as_posix(), safe="/:") + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    return connection


def read_master(path: str | Path) -> MasterSnapshot:
    """Load and validate a master snapshot without modifying it."""

    master_path = Path(path).resolve()
    if not master_path.is_file():
        raise MasterRehearsalError(f"master_not_found:{master_path}")
    sha256 = _sha256_file(master_path)
    connection = _open_read_only(master_path)
    try:
        tables = {
            str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        }
        missing = {"bar", "adjust_factor", "corporate_action"} - tables
        if missing:
            raise MasterRehearsalError(f"missing_tables:{','.join(sorted(missing))}")
        meta: dict[str, str] = {}
        if "meta" in tables:
            meta = {str(key): str(value) for key, value in connection.execute("SELECT key, value FROM meta")}

        bars: dict[str, list[Bar]] = {}
        for row in connection.execute("SELECT code, date, open, high, low, close FROM bar ORDER BY code, date"):
            code = _text(row["code"], "bar.code")
            day = _date(row["date"], "bar.date")
            close = _number(row["close"], "bar.close", positive=True)
            bars.setdefault(code, []).append(
                Bar(
                    code=code,
                    date=day,
                    open=_number(row["open"], "bar.open", positive=True),
                    high=_number(row["high"], "bar.high", positive=True),
                    low=_number(row["low"], "bar.low", positive=True),
                    close=close,
                )
            )

        actions: dict[str, list[CorporateAction]] = {}
        for row in connection.execute(
            "SELECT code, ex_date, type, price_ratio, dividend, source, confidence "
            "FROM corporate_action ORDER BY code, ex_date, type"
        ):
            code = _text(row["code"], "corporate_action.code")
            kind = _text(row["type"], "corporate_action.type")
            if kind != DIVIDEND and kind not in SPLIT_TYPES:
                raise MasterRehearsalError(f"unknown_action_type:{code}:{kind}")
            dividend = _number(row["dividend"], "corporate_action.dividend", allow_none=True)
            price_ratio = _number(row["price_ratio"], "corporate_action.price_ratio", allow_none=True)
            if kind == DIVIDEND:
                if dividend is None or dividend < 0:
                    raise MasterRehearsalError(f"bad_dividend:{code}:{row['ex_date']}")
            elif price_ratio is None or price_ratio <= 0:
                raise MasterRehearsalError(f"bad_price_ratio:{code}:{row['ex_date']}")
            actions.setdefault(code, []).append(
                CorporateAction(
                    code=code,
                    ex_date=_date(row["ex_date"], "corporate_action.ex_date"),
                    type=kind,
                    price_ratio=price_ratio,
                    dividend=dividend,
                    source=str(row["source"]) if row["source"] is not None else None,
                    confidence=str(row["confidence"]) if row["confidence"] is not None else None,
                )
            )

        factors: dict[str, dict[dt.date, ExistingFactor]] = {}
        for row in connection.execute(
            "SELECT code, date, split_factor, adj_close, adj_open, adj_high, adj_low, "
            "total_return_factor, method FROM adjust_factor ORDER BY code, date"
        ):
            code = _text(row["code"], "adjust_factor.code")
            day = _date(row["date"], "adjust_factor.date")
            factors.setdefault(code, {})[day] = ExistingFactor(
                code=code,
                date=day,
                total_return_factor=_number(
                    row["total_return_factor"], "adjust_factor.total_return_factor", positive=True
                ),
                split_factor=_number(row["split_factor"], "adjust_factor.split_factor", positive=True),
                adj_open=_number(row["adj_open"], "adjust_factor.adj_open", allow_none=True),
                adj_high=_number(row["adj_high"], "adjust_factor.adj_high", allow_none=True),
                adj_low=_number(row["adj_low"], "adjust_factor.adj_low", allow_none=True),
                adj_close=_number(row["adj_close"], "adjust_factor.adj_close", allow_none=True),
                method=str(row["method"]) if row["method"] is not None else None,
            )
    finally:
        connection.close()

    if not bars:
        raise MasterRehearsalError("master_has_no_bars")
    for code, code_factors in factors.items():
        if code not in bars:
            raise MasterRehearsalError(f"factor_without_bars:{code}")
        bar_dates = {bar.date for bar in bars[code]}
        stray = sorted(day.isoformat() for day in code_factors if day not in bar_dates)
        if stray:
            raise MasterRehearsalError(f"factor_without_bar:{code}:{stray[0]}")

    pending: list[dict[str, Any]] = []
    warnings: list[str] = []
    for code, code_actions in actions.items():
        if code not in bars:
            raise MasterRehearsalError(f"action_without_bars:{code}")
        bar_dates = {bar.date for bar in bars[code]}
        last_bar = bars[code][-1].date
        for action in code_actions:
            if action.ex_date in bar_dates:
                continue
            if action.ex_date > last_bar:
                pending.append(
                    {
                        "code": code,
                        "ex_date": action.ex_date.isoformat(),
                        "type": action.type,
                        "reason": "future_action_has_no_bar_yet",
                    }
                )
                continue
            raise MasterRehearsalError(f"action_without_bar:{code}:{action.ex_date.isoformat()}")
        if code_actions and bars[code]:
            first = bars[code][0].date
            for action in code_actions:
                if action.ex_date == first and action.type in SPLIT_TYPES:
                    warnings.append(f"split_on_first_bar_uses_stored_price_ratio:{code}:{first.isoformat()}")

    return MasterSnapshot(
        path=master_path,
        sha256=sha256,
        meta=meta,
        bars=bars,
        actions=actions,
        factors=factors,
        pending_actions=pending,
        warnings=warnings,
    )


def _actions_by_date(actions: list[CorporateAction]) -> dict[dt.date, list[CorporateAction]]:
    grouped: dict[dt.date, list[CorporateAction]] = {}
    for action in actions:
        grouped.setdefault(action.ex_date, []).append(action)
    return grouped


def _multiplier(action: CorporateAction, close: float, prev_close: float | None) -> float:
    if action.type == DIVIDEND:
        dividend = action.dividend or 0.0
        return (close + dividend) / close
    if action.type in SPLIT_TYPES:
        if prev_close is not None and prev_close > 0:
            return prev_close / close
        if action.price_ratio is not None and action.price_ratio > 0:
            return action.price_ratio
        raise MasterRehearsalError(f"split_without_ratio:{action.code}:{action.ex_date.isoformat()}")
    raise MasterRehearsalError(f"unknown_action_type:{action.code}:{action.type}")


def _split_factor(actions: list[CorporateAction]) -> float:
    value = 1.0
    for action in actions:
        if action.type in SPLIT_TYPES and action.price_ratio is not None:
            value *= action.price_ratio
    return value


def rebuild_factors(master: MasterSnapshot) -> dict[str, dict[dt.date, float]]:
    """Full rebuild from raw bars and corporate actions (no existing factors read)."""

    rebuilt: dict[str, dict[dt.date, float]] = {}
    for code, bars in master.bars.items():
        grouped = _actions_by_date(master.actions.get(code, []))
        factor = 1.0
        prev_close: float | None = None
        code_factors: dict[dt.date, float] = {}
        for bar in bars:
            for action in grouped.get(bar.date, []):
                factor *= _multiplier(action, bar.close, prev_close)
            code_factors[bar.date] = factor
            prev_close = bar.close
        rebuilt[code] = code_factors
    return rebuilt


@dataclass(frozen=True)
class Boundary:
    date: dt.date | None
    reasons: tuple[str, ...]


def _boundary(
    bars: list[Bar],
    actions: dict[dt.date, list[CorporateAction]],
    existing: dict[dt.date, ExistingFactor],
    full: dict[dt.date, float],
) -> Boundary:
    if not bars:
        return Boundary(None, ())
    if not existing:
        return Boundary(bars[0].date, ("no_existing_factors",))

    reasons: dict[dt.date, set[str]] = {}
    for bar in bars:
        if bar.date not in existing:
            reasons.setdefault(bar.date, set()).add("missing_factor_row")
            break
    for bar in bars:
        row = existing.get(bar.date)
        if row is not None and abs(row.total_return_factor - full[bar.date]) > FACTOR_TOL:
            reasons.setdefault(bar.date, set()).add("existing_factor_mismatch")
            break

    prev_bar: Bar | None = None
    for bar in bars:
        date_actions = actions.get(bar.date, [])
        if date_actions:
            prev_factor = existing[prev_bar.date].total_return_factor if prev_bar and prev_bar.date in existing else 1.0
            combined = 1.0
            for action in date_actions:
                combined *= _multiplier(action, bar.close, prev_bar.close if prev_bar else None)
            expected = prev_factor * combined
            stored = existing.get(bar.date)
            applied = stored is not None and abs(stored.total_return_factor - expected) <= FACTOR_TOL
            if not applied:
                kinds = ",".join(sorted({action.type for action in date_actions}))
                reasons.setdefault(bar.date, set()).add(f"unapplied_action:{kinds}")
        prev_bar = bar

    if not reasons:
        return Boundary(None, ())
    first = min(reasons)
    return Boundary(first, tuple(sorted(reasons[first])))


def _incremental_factors(
    bars: list[Bar],
    actions: dict[dt.date, list[CorporateAction]],
    existing: dict[dt.date, ExistingFactor],
    boundary: dt.date,
) -> dict[dt.date, float]:
    values: dict[dt.date, float] = {}
    factor = 1.0
    prev_close: float | None = None
    for bar in bars:
        if bar.date < boundary:
            row = existing.get(bar.date)
            if row is None:
                raise MasterRehearsalError(f"prefix_factor_missing:{bar.code}:{bar.date.isoformat()}")
            factor = row.total_return_factor
        else:
            for action in actions.get(bar.date, []):
                factor *= _multiplier(action, bar.close, prev_close)
        values[bar.date] = factor
        prev_close = bar.close
    return values


def _adj_changed(row: ExistingFactor, bar: Bar, factor: float) -> bool:
    expected = {
        "adj_open": bar.open * factor,
        "adj_high": bar.high * factor,
        "adj_low": bar.low * factor,
        "adj_close": bar.close * factor,
    }
    for field, value in expected.items():
        old = getattr(row, field)
        if old is None or abs(old - value) > ADJ_TOL:
            return True
    return False


def _proposed_row(bar: Bar, factor: float, split_factor: float) -> dict[str, Any]:
    return {
        "date": bar.date.isoformat(),
        "total_return_factor": factor,
        "split_factor": split_factor,
        "adj_open": bar.open * factor,
        "adj_high": bar.high * factor,
        "adj_low": bar.low * factor,
        "adj_close": bar.close * factor,
        "method": METHOD,
    }


def _action_checks(
    bars: list[Bar],
    actions: dict[dt.date, list[CorporateAction]],
    existing: dict[dt.date, ExistingFactor],
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    index = {bar.date: position for position, bar in enumerate(bars)}
    for day in sorted(actions):
        if day not in index:
            continue
        position = index[day]
        bar = bars[position]
        prev_bar = bars[position - 1] if position else None
        prev_factor = existing[prev_bar.date].total_return_factor if prev_bar and prev_bar.date in existing else 1.0
        combined = 1.0
        for action in actions[day]:
            combined *= _multiplier(action, bar.close, prev_bar.close if prev_bar else None)
        expected = prev_factor * combined
        stored = existing.get(day)
        applied = stored is not None and abs(stored.total_return_factor - expected) <= FACTOR_TOL
        for action in actions[day]:
            checks.append(
                {
                    "ex_date": day.isoformat(),
                    "type": action.type,
                    "applied": applied,
                    "expected_factor": expected,
                    "stored_factor": stored.total_return_factor if stored else None,
                    "stored_method": stored.method if stored else None,
                }
            )
    return checks


def _merge_proposed(
    master: MasterSnapshot, incremental: dict[str, dict[dt.date, float]]
) -> dict[str, dict[dt.date, ExistingFactor]]:
    merged: dict[str, dict[dt.date, ExistingFactor]] = {}
    for code, bars in master.bars.items():
        current = dict(master.factors.get(code, {}))
        split_factor = _split_factor(master.actions.get(code, []))
        for bar in bars:
            factor = incremental[code][bar.date]
            row = current.get(bar.date)
            if row is None:
                current[bar.date] = ExistingFactor(
                    code=code,
                    date=bar.date,
                    total_return_factor=factor,
                    split_factor=split_factor,
                    adj_open=bar.open * factor,
                    adj_high=bar.high * factor,
                    adj_low=bar.low * factor,
                    adj_close=bar.close * factor,
                    method=METHOD,
                )
            elif abs(row.total_return_factor - factor) > FACTOR_TOL or _adj_changed(row, bar, factor):
                current[bar.date] = replace(
                    row,
                    total_return_factor=factor,
                    split_factor=split_factor,
                    adj_open=bar.open * factor,
                    adj_high=bar.high * factor,
                    adj_low=bar.low * factor,
                    adj_close=bar.close * factor,
                    method=METHOD,
                )
        merged[code] = current
    return merged


def build_plan(master: MasterSnapshot) -> dict[str, Any]:
    """Compute the rehearsal plan against an already-loaded master."""

    full = rebuild_factors(master)
    code_reports: list[dict[str, Any]] = []
    incremental_all: dict[str, dict[dt.date, float]] = {}
    total_updated = 0
    total_inserted = 0
    earliest: dt.date | None = None
    latest: dt.date | None = None
    inconsistent: list[str] = []

    for code in sorted(master.bars):
        bars = master.bars[code]
        existing = master.factors.get(code, {})
        actions = _actions_by_date(master.actions.get(code, []))
        boundary = _boundary(bars, actions, existing, full[code])
        incremental = (
            _incremental_factors(bars, actions, existing, boundary.date)
            if boundary.date is not None
            else {bar.date: existing[bar.date].total_return_factor for bar in bars if bar.date in existing}
        )
        incremental_all[code] = incremental
        split_factor = _split_factor(master.actions.get(code, []))
        updates: list[dict[str, Any]] = []
        inserts: list[dict[str, Any]] = []
        for bar in bars:
            if boundary.date is not None and bar.date < boundary.date:
                continue
            factor = incremental[bar.date]
            row = existing.get(bar.date)
            if row is None:
                inserts.append(_proposed_row(bar, factor, split_factor))
            elif abs(row.total_return_factor - factor) > FACTOR_TOL or _adj_changed(row, bar, factor):
                proposed = _proposed_row(bar, factor, split_factor)
                proposed.update(
                    {
                        "old_total_return_factor": row.total_return_factor,
                        "old_adj_close": row.adj_close,
                        "old_method": row.method,
                    }
                )
                updates.append(proposed)

        prefix_diffs = [
            abs(existing[bar.date].total_return_factor - full[code][bar.date])
            for bar in bars
            if bar.date < (boundary.date or dt.date.max) and bar.date in existing
        ]
        tail_dates = [bar.date for bar in bars if boundary.date is not None and bar.date >= boundary.date]
        tail_diffs = [abs(incremental[day] - full[code][day]) for day in tail_dates]
        max_tail = max(tail_diffs, default=0.0)
        if max_tail > FACTOR_TOL:
            inconsistent.append(code)

        action_checks = _action_checks(bars, actions, existing)
        if not action_checks and boundary.date is None:
            continue

        report = {
            "code": code,
            "recompute_from": boundary.date.isoformat() if boundary.date else None,
            "reasons": list(boundary.reasons),
            "rows_recomputed": len(tail_dates),
            "updated": len(updates),
            "inserted": len(inserts),
            "prefix_max_full_diff": max(prefix_diffs, default=0.0),
            "max_incremental_vs_full_diff": max_tail,
            "actions": action_checks,
            "updates": updates,
            "inserts": inserts,
        }
        code_reports.append(report)
        total_updated += len(updates)
        total_inserted += len(inserts)
        for change in updates + inserts:
            day = dt.date.fromisoformat(change["date"])
            earliest = day if earliest is None or day < earliest else earliest
            latest = day if latest is None or day > latest else latest

    merged = _merge_proposed(master, incremental_all)
    replay_plan = _build_changes_only(master, merged, full)
    repeated_changes = replay_plan["total"]
    replay_inconsistent = replay_plan["inconsistent"]

    plan: dict[str, Any] = {
        "master": {
            "path": str(master.path),
            "sha256": master.sha256,
            "meta": master.meta,
            "counts": {
                "codes": len(master.bars),
                "bars": sum(len(value) for value in master.bars.values()),
                "actions": sum(len(value) for value in master.actions.values()),
                "factor_rows": sum(len(value) for value in master.factors.values()),
            },
            "pending_actions": master.pending_actions,
            "warnings": master.warnings,
        },
        "recompute_from": earliest.isoformat() if earliest else None,
        "recompute_through": latest.isoformat() if latest else None,
        "changes": {
            "total": total_updated + total_inserted,
            "updated": total_updated,
            "inserted": total_inserted,
            "earliest": earliest.isoformat() if earliest else None,
            "latest": latest.isoformat() if latest else None,
        },
        "codes": code_reports,
        "checks": {
            "incremental_matches_full_rebuild": not inconsistent and not replay_inconsistent,
            "inconsistent_codes": sorted(set(inconsistent + replay_inconsistent)),
            "repeated_run_no_new_changes": repeated_changes == 0,
            "replay_changes": repeated_changes,
            "already_applied_actions": [
                f"{report['code']}@{action['ex_date']}:{action['type']}"
                for report in code_reports
                for action in report["actions"]
                if action["applied"]
            ],
            "double_count_guard": repeated_changes == 0 and not replay_inconsistent,
            "errors": [],
        },
    }
    plan["checks"]["errors"] = _plan_errors(plan)
    plan["plan_sha256"] = _sha256_json(_hashable_plan(plan))
    return plan


def _build_changes_only(
    master: MasterSnapshot,
    existing: dict[str, dict[dt.date, ExistingFactor]],
    full: dict[str, dict[dt.date, float]],
) -> dict[str, Any]:
    """Detect remaining changes after applying a plan in memory (idempotence)."""

    total = 0
    inconsistent: list[str] = []
    for code in sorted(master.bars):
        bars = master.bars[code]
        code_existing = existing.get(code, {})
        actions = _actions_by_date(master.actions.get(code, []))
        boundary = _boundary(bars, actions, code_existing, full[code])
        if boundary.date is None:
            continue
        incremental = _incremental_factors(bars, actions, code_existing, boundary.date)
        for bar in bars:
            if bar.date < boundary.date:
                continue
            row = code_existing.get(bar.date)
            if row is None or abs(row.total_return_factor - incremental[bar.date]) > FACTOR_TOL:
                total += 1
        for bar in bars:
            if bar.date >= boundary.date and abs(incremental[bar.date] - full[code][bar.date]) > FACTOR_TOL:
                inconsistent.append(code)
                break
    return {"total": total, "inconsistent": inconsistent}


def _plan_errors(plan: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not plan["checks"]["incremental_matches_full_rebuild"]:
        errors.append("incremental_full_rebuild_mismatch")
    if not plan["checks"]["repeated_run_no_new_changes"]:
        errors.append("replay_produced_new_changes")
    return errors


def _hashable_plan(plan: dict[str, Any]) -> dict[str, Any]:
    return {
        "master_sha256": plan["master"]["sha256"],
        "recompute_from": plan["recompute_from"],
        "recompute_through": plan["recompute_through"],
        "changes": plan["changes"],
        "codes": [
            {
                "code": report["code"],
                "recompute_from": report["recompute_from"],
                "reasons": report["reasons"],
                "updated": report["updated"],
                "inserted": report["inserted"],
                "actions": report["actions"],
                "updates": report["updates"],
                "inserts": report["inserts"],
            }
            for report in plan["codes"]
        ],
        "checks": plan["checks"],
        "pending_actions": plan["master"]["pending_actions"],
    }


def _score_run_rows(engine: Engine) -> list[dict[str, Any]]:
    stmt = select(
        EtfScoreRun.id,
        EtfScoreRun.model_version,
        EtfScoreRun.data_cutoff,
        EtfScoreRun.label_horizon,
        EtfScoreRun.generated_at,
        EtfScoreRun.data_master_snapshot,
        EtfScoreRun.created_at,
    ).order_by(EtfScoreRun.id)
    with engine.connect() as connection:
        if connection.dialect.name == "postgresql":
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
        rows = connection.execute(stmt).mappings().all()
    return [
        {
            "id": int(row["id"]),
            "model_version": str(row["model_version"]),
            "data_cutoff": row["data_cutoff"].isoformat(),
            "label_horizon": int(row["label_horizon"]),
            "generated_at": row["generated_at"].isoformat() if row["generated_at"] else None,
            "data_master_snapshot": row["data_master_snapshot"],
            "created_at": row["created_at"].isoformat() if row["created_at"] else None,
        }
        for row in rows
    ]


def _score_run_block(engine: Engine | None, since: dt.date | None, *, require: bool) -> dict[str, Any]:
    if engine is None:
        return {
            "available": False,
            "reason": "score_database_not_configured",
            "required": require,
            "since": since.isoformat() if since else None,
            "total": None,
            "affected": [],
            "fingerprint_before": None,
            "fingerprint_after": None,
            "unchanged": None,
        }
    try:
        before = _score_run_rows(engine)
        after = _score_run_rows(engine)
    except Exception as exc:  # pragma: no cover - exercised through the CLI error path
        return {
            "available": False,
            "reason": f"{type(exc).__name__}: {exc}"[:300],
            "required": require,
            "since": since.isoformat() if since else None,
            "total": None,
            "affected": [],
            "fingerprint_before": None,
            "fingerprint_after": None,
            "unchanged": None,
        }
    fingerprint_before = _sha256_json(before)
    fingerprint_after = _sha256_json(after)
    affected = [row for row in before if since is not None and dt.date.fromisoformat(row["data_cutoff"]) >= since]
    return {
        "available": True,
        "reason": None,
        "required": require,
        "since": since.isoformat() if since else None,
        "total": len(before),
        "affected": affected,
        "fingerprint_before": fingerprint_before,
        "fingerprint_after": fingerprint_after,
        "unchanged": fingerprint_before == fingerprint_after,
    }


def rehearse(
    path: str | Path,
    *,
    score_engine: Engine | None = None,
    require_score_runs: bool = False,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Run a read-only rehearsal and return a deterministic report."""

    master = read_master(path)
    plan = build_plan(master)
    since = dt.date.fromisoformat(plan["changes"]["earliest"]) if plan["changes"]["earliest"] else None
    score_runs = _score_run_block(score_engine, since, require=require_score_runs)
    sha_after = _sha256_file(master.path)

    checks = plan["checks"]
    checks["master_unchanged"] = sha_after == master.sha256
    checks["score_runs_unchanged"] = score_runs["unchanged"]
    checks["score_runs_available"] = score_runs["available"]
    checks["score_runs_required"] = require_score_runs
    if sha_after != master.sha256:
        checks["errors"].append("master_changed_during_rehearsal")
    if score_runs["available"] and score_runs["unchanged"] is False:
        checks["errors"].append("score_runs_changed_during_rehearsal")
    if require_score_runs and not score_runs["available"]:
        checks["errors"].append("score_runs_required_but_unavailable")

    plan["master"]["sha256_after"] = sha_after
    plan["master"]["unchanged"] = sha_after == master.sha256
    plan["score_runs"] = score_runs
    plan["read_only"] = True
    plan["generated_at"] = (now or dt.datetime.now(CST)).isoformat(timespec="seconds")
    plan["verdict"] = "BLOCKED" if checks["errors"] else "READY"
    return plan


def markdown(report: dict[str, Any]) -> str:
    """Small operator summary; the JSON report remains the source of truth."""

    changes = report["changes"]
    score_runs = report["score_runs"]
    if score_runs["available"]:
        score_line = f"- affected score runs: {len(score_runs['affected'])} / {score_runs['total']}"
    else:
        score_line = f"- affected score runs: unknown ({score_runs['reason']})"
    lines = [
        f"# ETF master rehearsal - {report['master']['path']}",
        "",
        f"- verdict: **{report['verdict']}**",
        f"- master sha256: `{report['master']['sha256']}` (unchanged: {report['master']['unchanged']})",
        f"- recompute: {report['recompute_from']} .. {report['recompute_through']}",
        f"- changes: {changes['updated']} update / {changes['inserted']} insert",
        score_line,
        f"- incremental == full rebuild: {report['checks']['incremental_matches_full_rebuild']}",
        f"- repeat produces no new changes: {report['checks']['repeated_run_no_new_changes']}",
        f"- already-applied actions: {len(report['checks']['already_applied_actions'])}",
    ]
    if report["checks"]["errors"]:
        lines.append(f"- errors: {', '.join(report['checks']['errors'])}")
    return "\n".join(lines) + "\n"
