"""Read effective qp timer settings, including drop-ins, without reloading units."""

from __future__ import annotations

import datetime as dt
import re
import subprocess
from dataclasses import dataclass

from qp.jobs import JOBS
from qp.models.ops import JobDef


@dataclass(frozen=True)
class Timer:
    active: bool
    calendars: tuple[str, ...]
    next_at: dt.datetime | None


def _parse_timers(output: str) -> dict[str, list[Timer]]:
    timers: dict[str, list[Timer]] = {}
    for block in output.split("\n\n"):
        fields = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        job = re.fullmatch(r"qp-job@([a-zA-Z0-9_.-]+)\.service", fields.get("Unit", ""))
        if not job or not re.fullmatch(r"qp-[^.]+\.timer", fields.get("Id", "")):
            continue
        # systemctl prints one line per OnCalendar, often in reverse order.
        calendars = re.findall(r"^TimersCalendar=\{ OnCalendar=(.+?) ; next_elapse=", block, re.MULTILINE)
        active = fields.get("ActiveState") == "active"
        stamp = fields.get("NextElapseUSecRealtime", "")
        next_at = None
        if active and stamp.endswith(" UTC"):
            try:
                next_at = dt.datetime.fromisoformat(stamp[4:-4]).replace(tzinfo=dt.UTC)
            except ValueError:
                pass  # Never guess a time when the manager reports no usable next elapse.
        timers.setdefault(job[1], []).append(Timer(active, tuple(calendars), next_at))
    return timers


def read_timers() -> dict[str, list[Timer]]:
    """One bounded, unprivileged query per authenticated jobs request."""
    try:
        result = subprocess.run(
            [
                "/usr/bin/systemctl",
                "show",
                "qp-*.timer",
                "--property=Id,Unit,ActiveState,TimersCalendar,NextElapseUSecRealtime",
                "--no-pager",
            ],
            env={"LC_ALL": "C", "TZ": "UTC", "PATH": "/usr/bin:/bin"},
            timeout=1,
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return {}
    return _parse_timers(result.stdout)


def _label(calendars: list[str]) -> str:
    for prefix, day in (("Mon..Fri ", "周一至周五"), ("", "每天")):
        pattern = re.compile(re.escape(prefix + "*-*-* ") + r"(\d\d:\d\d):00 Asia/Shanghai")
        slots = [m[1] for value in calendars if (m := pattern.fullmatch(value))]
        if slots and len(slots) == len(calendars):
            return day + " " + "、".join(slots)
    return " · ".join(calendars) or "无日历计划"


def schedule(job: JobDef, timers: list[Timer] | None) -> dict:
    if not timers:
        # Persisted definitions may predate an upgrade. Do not sync on a read.
        spec = JOBS.get(job.name)
        hint = spec.schedule_hint if spec else job.schedule_hint
        return {"schedule_hint": hint, "schedule_source": "reference", "next_scheduled_at": None}
    active = [timer for timer in timers if timer.active]
    calendars = sorted({value for timer in active or timers for value in timer.calendars})
    return {
        "schedule_hint": _label(calendars),
        "schedule_source": "systemd" if active else "inactive",
        "next_scheduled_at": min((t.next_at for t in active if t.next_at), default=None),
    }
