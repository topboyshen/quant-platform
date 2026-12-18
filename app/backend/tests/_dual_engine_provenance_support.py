"""Synthetic schedule provenance fixtures for dual-engine tests (no systemd)."""

from __future__ import annotations

import datetime as dt

from qp.research.dualengine.common import CST
from qp.research.dualengine.provenance import (
    ROLE_SPECS,
    SCHEDULE_PROVENANCE_FORMAT,
    SCHEDULE_PROVENANCE_SCHEMA_VERSION,
)


def make_provenance(
    day: dt.date,
    *,
    role: str = "dual",
    invocation_id: str | None = None,
) -> dict:
    spec = ROLE_SPECS[role]
    trigger = dt.datetime.combine(day, spec.scheduled_time, tzinfo=CST) + dt.timedelta(seconds=1)
    started = trigger + dt.timedelta(milliseconds=200)
    checked = trigger + dt.timedelta(seconds=2)
    invocation = invocation_id or ("a" if role == "dual" else "c") * 32
    return {
        "format": SCHEDULE_PROVENANCE_FORMAT,
        "schema_version": SCHEDULE_PROVENANCE_SCHEMA_VERSION,
        "source": "systemd",
        "role": role,
        "verified": True,
        "business_day": day.isoformat(),
        "timer_unit": spec.timer_unit,
        "timer_service_unit": spec.service_unit,
        "timer_last_trigger": trigger.isoformat(),
        "timer_last_trigger_monotonic": "123456",
        "timer_active_state": "active",
        "timer_result": "success",
        "service_unit": spec.service_unit,
        "service_invocation_id": invocation,
        "service_exec_start": started.isoformat(),
        "service_environment_trigger": "timer",
        "checked_at": checked.isoformat(),
        "errors": [],
    }
