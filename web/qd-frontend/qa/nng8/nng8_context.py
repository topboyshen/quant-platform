"""Archived DTO projection and error type. The HTTP client and account configuration are omitted."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime

CONTRACT = "workbench.nng8.v1"
TOP_FIELDS = {
    "contract_version",
    "source",
    "captured_at",
    "observed_at",
    "snapshot_stale",
    "status",
    "reports",
    "data_quality",
    "delivery",
    "services",
    "calibration",
    "issues",
    "limitations",
    "sync",
}
ROW_FIELDS = {
    "reports": {
        "id",
        "title",
        "report_date",
        "generated_at",
        "data_cutoff",
        "source_time",
        "evidence_cutoff",
        "status",
        "publication_gate",
        "review_status",
        "conclusion",
        "risks",
        "blocks",
        "body_block_count",
        "body_truncated",
        "content_sha256",
        "source",
        "body_complete",
        "truncation_reasons",
        "content_contract",
        "preview",
        "data_mode",
        "freshness",
        "source_report_sha256",
    },
    "delivery": {"id", "label", "status", "source_time", "limitations"},
    "services": {"id", "label", "status", "last_run", "next_run"},
    "calibration": {
        "id",
        "label",
        "runtime_mode",
        "status",
        "nominal",
        "observed",
        "pending_review",
        "formal",
        "limitations",
    },
    "issues": {"source", "code", "message"},
}
QUALITY_FIELDS = {
    "status",
    "source_time",
    "active_contract",
    "market_date",
    "current_run_status",
    "full_snapshot",
    "eligible",
    "valid",
    "invalid",
    "counts_scope",
    "counts_contract",
    "counts_target_date",
    "historical_issue_dates",
    "limitations",
}
STATES = {
    "ok",
    "pass",
    "partial",
    "failed",
    "stale",
    "unknown",
    "unavailable",
    "insufficient",
    "blocked",
    "skipped",
    "running",
}
COUNT_FIELDS = {"eligible", "valid", "invalid", "nominal", "observed", "pending_review", "formal", "body_block_count"}
TEXT_LIST_FIELDS = {"conclusion", "risks", "limitations", "historical_issue_dates", "truncation_reasons"}
SYNC_FIELDS = {
    "status",
    "reason_code",
    "started_at",
    "finished_at",
    "last_success_at",
    "consecutive_failures",
    "bundle_sha256",
    "writer_version",
}
SYNC_ERRORS = {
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
SYNC_UNKNOWN_REASONS = SYNC_ERRORS | {
    "missing",
    "invalid",
    "generation_mismatch",
    "health_stale",
    "attempt_overdue",
    "not_configured",
}
SYNC_WRITER = "nng8.sync-writer.v1"


def _unknown_sync(reason):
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


def _sync_instant(value):
    if (
        not isinstance(value, str)
        or len(value) > 80
        or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)", value
        )
    ):
        raise ValueError("invalid sync")
    return datetime.fromisoformat(value).astimezone(UTC)


def _project_sync(row, now=None):
    """Malformed optional health must not discard an otherwise usable report."""
    try:
        if not isinstance(row, dict) or set(row) != SYNC_FIELDS:
            raise ValueError("invalid sync")
        state, reason = row["status"], row["reason_code"]
        if not isinstance(state, str) or state not in {"success", "running", "failed", "unknown"}:
            raise ValueError("invalid sync")
        if reason is not None and (not isinstance(reason, str) or reason not in SYNC_UNKNOWN_REASONS):
            raise ValueError("invalid sync")
        if state in {"success", "running"} and reason is not None:
            raise ValueError("invalid sync")
        if state == "failed" and reason not in SYNC_ERRORS or state == "unknown" and reason not in SYNC_UNKNOWN_REASONS:
            raise ValueError("invalid sync")
        metadata = SYNC_FIELDS - {"status", "reason_code"}
        if state == "unknown" and all(row[key] is None for key in metadata):
            return _unknown_sync(reason)
        if row["writer_version"] != SYNC_WRITER:
            raise ValueError("invalid sync")
        checksum, count = row["bundle_sha256"], row["consecutive_failures"]
        if not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-f]{64}", checksum):
            raise ValueError("invalid sync")
        if type(count) is not int or not 0 <= count <= 10**9:
            raise ValueError("invalid sync")
        stamps = {
            key: _sync_instant(row[key]) if row[key] is not None else None
            for key in ("started_at", "finished_at", "last_success_at")
        }
        now = now or datetime.now(UTC)
        if any((stamp - now).total_seconds() > 5 for stamp in stamps.values() if stamp):
            raise ValueError("invalid sync")
        started, finished, success = (stamps[key] for key in ("started_at", "finished_at", "last_success_at"))
        if started is None or finished is not None and finished < started:
            raise ValueError("invalid sync")
        if state == "success":
            if finished is None or success != finished or count != 0:
                raise ValueError("invalid sync")
        elif success is not None and success > started:
            raise ValueError("invalid sync")
        if state == "running" and finished is not None or state == "failed" and (finished is None or count == 0):
            raise ValueError("invalid sync")
        if state == "running" and (now - started).total_seconds() > 60:
            return _unknown_sync("attempt_overdue")
        if (now - (finished or started)).total_seconds() > 600:
            return _unknown_sync("health_stale")
        result = {key: row[key] for key in SYNC_FIELDS}
        result.update({key: stamp.isoformat() if stamp else None for key, stamp in stamps.items()})
        return result
    except (TypeError, ValueError, OverflowError, RecursionError):
        return _unknown_sync("invalid")


@dataclass(frozen=True)
class WorkbenchContextError(Exception):
    """A bounded, user-safe failure returned by the workbench adapter."""

    code: str
    message: str
    http_status: int = 502
    retriable: bool = True

    def __str__(self) -> str:
        return self.message


def _invalid():
    return WorkbenchContextError("nng8_invalid_contract", "External evidence unavailable", 503, False)


def _fields(row, allowed):
    """Permit only bounded JSON scalar leaves, never arbitrary nested objects."""
    result = {}
    for key in allowed:
        if key not in row:
            continue
        value = row[key]
        if key == "blocks":
            continue
        if key in COUNT_FIELDS:
            if value is not None and (type(value) is not int or not 0 <= value <= 10**9):
                raise _invalid()
        elif key in {"full_snapshot", "body_truncated", "body_complete"}:
            if value is not None and type(value) is not bool:
                raise _invalid()
        elif key in TEXT_LIST_FIELDS:
            limit = 64 if key == "historical_issue_dates" else 16
            if (
                not isinstance(value, list)
                or len(value) > limit
                or any(not isinstance(item, str) or len(item) > 500 for item in value)
            ):
                raise _invalid()
        elif value is not None and (not isinstance(value, str) or len(value) > (4000 if key == "text" else 2000)):
            raise _invalid()
        if key in {"status", "current_run_status"} and value not in STATES:
            raise _invalid()
        if key == "runtime_mode" and value not in {"RUNNING", "FROZEN", "UNKNOWN"}:
            raise _invalid()
        result[key] = value
    return result


def project_dto(payload):
    """Never relay arbitrary upstream keys, source paths, or debug metadata."""
    if not isinstance(payload, dict) or payload.get("contract_version") != CONTRACT or payload.get("source") != "nng8":
        raise _invalid()
    value = {key: payload[key] for key in TOP_FIELDS if key in payload}
    required = TOP_FIELDS - {"limitations", "sync"}
    if not required.issubset(value) or not isinstance(value.get("data_quality"), dict):
        raise _invalid()
    if (
        type(value.get("snapshot_stale")) is not bool
        or not isinstance(value.get("status"), str)
        or value.get("status") not in STATES
    ):
        raise _invalid()
    for key in ("captured_at", "observed_at"):
        if not isinstance(value.get(key), str) or len(value[key]) > 80:
            raise _invalid()
    value["limitations"] = _fields(value, {"limitations"}).get("limitations", [])
    value["sync"] = _project_sync(payload["sync"]) if "sync" in payload else _unknown_sync("not_configured")
    value["data_quality"] = _fields(value["data_quality"], QUALITY_FIELDS)
    for group, fields in ROW_FIELDS.items():
        rows = value.get(group)
        if not isinstance(rows, list) or len(rows) > 100 or any(not isinstance(row, dict) for row in rows):
            raise _invalid()
        value[group] = [_fields(row, fields) for row in rows]
    for report, raw in zip(value["reports"], payload["reports"], strict=True):
        blocks = raw.get("blocks", [])
        if not isinstance(blocks, list) or len(blocks) > 240 or any(not isinstance(block, dict) for block in blocks):
            raise _invalid()
        report["blocks"] = [_fields(block, {"heading", "text"}) for block in blocks]
        if (
            sum(len(block.get("text") or "") for block in report["blocks"]) > 180000
            or sum(len((block.get("text") or "").encode("utf-8")) for block in report["blocks"]) > 180000
            or len(
                json.dumps(report["blocks"], ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
            )
            > 200000
        ):
            raise _invalid()
        if report.get("content_contract") == "nng8.report-text.v2":
            provided_sha = hashlib.sha256(
                json.dumps(
                    report["blocks"], ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
                ).encode("utf-8")
            ).hexdigest()
            if report.get("content_sha256") != provided_sha:
                raise _invalid()
            if report.get("body_complete") is True and (
                report.get("body_truncated") is not False
                or report.get("truncation_reasons") != []
                or report.get("body_block_count") != len(report["blocks"])
            ):
                raise _invalid()
    return value
