"""Read-only delivery-state view for ``notify.outbox``.

When Telegram is unavailable the operator needs three different answers, not one
generic ``failed``:

* ``delivered`` - Telegram returned a message id (provider accepted the send);
* ``receipt_unknown`` - the POST may have reached Telegram but no confirmed
  response was recorded (``delivery_unknown``, interrupted worker, legacy
  ambiguous network/5xx detail).  This state is never auto-resent;
* ``confirmed_not_delivered`` - every attempt failed before acceptance or a
  permanent API rejection was recorded.

The original ``delivery_attempt`` rows are returned verbatim.  Classification
does not update, delete or resend any outbox row.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from qp.models.notify import DeliveryAttempt, Outbox

DELIVERY_STATES: tuple[str, ...] = (
    "delivered",
    "receipt_unknown",
    "confirmed_not_delivered",
    "pending",
    "shadowed",
    "unknown",
)
STATE_LABELS = {
    "delivered": "已送达",
    "receipt_unknown": "回执不明",
    "confirmed_not_delivered": "确认未送达",
    "pending": "待发送",
    "shadowed": "影子（未发送）",
    "unknown": "未知",
}
RETRY_POLICIES = {
    "delivered": "not_applicable",
    "receipt_unknown": "never_auto_resend_unknown_receipt",
    "confirmed_not_delivered": "terminal_no_auto_retry",
    "pending": "notify_send_retry_budget",
    "shadowed": "not_applicable",
    "unknown": "manual_review",
}
CST = dt.timezone(dt.timedelta(hours=8))


def _iso(value: dt.datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _detail(attempt: DeliveryAttempt) -> dict[str, Any]:
    return attempt.detail if isinstance(attempt.detail, dict) else {}


def _is_ambiguous_attempt(attempt: DeliveryAttempt) -> bool:
    """An attempt that may have reached Telegram but cannot prove delivery.

    ``network_error``/``bad_response`` and 5xx are only ambiguous for legacy
    attempts that predate ``send_job_run_id``.  New pre-send failures carry that
    marker and are confirmed not delivered.  Explicit ``delivery_unknown`` is
    always ambiguous.
    """
    if attempt.ok is True:
        return False
    detail = _detail(attempt)
    error = str(detail.get("error") or "")
    if error == "delivery_unknown":
        return True
    if detail.get("send_job_run_id") is None and (
        error in {"network_error", "bad_response"} or error.startswith(("http_5", "api_5"))
    ):
        return True
    return False


def _attempt_view(attempt: DeliveryAttempt) -> dict[str, Any]:
    detail = _detail(attempt)
    return {
        "id": attempt.id,
        "at": _iso(attempt.at),
        "mode": attempt.mode,
        "ok": attempt.ok,
        "attempt": detail.get("attempt"),
        "error": detail.get("error"),
        "retryable": detail.get("retryable"),
        "status_code": detail.get("status_code"),
        "message_id": detail.get("message_id"),
        "detail": detail.get("detail"),
        "raw_detail": detail,
    }


def classify_delivery(outbox: Outbox, attempts: Sequence[DeliveryAttempt]) -> str:
    """Return one of :data:`DELIVERY_STATES` from stored evidence."""

    if outbox.mode != "live":
        if outbox.status in ("pending", "sending", "shadowed"):
            return "shadowed"
        return "unknown"
    if outbox.status == "sent" or any(attempt.ok is True for attempt in attempts):
        return "delivered"
    if outbox.status == "sending":
        # The worker may have written the POST and died before recording a response.
        return "receipt_unknown"
    if outbox.send_result == "failed:delivery_unknown":
        return "receipt_unknown"
    if any(_is_ambiguous_attempt(attempt) for attempt in attempts):
        return "receipt_unknown"
    if outbox.status == "pending":
        # A retryable pre-send failure stays pending until the attempt budget is used.
        return "pending"
    if outbox.status == "failed" or any(attempt.ok is False for attempt in attempts):
        if not attempts and not outbox.send_result:
            return "unknown"
        return "confirmed_not_delivered"
    return "unknown"


def _state_reason(outbox: Outbox, attempts: Sequence[DeliveryAttempt], state: str) -> str:
    if state == "delivered":
        for attempt in reversed(attempts):
            detail = _detail(attempt)
            if attempt.ok is True and detail.get("message_id") is not None:
                return f"message_id:{detail['message_id']}"
        return "send_confirmed"
    if state == "receipt_unknown":
        ambiguous = [attempt for attempt in attempts if _is_ambiguous_attempt(attempt)]
        if ambiguous:
            detail = _detail(ambiguous[-1])
            return str(detail.get("error") or detail.get("detail") or "delivery_unknown")
        if outbox.status == "sending":
            return "worker_interrupted"
        return "delivery_unknown"
    if state == "confirmed_not_delivered":
        for attempt in reversed(attempts):
            detail = _detail(attempt)
            if attempt.ok is False and detail.get("error"):
                return str(detail["error"])
        return "attempt_failed"
    if state == "pending":
        return "awaiting_send"
    if state == "shadowed":
        return "shadow_mode_not_sent"
    return "no_attempt_evidence"


def _message_id(attempts: Sequence[DeliveryAttempt]) -> int | None:
    for attempt in reversed(attempts):
        detail = _detail(attempt)
        value = detail.get("message_id")
        if attempt.ok is True and type(value) is int:
            return value
    return None


def outbox_view(outbox: Outbox, attempts: Sequence[DeliveryAttempt]) -> dict[str, Any]:
    ordered = sorted(attempts, key=lambda attempt: (attempt.at, attempt.id))
    state = classify_delivery(outbox, ordered)
    attempt_views = [_attempt_view(attempt) for attempt in ordered]
    ambiguous = sum(1 for attempt in ordered if _is_ambiguous_attempt(attempt))
    failures = sum(1 for attempt in ordered if attempt.ok is False)
    successes = sum(1 for attempt in ordered if attempt.ok is True)
    last_error = next((view["error"] for view in reversed(attempt_views) if view["error"]), None)
    return {
        "id": outbox.id,
        "dedup_key": outbox.dedup_key,
        "subject": outbox.subject,
        "channel": outbox.channel,
        "recipient": outbox.recipient,
        "mode": outbox.mode,
        "status": outbox.status,
        "send_result": outbox.send_result,
        "receipt_status": outbox.receipt_status or "unknown",
        "created_at": _iso(outbox.created_at),
        "processed_at": _iso(outbox.processed_at),
        "delivery_state": state,
        "state_label": STATE_LABELS[state],
        "state_reason": _state_reason(outbox, ordered, state),
        "retry_policy": RETRY_POLICIES[state],
        "auto_retry_allowed": state == "pending",
        "message_id": _message_id(ordered),
        "last_error": last_error,
        "attempt_count": len(ordered),
        "failed_attempts": failures,
        "successful_attempts": successes,
        "ambiguous_attempts": ambiguous,
        "attempts": attempt_views,
    }


def _attempts_by_outbox(session: Session, outbox_ids: Sequence[int]) -> dict[int, list[DeliveryAttempt]]:
    grouped: dict[int, list[DeliveryAttempt]] = {}
    if not outbox_ids:
        return grouped
    for attempt in session.scalars(
        select(DeliveryAttempt)
        .where(DeliveryAttempt.outbox_id.in_(outbox_ids))
        .order_by(DeliveryAttempt.at, DeliveryAttempt.id)
    ):
        grouped.setdefault(attempt.outbox_id, []).append(attempt)
    return grouped


def report(
    session: Session,
    *,
    limit: int = 50,
    state: str | None = None,
    scan: int = 500,
) -> dict[str, Any]:
    """Return counts and rows for the operator delivery view.

    Counts cover the most recent ``scan`` outbox rows; ``rows`` is capped at
    ``limit`` after the optional state filter.
    """
    if state is not None and state not in DELIVERY_STATES:
        raise ValueError(f"unknown delivery state: {state}")
    if limit < 1 or limit > 200:
        raise ValueError("limit must be between 1 and 200")
    if scan < limit or scan > 2000:
        raise ValueError("scan must be between limit and 2000")
    outboxes = list(session.scalars(select(Outbox).order_by(Outbox.id.desc()).limit(scan)))
    attempts = _attempts_by_outbox(session, [outbox.id for outbox in outboxes])
    views = [outbox_view(outbox, attempts.get(outbox.id, [])) for outbox in outboxes]
    counts = Counter(view["delivery_state"] for view in views)
    if state is not None:
        views = [view for view in views if view["delivery_state"] == state]
    return {
        "read_only": True,
        "generated_at": dt.datetime.now(CST).isoformat(timespec="seconds"),
        "window": {"scanned": len(outboxes), "limit": limit, "state": state},
        "counts": {name: counts.get(name, 0) for name in DELIVERY_STATES},
        "rows": views[:limit],
    }


def counts(session: Session, *, scan: int = 500) -> dict[str, int]:
    """State counts for the health card, without returning attempt payloads."""
    outboxes = list(session.scalars(select(Outbox).order_by(Outbox.id.desc()).limit(scan)))
    attempts = _attempts_by_outbox(session, [outbox.id for outbox in outboxes])
    result = Counter(classify_delivery(outbox, attempts.get(outbox.id, [])) for outbox in outboxes)
    return {name: result.get(name, 0) for name in DELIVERY_STATES}
