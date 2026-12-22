"""Verifiable scheduling provenance for natural research observations.

A natural observation is only eligible when it can be tied to an actual systemd
timer trigger for the dedicated unit pair, not merely to ``QP_TRIGGER=timer``
(the generic ``qp-job@`` template sets that for any invocation), a CLI flag or
the wall clock.  The verifier inspects the systemd manager properties of both
the expected timer and service and binds the resulting evidence object into the
natural claim and observation snapshot.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from .common import CST, now_cst, parse_aware_timestamp, parse_date_text
from .errors import DualEngineInputError

SCHEDULE_PROVENANCE_FORMAT = "qp-research-schedule-provenance"
SCHEDULE_PROVENANCE_SCHEMA_VERSION = "1.0"
TIMER_START_TOLERANCE = dt.timedelta(seconds=15)
SCHEDULE_EARLY_TOLERANCE = dt.timedelta(minutes=1)
SCHEDULE_LATE_TOLERANCE = dt.timedelta(minutes=15)
MAX_JOB_START_AGE = dt.timedelta(minutes=10)


@dataclass(frozen=True)
class RoleSpec:
    role: str
    timer_unit: str
    service_unit: str
    scheduled_time: dt.time


ROLE_SPECS: dict[str, RoleSpec] = {
    "freeze": RoleSpec(
        role="freeze",
        timer_unit="qp-research-freeze-daily.timer",
        service_unit="qp-job@research.freeze_daily.service",
        scheduled_time=dt.time(18, 15),
    ),
    "dual": RoleSpec(
        role="dual",
        timer_unit="qp-research-dual-engine.timer",
        service_unit="qp-job@research.dual_engine.service",
        scheduled_time=dt.time(18, 30),
    ),
}

_SYSTEMD_TIME_RE = re.compile(
    r"^(?:[A-Za-z]{3}\s+)?(?P<date>\d{4}-\d{2}-\d{2})\s+"
    r"(?P<time>\d{2}:\d{2}:\d{2})(?:\.(?P<fraction>\d+))?\s+(?P<zone>[A-Za-z]{2,5})$"
)
_ZONE_MAP = {"CST": CST, "UTC": dt.UTC, "GMT": dt.UTC}
_INVOCATION_RE = re.compile(r"^[0-9a-f]{32}$")


def _error(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def parse_systemd_timestamp(value: Any) -> dt.datetime | None:
    """Parse systemd human or ISO timestamps into an aware datetime."""

    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is not None and parsed.utcoffset() is not None:
            return parsed
    except ValueError:
        pass
    match = _SYSTEMD_TIME_RE.match(text)
    if not match:
        raise ValueError(f"unrecognized systemd timestamp: {text!r}")
    zone = _ZONE_MAP.get(match.group("zone"))
    if zone is None:
        raise ValueError(f"unsupported systemd timestamp zone: {match.group('zone')!r}")
    fraction = match.group("fraction") or "0"
    microsecond = int((fraction + "000000")[:6])
    date_part = dt.date.fromisoformat(match.group("date"))
    time_part = dt.time.fromisoformat(match.group("time")).replace(microsecond=microsecond)
    return dt.datetime.combine(date_part, time_part, tzinfo=zone)


def read_systemd_properties(unit: str, *, runner: Callable[..., Any] = subprocess.run) -> dict[str, str]:
    properties = (
        "Id,Unit,ActiveState,Result,LastTriggerUSec,LastTriggerUSecMonotonic,"
        "InvocationID,ExecMainStartTimestamp,ExecMainStartTimestampMonotonic,ExecMainStatus,Environment"
    )
    try:
        completed = runner(
            ["systemctl", "show", unit, f"--property={properties}"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except Exception as exc:
        raise RuntimeError(f"systemctl show {unit} failed: {type(exc).__name__}: {exc}") from exc
    if completed.returncode != 0:
        detail = (completed.stderr or "").strip()[:200]
        raise RuntimeError(f"systemctl show {unit} exited {completed.returncode}: {detail}")
    parsed: dict[str, str] = {}
    for line in (completed.stdout or "").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            parsed[key.strip()] = value.strip()
    return parsed


def _read_properties(
    unit: str,
    reader: Callable[[str], Mapping[str, str]],
    errors: list[dict[str, str]],
) -> dict[str, str]:
    try:
        props = reader(unit)
    except Exception as exc:
        errors.append(_error("systemd_query_failed", f"cannot read systemd properties for {unit}: {exc}"))
        return {}
    if not isinstance(props, Mapping):
        errors.append(_error("systemd_query_failed", f"systemd properties for {unit} are not a mapping"))
        return {}
    return {str(key): str(value) for key, value in props.items()}


def _scheduled_datetime(day: dt.date, scheduled_time: dt.time) -> dt.datetime:
    return dt.datetime.combine(day, scheduled_time, tzinfo=CST)


def verify_systemd_schedule(
    role: str,
    *,
    now: dt.datetime | None = None,
    env: Mapping[str, str] | None = None,
    properties_reader: Callable[[str], Mapping[str, str]] = read_systemd_properties,
    require_recent: bool = True,
    require_process_invocation: bool = True,
    require_service_active: bool = True,
) -> dict[str, Any]:
    """Return scheduling provenance evidence verified against systemd state."""

    if role not in ROLE_SPECS:
        raise ValueError(f"unknown schedule provenance role: {role!r}")
    spec = ROLE_SPECS[role]
    local_now = (now_cst() if now is None else now).astimezone(CST)
    environment = os.environ if env is None else env
    errors: list[dict[str, str]] = []

    timer_props = _read_properties(spec.timer_unit, properties_reader, errors)
    service_props = _read_properties(spec.service_unit, properties_reader, errors)

    if timer_props.get("Id") != spec.timer_unit:
        errors.append(_error("timer_unit_mismatch", f"expected {spec.timer_unit}, got {timer_props.get('Id')!r}"))
    if timer_props.get("Unit") != spec.service_unit:
        errors.append(_error("timer_target_mismatch", f"timer Unit is {timer_props.get('Unit')!r}"))
    if timer_props.get("ActiveState") != "active":
        errors.append(_error("timer_not_active", f"timer ActiveState is {timer_props.get('ActiveState')!r}"))
    if timer_props.get("Result") not in {None, "", "success"}:
        errors.append(_error("timer_result_not_success", f"timer Result is {timer_props.get('Result')!r}"))

    trigger: dt.datetime | None = None
    raw_trigger = timer_props.get("LastTriggerUSec", "").strip()
    if not raw_trigger:
        errors.append(
            _error(
                "timer_never_triggered",
                "timer LastTriggerUSec is empty: the service was not started by the timer",
            )
        )
    else:
        try:
            trigger = parse_systemd_timestamp(raw_trigger)
        except ValueError as exc:
            errors.append(_error("timer_timestamp_invalid", str(exc)))
        if trigger is not None:
            trigger_local = trigger.astimezone(CST)
            if trigger_local.date() != local_now.date():
                errors.append(
                    _error(
                        "timer_trigger_wrong_day",
                        f"timer last trigger {trigger_local.isoformat()} is not on {local_now.date().isoformat()}",
                    )
                )
            scheduled = _scheduled_datetime(local_now.date(), spec.scheduled_time)
            if not (scheduled - SCHEDULE_EARLY_TOLERANCE <= trigger_local <= scheduled + SCHEDULE_LATE_TOLERANCE):
                errors.append(
                    _error(
                        "timer_trigger_outside_schedule",
                        f"timer last trigger {trigger_local.isoformat()} is outside the scheduled window",
                    )
                )
            if trigger_local > local_now + dt.timedelta(seconds=5):
                errors.append(_error("timer_trigger_in_future", "timer last trigger is after the current time"))
            if require_recent and local_now - trigger_local > MAX_JOB_START_AGE:
                errors.append(_error("timer_trigger_too_old", "timer last trigger is older than the job window"))

    if service_props.get("Id") != spec.service_unit:
        errors.append(_error("service_unit_mismatch", f"expected {spec.service_unit}, got {service_props.get('Id')!r}"))
    service_state = str(service_props.get("ActiveState") or "").strip()
    service_result = str(service_props.get("Result") or "").strip()
    service_exit_status = str(service_props.get("ExecMainStatus") or "").strip()
    if require_service_active:
        # qp-job@.service is Type=oneshot: systemd reports ActiveState=activating
        # while ExecStart is running. Accept active/activating, but reject inactive,
        # failed, deactivating, dead and any other non-running state.
        if service_state not in {"active", "activating"}:
            errors.append(_error("service_not_active", f"service ActiveState is {service_state!r}"))
        elif service_result not in {"", "success"}:
            errors.append(_error("service_result_not_success", f"service Result is {service_result!r}"))
    else:
        # A completed oneshot service must have exited cleanly before downstream
        # jobs may treat its output as successful evidence.
        if service_state != "inactive":
            errors.append(
                _error(
                    "service_not_finished",
                    f"service ActiveState is {service_state!r}, expected completed 'inactive'",
                )
            )
        if service_result != "success":
            errors.append(_error("service_result_not_success", f"service Result is {service_result!r}"))
        if service_exit_status != "0":
            errors.append(
                _error(
                    "service_exit_status_not_zero",
                    f"service ExecMainStatus is {service_exit_status!r}, expected '0'",
                )
            )

    service_start: dt.datetime | None = None
    raw_start = service_props.get("ExecMainStartTimestamp", "").strip()
    if not raw_start:
        errors.append(_error("service_start_missing", "service ExecMainStartTimestamp is empty"))
    else:
        try:
            service_start = parse_systemd_timestamp(raw_start)
        except ValueError as exc:
            errors.append(_error("service_timestamp_invalid", str(exc)))
    if service_start is not None:
        start_local = service_start.astimezone(CST)
        if start_local > local_now + dt.timedelta(seconds=5):
            errors.append(_error("service_start_in_future", "service start time is after the current time"))
        if require_recent and local_now - start_local > MAX_JOB_START_AGE:
            errors.append(_error("service_start_too_old", "service started too long before this check"))
        if trigger is not None:
            delta = abs((start_local - trigger.astimezone(CST)).total_seconds())
            if delta > TIMER_START_TOLERANCE.total_seconds():
                errors.append(
                    _error(
                        "timer_service_start_mismatch",
                        f"service started {delta:.3f}s from timer last trigger (tolerance "
                        f"{TIMER_START_TOLERANCE.total_seconds():.0f}s)",
                    )
                )

    invocation_id = service_props.get("InvocationID", "").strip()
    if not _INVOCATION_RE.match(invocation_id):
        errors.append(_error("service_invocation_id_invalid", "service InvocationID is missing or invalid"))
    env_invocation = str(environment.get("INVOCATION_ID", "")).strip()
    if require_process_invocation:
        if not env_invocation:
            errors.append(_error("missing_invocation_id_env", "process lacks systemd INVOCATION_ID"))
        elif invocation_id and env_invocation != invocation_id:
            errors.append(
                _error(
                    "invocation_id_mismatch",
                    f"process INVOCATION_ID {env_invocation!r} differs from service InvocationID {invocation_id!r}",
                )
            )
    env_trigger = str(environment.get("QP_TRIGGER", "")).strip()
    if env_trigger != "timer":
        errors.append(_error("trigger_env_not_timer", "process QP_TRIGGER is not timer"))
    service_environment = service_props.get("Environment", "")
    if not re.search(r"(?:^|\s)QP_TRIGGER=timer(?:\s|$)", service_environment):
        errors.append(_error("service_env_trigger_missing", "service environment lacks QP_TRIGGER=timer"))

    return {
        "format": SCHEDULE_PROVENANCE_FORMAT,
        "schema_version": SCHEDULE_PROVENANCE_SCHEMA_VERSION,
        "source": "systemd",
        "role": spec.role,
        "verified": not errors,
        "business_day": local_now.date().isoformat(),
        "timer_unit": spec.timer_unit,
        "timer_service_unit": spec.service_unit,
        "timer_last_trigger": trigger.astimezone(CST).isoformat() if trigger is not None else None,
        "timer_last_trigger_monotonic": timer_props.get("LastTriggerUSecMonotonic") or None,
        "timer_active_state": timer_props.get("ActiveState") or None,
        "timer_result": timer_props.get("Result") or None,
        "service_unit": spec.service_unit,
        "service_invocation_id": invocation_id or None,
        "service_exec_start": service_start.astimezone(CST).isoformat() if service_start is not None else None,
        "service_active_state": service_state or None,
        "service_result": service_result or None,
        "service_exec_main_status": service_exit_status or None,
        "service_environment_trigger": env_trigger or None,
        "checked_at": local_now.isoformat(),
        "errors": errors,
    }


def schedule_provenance_problems(
    evidence: Any,
    *,
    role: str,
    business_day: dt.date | str,
    now: dt.datetime | None = None,
    require_recent: bool = False,
) -> list[dict[str, str]]:
    """Validate a stored/provided provenance object against a role and business day."""

    if role not in ROLE_SPECS:
        raise ValueError(f"unknown schedule provenance role: {role!r}")
    spec = ROLE_SPECS[role]
    day = parse_date_text(business_day, field="business_day") if not isinstance(business_day, dt.date) else business_day
    errors: list[dict[str, str]] = []
    if not isinstance(evidence, Mapping):
        return [_error("schedule_provenance_missing", "schedule provenance must be an object")]
    if evidence.get("format") != SCHEDULE_PROVENANCE_FORMAT:
        errors.append(_error("schedule_provenance_format", "unexpected schedule provenance format"))
    if evidence.get("schema_version") != SCHEDULE_PROVENANCE_SCHEMA_VERSION:
        errors.append(_error("schedule_provenance_schema", "unexpected schedule provenance schema version"))
    if evidence.get("source") != "systemd":
        errors.append(_error("schedule_provenance_source", "schedule provenance source must be systemd"))
    if evidence.get("verified") is not True:
        errors.append(_error("schedule_provenance_unverified", "schedule provenance is not verified"))
    raw_errors = evidence.get("errors")
    if not isinstance(raw_errors, list) or raw_errors:
        errors.append(_error("schedule_provenance_errors", "verified schedule provenance carries errors"))
    if evidence.get("role") != spec.role:
        errors.append(_error("schedule_provenance_role", f"expected role {spec.role!r}"))
    if evidence.get("timer_unit") != spec.timer_unit:
        errors.append(_error("schedule_provenance_timer_unit", "unexpected timer unit"))
    if evidence.get("timer_service_unit") != spec.service_unit or evidence.get("service_unit") != spec.service_unit:
        errors.append(_error("schedule_provenance_service_unit", "unexpected service unit"))
    if evidence.get("business_day") != day.isoformat():
        errors.append(_error("schedule_provenance_business_day", "business_day does not match observed session"))

    trigger: dt.datetime | None = None
    try:
        trigger = parse_aware_timestamp(evidence.get("timer_last_trigger"), field="timer_last_trigger")
    except DualEngineInputError as exc:
        errors.append(_error("schedule_provenance_trigger", str(exc)))
    if trigger is not None:
        trigger_local = trigger.astimezone(CST)
        if trigger_local.date() != day:
            errors.append(_error("schedule_provenance_trigger_day", "timer trigger is not on the business day"))
        scheduled = _scheduled_datetime(day, spec.scheduled_time)
        if not (scheduled - SCHEDULE_EARLY_TOLERANCE <= trigger_local <= scheduled + SCHEDULE_LATE_TOLERANCE):
            errors.append(_error("schedule_provenance_trigger_window", "timer trigger is outside the schedule"))

    service_start: dt.datetime | None = None
    try:
        service_start = parse_aware_timestamp(evidence.get("service_exec_start"), field="service_exec_start")
    except DualEngineInputError as exc:
        errors.append(_error("schedule_provenance_service_start", str(exc)))
    if trigger is not None and service_start is not None:
        delta = abs((service_start.astimezone(CST) - trigger.astimezone(CST)).total_seconds())
        if delta > TIMER_START_TOLERANCE.total_seconds():
            errors.append(_error("schedule_provenance_start_offset", "service start does not match timer trigger"))

    invocation = evidence.get("service_invocation_id")
    if not isinstance(invocation, str) or not _INVOCATION_RE.match(invocation):
        errors.append(_error("schedule_provenance_invocation", "service invocation id is invalid"))
    stored_exit = evidence.get("service_exec_main_status")
    if stored_exit not in (None, "", "0"):
        errors.append(_error("schedule_provenance_service_exit", "service exit status is not a clean success"))
    stored_result = evidence.get("service_result")
    if stored_result not in (None, "", "success"):
        errors.append(_error("schedule_provenance_service_result", "service Result is not success"))
    checked_at: dt.datetime | None = None
    try:
        checked_at = parse_aware_timestamp(evidence.get("checked_at"), field="checked_at")
    except DualEngineInputError as exc:
        errors.append(_error("schedule_provenance_checked_at", str(exc)))
    reference_now = (now_cst() if now is None else now).astimezone(CST)
    if checked_at is not None and checked_at > reference_now + dt.timedelta(seconds=5):
        errors.append(_error("schedule_provenance_checked_in_future", "provenance check time is in the future"))
    if require_recent and service_start is not None:
        start_local = service_start.astimezone(CST)
        if reference_now - start_local > MAX_JOB_START_AGE:
            errors.append(_error("schedule_provenance_stale", "service start is older than the job window"))
    return errors


def freeze_receipt_problems(
    receipt: Any,
    *,
    business_day: dt.date | str,
    freeze_evidence: Mapping[str, Any] | None = None,
    manifest: Mapping[str, Any] | None = None,
    manifest_sha256: str | None = None,
) -> list[dict[str, str]]:
    """Validate the freeze job's application receipt (ops.job_run) against the schedule evidence."""

    day = parse_date_text(business_day, field="business_day") if not isinstance(business_day, dt.date) else business_day
    if not isinstance(receipt, Mapping):
        return [_error("freeze_receipt_missing", "no application receipt exists for the freeze job")]
    errors: list[dict[str, str]] = []
    job_name = receipt.get("job_name")
    if job_name != "research.freeze_daily":
        errors.append(_error("freeze_receipt_job_mismatch", f"receipt job_name is {job_name!r}"))
    trigger = receipt.get("trigger")
    if trigger != "timer":
        errors.append(_error("freeze_receipt_trigger", f"freeze job receipt trigger is {trigger!r}, expected 'timer'"))
    status = receipt.get("status")
    if status != "succeeded":
        errors.append(_error("freeze_receipt_status", f"freeze job receipt status is {status!r}, expected 'succeeded'"))
    result = receipt.get("result")
    if not isinstance(result, Mapping):
        errors.append(_error("freeze_receipt_result_missing", "freeze job receipt has no result object"))
        return errors
    if result.get("ok") is not True:
        errors.append(_error("freeze_receipt_result_not_ok", f"freeze job result.ok is {result.get('ok')!r}"))
    if result.get("skipped") not in (None, "", False):
        errors.append(_error("freeze_receipt_skipped", f"freeze job result is skipped: {result.get('skipped')!r}"))
    receipt_provenance = result.get("schedule_provenance")
    if not isinstance(receipt_provenance, Mapping):
        errors.append(_error("freeze_receipt_provenance_missing", "freeze job receipt lacks schedule_provenance"))
    else:
        if receipt_provenance.get("business_day") != day.isoformat():
            errors.append(
                _error(
                    "freeze_receipt_business_day",
                    "freeze job receipt provenance business_day does not match the frozen session",
                )
            )
        for item in schedule_provenance_problems(receipt_provenance, role="freeze", business_day=day):
            errors.append(_error("freeze_receipt_provenance_invalid", f"{item['code']}: {item['message']}"))
        if freeze_evidence is not None:
            for field in ("business_day", "timer_last_trigger", "service_invocation_id", "service_exec_start"):
                if receipt_provenance.get(field) != freeze_evidence.get(field):
                    code = (
                        "freeze_receipt_invocation_mismatch"
                        if field == "service_invocation_id"
                        else "freeze_receipt_provenance_mismatch"
                    )
                    errors.append(
                        _error(code, f"freeze job receipt {field} differs from the systemd freeze timer evidence")
                    )
    if str(result.get("as_of") or "") != day.isoformat():
        errors.append(_error("freeze_receipt_business_day", "freeze job receipt as_of does not match business day"))
    if str(result.get("date") or "") != day.isoformat():
        errors.append(_error("freeze_receipt_business_day", "freeze job receipt date does not match business day"))
    if manifest is not None:
        for field in ("dataset_id", "content_sha256"):
            if result.get(field) != manifest.get(field):
                errors.append(
                    _error(
                        "freeze_receipt_dataset_mismatch",
                        f"freeze job receipt {field} differs from the frozen dataset identity",
                    )
                )
        if manifest_sha256 is not None and result.get("manifest_sha256") != manifest_sha256:
            errors.append(
                _error(
                    "freeze_receipt_dataset_mismatch",
                    "freeze job receipt manifest_sha256 differs from the frozen dataset identity",
                )
            )
    return errors


def verify_natural_dataset_provenance(
    handle: Any,
    *,
    business_day: dt.date | str,
    now: dt.datetime | None = None,
    freeze_evidence: Mapping[str, Any] | None = None,
    freeze_receipt: Mapping[str, Any] | None = None,
    require_freeze_receipt: bool = False,
) -> dict[str, Any]:
    """Check that a frozen natural dataset was built by a verified freeze timer run."""

    day = parse_date_text(business_day, field="business_day") if not isinstance(business_day, dt.date) else business_day
    errors: list[dict[str, str]] = []
    manifest = getattr(handle, "manifest", None)
    if not isinstance(manifest, Mapping):
        return {"ok": False, "errors": [_error("dataset_manifest_missing", "frozen dataset has no manifest")]}
    parameters = manifest.get("parameters")
    window = parameters.get("research_window") if isinstance(parameters, Mapping) else None
    if not isinstance(window, Mapping) or str(window.get("end")) != day.isoformat():
        errors.append(_error("dataset_window_end_mismatch", "dataset research window does not end on business_day"))
    code_version = manifest.get("code_version")
    if not isinstance(code_version, Mapping):
        return {"ok": False, "errors": [*errors, _error("dataset_provenance_missing", "manifest lacks code_version")]}
    stored = code_version.get("schedule_provenance")
    if not isinstance(stored, Mapping):
        errors.append(
            _error(
                "dataset_provenance_missing", "frozen dataset was not built with verified freeze schedule provenance"
            )
        )
        return {"ok": False, "errors": errors}
    for item in schedule_provenance_problems(stored, role="freeze", business_day=day, now=now):
        errors.append(_error("dataset_provenance_invalid", f"{item['code']}: {item['message']}"))
    if freeze_evidence is not None:
        if freeze_evidence.get("verified") is not True:
            errors.append(_error("freeze_timer_unverified", "freeze timer evidence is not verified"))
        for field in ("business_day", "timer_last_trigger", "service_invocation_id", "service_exec_start"):
            if stored.get(field) != freeze_evidence.get(field):
                errors.append(
                    _error(
                        "dataset_freeze_trigger_mismatch",
                        f"dataset provenance {field} differs from the systemd freeze timer evidence",
                    )
                )
    if require_freeze_receipt or freeze_receipt is not None:
        for item in freeze_receipt_problems(
            freeze_receipt,
            business_day=day,
            freeze_evidence=freeze_evidence,
            manifest=manifest,
            manifest_sha256=getattr(handle, "manifest_sha256", None),
        ):
            errors.append(_error("dataset_receipt_invalid", f"{item['code']}: {item['message']}"))
    return {
        "ok": not errors,
        "errors": errors,
        "dataset_id": manifest.get("dataset_id"),
        "schedule_provenance": dict(stored),
    }
