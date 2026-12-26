"""A bounded, generation-bound public sync observation, independent of business state."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

MAX_BYTES = 8192
HEALTH_SECONDS = 10 * 60
RUNNING_SECONDS = 60
FUTURE_SECONDS = 5
SCHEMA = "nng8.sync-health.v1"
WRITER_VERSION = "nng8.sync-writer.v1"
ERROR_CODES = frozenset(
    {
        "transport_failed",
        "timeout",
        "size_limit",
        "invalid_bundle",
        "replay",
        "capture_conflict",
        "source_time_regressed",
        "publication_failed",
        "receipt_failed",
        "interrupted",
        "unknown",
    }
)
FIELDS = frozenset(
    {
        "schema",
        "writer_version",
        "attempt_id",
        "status",
        "started_at",
        "finished_at",
        "last_success_at",
        "bundle_sha256",
        "captured_at",
        "consecutive_failures",
        "error_code",
    }
)


def unknown(reason):
    return {
        "status": "unknown",
        "reason_code": reason,
        "started_at": None,
        "finished_at": None,
        "last_success_at": None,
        "consecutive_failures": None,
        "bundle_sha256": None,
        "writer_version": None,
    }


def _instant(value):
    if (
        not isinstance(value, str)
        or len(value) > 80
        or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)", value
        )
    ):
        raise ValueError("invalid health")
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError("invalid health")
    return result.astimezone(UTC)


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("invalid health")
        result[key] = value
    return result


def _invalid_constant(_value):
    raise ValueError("invalid health")


def normalize_health(raw, bundle_sha256, captured_at, now):
    """Validate before projecting; no caller-supplied messages or paths survive."""
    try:
        if not isinstance(raw, bytes) or len(raw) > MAX_BYTES or now.tzinfo is None:
            raise ValueError("invalid health")
        row = json.loads(raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_invalid_constant)
        if not isinstance(row, dict) or set(row) != FIELDS or row["schema"] != SCHEMA:
            raise ValueError("invalid health")
        if (
            row["writer_version"] != WRITER_VERSION
            or not isinstance(row["attempt_id"], str)
            or not re.fullmatch(r"[0-9a-f]{32}", row["attempt_id"])
        ):
            raise ValueError("invalid health")
        state, error, count = row["status"], row["error_code"], row["consecutive_failures"]
        if not isinstance(state, str) or state not in {"success", "running", "failed", "unknown"}:
            raise ValueError("invalid health")
        if error is not None and (not isinstance(error, str) or error not in ERROR_CODES):
            raise ValueError("invalid health")
        if type(count) is not int or not 0 <= count <= 10**9:
            raise ValueError("invalid health")
        stamps = {
            key: _instant(row[key]) if row[key] is not None else None
            for key in ("started_at", "finished_at", "last_success_at", "captured_at")
        }
        now = now.astimezone(UTC)
        if any((value - now).total_seconds() > FUTURE_SECONDS for value in stamps.values() if value):
            raise ValueError("invalid health")
        started, finished, success, captured = (
            stamps[key] for key in ("started_at", "finished_at", "last_success_at", "captured_at")
        )
        checksum = row["bundle_sha256"]
        if checksum is not None and (not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-f]{64}", checksum)):
            raise ValueError("invalid health")
        if (
            started is None
            or (finished is not None and finished < started)
            or ((checksum is None) != (captured is None))
        ):
            raise ValueError("invalid health")
        # Capture originates on the exporter host; operation times use the writer
        # host. Apply only their documented cross-host clock tolerance here.
        if captured and (captured - (finished or started)).total_seconds() > FUTURE_SECONDS:
            raise ValueError("invalid health")
        if state == "success":
            if finished is None or success != finished or checksum is None or error is not None or count != 0:
                raise ValueError("invalid health")
        else:
            if success is not None and success > started:
                raise ValueError("invalid health")
            if (
                state in {"running", "failed"}
                and success is not None
                and (captured is None or (captured - success).total_seconds() > FUTURE_SECONDS)
            ):
                raise ValueError("invalid health")
            if state == "running" and (finished is not None or error is not None):
                raise ValueError("invalid health")
            if state == "failed" and (finished is None or error is None or count == 0):
                raise ValueError("invalid health")
        if checksum != bundle_sha256 or captured != _instant(captured_at):
            return unknown("generation_mismatch")
        if state == "running" and (now - started).total_seconds() > RUNNING_SECONDS:
            return unknown("attempt_overdue")
        if (now - (finished or started)).total_seconds() > HEALTH_SECONDS:
            return unknown("health_stale")
        return {
            "status": state,
            "reason_code": (error or "unknown") if state in {"failed", "unknown"} else None,
            "started_at": started.isoformat(),
            "finished_at": finished.isoformat() if finished else None,
            "last_success_at": success.isoformat() if success else None,
            "consecutive_failures": count,
            "bundle_sha256": checksum,
            "writer_version": WRITER_VERSION,
        }
    except (ValueError, TypeError, UnicodeError, OverflowError, RecursionError):
        return unknown("invalid")


def load_sync_health(path, bundle_sha256, captured_at, now, read_bytes):
    if not path:
        return unknown("not_configured")
    try:
        raw = read_bytes(path, MAX_BYTES)
    except FileNotFoundError:
        return unknown("missing")
    except (OSError, ValueError, TypeError, OverflowError):
        return unknown("invalid")
    return normalize_health(raw, bundle_sha256, captured_at, now)
