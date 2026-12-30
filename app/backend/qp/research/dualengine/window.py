"""Ten-trading-day natural dual-engine observation window evaluation."""

from __future__ import annotations

import datetime as dt
from typing import Any

from .common import (
    REQUIRED_NATURAL_DAYS,
    WINDOW_FINGERPRINT,
    WINDOW_START,
    now_cst,
    parse_date_text,
    validate_trigger,
)
from .errors import DualEngineInputError
from .store import LEGACY_PROVENANCE_DAY, ObservationStore

_NATURAL_EVIDENCE_CODES = {
    "engine_version_changed",
    "natural_after_close_required",
    "natural_wrong_day",
    "natural_claim_missing",
    "natural_claim_invalid",
    "natural_schedule_provenance_missing",
    "natural_schedule_provenance_invalid",
    "natural_claim_provenance_missing",
    "natural_claim_provenance_mismatch",
}


def _error(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"code": code, "message": message, **extra}


def evaluate_window(
    root: Any,
    *,
    calendar: Any,
    start: dt.date | str | None = None,
    as_of: dt.date | str | None = None,
) -> dict[str, Any]:
    """Evaluate the first 10 open sessions starting at ``start``.

    Completion requires one valid accepted natural observation per open session,
    all recorded after 15:00 Asia/Shanghai on that session, with identical
    engine fingerprints and dataset research-window starts. Manual observations,
    missing/duplicate/failed days, calendar gaps and any tamper keep the window
    incomplete and fail closed.
    """

    store = ObservationStore(root)
    records, load_errors = store.load_records()
    claims, claim_errors = store.natural_claims()
    errors: list[dict[str, Any]] = [*load_errors, *claim_errors]

    natural_records: dict[dt.date, list[dict[str, Any]]] = {}
    manual_records: list[dict[str, Any]] = []
    legacy_days_ignored: set[dt.date] = set()
    for record in records:
        params = record["parameters"]
        try:
            day = parse_date_text(params.get("observed_on"), field="observed_on")
            trigger = validate_trigger(params.get("trigger"))
        except DualEngineInputError as exc:
            errors.append(_error("observation_invalid", f"{record['record_id']}: {exc}"))
            continue
        if trigger == "natural":
            if (
                day == LEGACY_PROVENANCE_DAY
                and record["verification"].get("legacy_unverified") is True
                and record["verification"].get("ok") is True
            ):
                legacy_days_ignored.add(day)
                continue
            natural_records.setdefault(day, []).append(record)
        else:
            manual_records.append(record)

    # The 2026-12-17 deployment-validation claim is preserved untouched but is
    # excluded from the strict observation window that starts 2026-12-18.
    legacy_claim_days = {
        day
        for day, payload in claims.items()
        if day == LEGACY_PROVENANCE_DAY and (payload.get("schema_version") == "1.0" or day in legacy_days_ignored)
    }
    legacy_days_ignored.update(legacy_claim_days)
    strict_claims = {day: payload for day, payload in claims.items() if day not in legacy_claim_days}

    try:
        start_day = parse_date_text(start, field="start") if start is not None else None
        as_of_day = parse_date_text(as_of, field="as_of") if as_of is not None else now_cst().date()
    except DualEngineInputError as exc:
        return _result(
            "failed",
            errors=[*errors, _error("invalid_window", str(exc))],
            window_start=None,
            as_of=None,
        )
    inferred_start = False
    if start_day is None:
        candidates = sorted(set(natural_records) | set(strict_claims))
        if not candidates:
            status = "failed" if errors else "pending"
            return _result(
                status,
                errors=errors,
                window_start=None,
                as_of=as_of_day,
                legacy_days_ignored=sorted(legacy_days_ignored),
            )
        start_day = candidates[0]
        inferred_start = True
    if start_day > as_of_day:
        errors.append(_error("window_start_after_as_of", "window start is after as_of"))
        return _result(
            "failed",
            errors=errors,
            window_start=start_day,
            as_of=as_of_day,
            inferred_start=inferred_start,
            legacy_days_ignored=sorted(legacy_days_ignored),
            _early=True,
        )

    open_days: list[dt.date] = []
    calendar_unknown: list[dict[str, Any]] = []
    cursor = start_day
    while cursor <= as_of_day and len(open_days) < REQUIRED_NATURAL_DAYS:
        try:
            status = calendar.status(cursor)
            state = status.state
            if state == "unknown":
                entry = {
                    "date": cursor.isoformat(),
                    "source": getattr(status, "source", None),
                    "reason": getattr(status, "reason", None),
                }
                calendar_unknown.append(entry)
                errors.append(
                    _error(
                        "calendar_unknown",
                        f"calendar has no proven open/closed state for {cursor.isoformat()}",
                        date=cursor.isoformat(),
                        reason=getattr(status, "reason", None),
                    )
                )
            elif state == "open":
                open_days.append(cursor)
        except Exception as exc:
            errors.append(_error("calendar_error", f"calendar lookup failed for {cursor.isoformat()}: {exc}"))
        cursor += dt.timedelta(days=1)

    horizon_end = open_days[-1] if len(open_days) >= REQUIRED_NATURAL_DAYS else as_of_day

    valid_days: list[dt.date] = []
    missing_days: list[str] = []
    failed_days: list[dict[str, Any]] = []
    engine_fp: str | None = None
    dataset_start: str | None = None
    manual_in_window = 0
    for day in open_days:
        natural = natural_records.get(day, [])
        if len(natural) > 1:
            failed_days.append(
                {
                    "date": day.isoformat(),
                    "errors": ["duplicate_natural_record"],
                    "record_ids": [item["record_id"] for item in natural],
                }
            )
            continue
        if not natural:
            if day in strict_claims:
                failed_days.append(
                    {
                        "date": day.isoformat(),
                        "errors": ["natural_claim_without_record"],
                        "record_ids": [],
                    }
                )
            else:
                missing_days.append(day.isoformat())
            continue
        record = natural[0]
        params = record["parameters"]
        day_errors: list[str] = []
        verification = record["verification"]
        specific = [
            item["code"] for item in verification.get("errors", []) if item.get("code") in _NATURAL_EVIDENCE_CODES
        ]
        day_errors.extend(specific)
        if not verification["ok"] and "invalid_observation" not in day_errors:
            day_errors.append("invalid_observation")
        if params.get("status") == "failed":
            day_errors.append("observation_failed")
        elif params.get("status") != "accepted":
            day_errors.append("invalid_observation")
        if day_errors:
            failed_days.append(
                {
                    "date": day.isoformat(),
                    "errors": sorted(set(day_errors)),
                    "record_ids": [record["record_id"]],
                }
            )
            continue
        record_fp = (params.get("engine") or {}).get("fingerprint_sha256")
        record_dataset_start = ((params.get("dataset") or {}).get("research_window") or {}).get("start")
        if (start_day == WINDOW_START and record_fp != WINDOW_FINGERPRINT) or (
            engine_fp is not None and record_fp != engine_fp
        ):
            failed_days.append(
                {
                    "date": day.isoformat(),
                    "errors": ["engine_version_changed"],
                    "record_ids": [record["record_id"]],
                }
            )
            continue
        if engine_fp is None:
            engine_fp = record_fp
        if dataset_start is None:
            dataset_start = record_dataset_start
        elif record_dataset_start != dataset_start:
            failed_days.append(
                {
                    "date": day.isoformat(),
                    "errors": ["dataset_window_changed"],
                    "record_ids": [record["record_id"]],
                }
            )
            continue
        valid_days.append(day)

    for record in manual_records:
        try:
            day = parse_date_text(record["parameters"].get("observed_on"))
        except DualEngineInputError:
            continue
        if start_day <= day <= horizon_end:
            manual_in_window += 1
            if not record["verification"]["ok"]:
                errors.append(
                    _error(
                        "invalid_observation",
                        f"manual observation failed verification: {record['record_id']}",
                        date=day.isoformat(),
                        experiment_id=record["record_id"],
                    )
                )

    # Claims without any terminal record anywhere inside the evaluated range fail
    # closed, including claims on closed days or before the inferred window start.
    record_days = set(natural_records)
    for day in sorted(strict_claims):
        if start_day <= day <= horizon_end and day not in record_days:
            errors.append(
                _error(
                    "natural_claim_without_record",
                    f"natural claim has no recorded observation: {day.isoformat()}",
                    date=day.isoformat(),
                )
            )

    # Natural records recorded on non-open dates inside the evaluated range.
    open_set = set(open_days)
    for day in sorted(natural_records):
        if start_day <= day <= horizon_end and day not in open_set:
            errors.append(
                _error(
                    "natural_observation_on_non_open_day",
                    f"natural observation recorded on non-open day {day.isoformat()}",
                    date=day.isoformat(),
                )
            )

    observed = len(valid_days)
    elapsed = len(open_days)
    if (
        not errors
        and not missing_days
        and not failed_days
        and elapsed == REQUIRED_NATURAL_DAYS
        and observed == REQUIRED_NATURAL_DAYS
    ):
        status = "complete"
    elif errors or missing_days or failed_days:
        status = "failed"
    else:
        status = "pending"
    result = _result(
        status,
        errors=errors,
        window_start=start_day,
        as_of=as_of_day,
        inferred_start=inferred_start,
        observed_days=observed,
        trading_days_elapsed=elapsed,
        missing_days=missing_days,
        failed_days=failed_days,
        calendar_unknown=calendar_unknown,
        manual_records_ignored=manual_in_window,
        open_days=[day.isoformat() for day in open_days],
        engine_fingerprint_sha256=engine_fp,
        dataset_window_start=dataset_start,
        window_end=open_days[-1].isoformat() if status == "complete" else None,
        legacy_days_ignored=sorted(legacy_days_ignored),
    )
    return result


def _result(
    status: str,
    *,
    errors: list[dict[str, Any]],
    window_start: dt.date | None,
    as_of: dt.date | None,
    inferred_start: bool = False,
    observed_days: int = 0,
    trading_days_elapsed: int = 0,
    missing_days: list[str] | None = None,
    failed_days: list[dict[str, Any]] | None = None,
    calendar_unknown: list[dict[str, Any]] | None = None,
    manual_records_ignored: int = 0,
    open_days: list[str] | None = None,
    engine_fingerprint_sha256: str | None = None,
    dataset_window_start: str | None = None,
    window_end: str | None = None,
    legacy_days_ignored: list[dt.date] | None = None,
    _early: bool = False,
) -> dict[str, Any]:
    complete = status == "complete"
    return {
        "ok": complete,
        "complete": complete,
        "status": status,
        "required_days": REQUIRED_NATURAL_DAYS,
        "observed_days": observed_days,
        "trading_days_elapsed": trading_days_elapsed,
        "window_start": window_start.isoformat() if window_start is not None else None,
        "window_end": window_end,
        "as_of": as_of.isoformat() if as_of is not None else None,
        "inferred_start": inferred_start,
        "missing_days": missing_days or [],
        "failed_days": failed_days or [],
        "calendar_unknown": calendar_unknown or [],
        "manual_records_ignored": manual_records_ignored,
        "open_days": open_days or [],
        "engine_fingerprint_sha256": engine_fingerprint_sha256,
        "dataset_window_start": dataset_window_start,
        "errors": errors,
        "legacy_days_ignored": [day.isoformat() for day in legacy_days_ignored or []],
    }
