"""Ops delivery states: delivered / receipt unknown / confirmed not delivered."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from qp.jobs import run_job
from qp.models.notify import DeliveryAttempt, Outbox
from qp.models.ops import Alert
from qp.notify.delivery_state import classify_delivery, counts, outbox_view, report
from qp.notify.telegram import TelegramError, TelegramSender

NOW = dt.datetime(2026, 12, 6, 16, 0, tzinfo=dt.UTC)


def _outbox(key: str, *, mode: str = "live", status: str = "pending", send_result: str | None = None) -> Outbox:
    return Outbox(
        channel="telegram",
        recipient="signals",
        dedup_key=key,
        subject="EOD 日报",
        body="daily report",
        mode=mode,
        status=status,
        send_result=send_result,
    )


def _attempt(
    *,
    ok: bool | None,
    error: str | None = None,
    message_id: int | None = None,
    send_job_run_id: int | None = 1,
) -> DeliveryAttempt:
    detail: dict = {"attempt": 1}
    if error is not None:
        detail["error"] = error
    if message_id is not None:
        detail["message_id"] = message_id
    if send_job_run_id is not None:
        detail["send_job_run_id"] = send_job_run_id
    return DeliveryAttempt(outbox_id=1, mode="live", ok=ok, at=NOW, detail=detail)


def test_classification_distinguishes_three_operator_states():
    delivered = _outbox("state:delivered", status="sent", send_result="sent")
    delivered_attempt = _attempt(ok=True, message_id=501)
    assert classify_delivery(delivered, [delivered_attempt]) == "delivered"
    assert outbox_view(delivered, [delivered_attempt])["state_label"] == "已送达"

    unknown = _outbox("state:unknown", status="failed", send_result="failed:delivery_unknown")
    unknown_attempt = _attempt(ok=None, error="delivery_unknown")
    assert classify_delivery(unknown, [unknown_attempt]) == "receipt_unknown"
    view = outbox_view(unknown, [unknown_attempt])
    assert view["state_label"] == "回执不明"
    assert view["auto_retry_allowed"] is False
    assert view["retry_policy"] == "never_auto_resend_unknown_receipt"
    assert view["attempts"][0]["raw_detail"]["error"] == "delivery_unknown"

    not_delivered = _outbox("state:not-delivered", status="failed", send_result="failed:http_400")
    failed_attempt = _attempt(ok=False, error="http_400")
    assert classify_delivery(not_delivered, [failed_attempt]) == "confirmed_not_delivered"
    assert outbox_view(not_delivered, [failed_attempt])["state_label"] == "确认未送达"


def test_classification_handles_legacy_ambiguity_and_pending_rows():
    legacy = _outbox("state:legacy", status="failed", send_result="failed:network_error")
    legacy_attempt = _attempt(ok=False, error="network_error", send_job_run_id=None)
    assert classify_delivery(legacy, [legacy_attempt]) == "receipt_unknown"

    interrupted = _outbox("state:sending", status="sending")
    assert classify_delivery(interrupted, []) == "receipt_unknown"

    pending = _outbox("state:pending", status="pending")
    assert classify_delivery(pending, []) == "pending"

    retrying = _outbox("state:retrying", status="pending")
    retryable_failure = _attempt(ok=False, error="network_error")
    assert classify_delivery(retrying, [retryable_failure]) == "pending"

    shadow = _outbox("state:shadow", mode="shadow", status="shadowed")
    assert classify_delivery(shadow, []) == "shadowed"


def test_state_reasons_and_empty_edges():
    delivered = outbox_view(_outbox("edge:delivered", status="sent"), [])
    assert delivered["delivery_state"] == "delivered"
    assert delivered["state_reason"] == "send_confirmed"

    interrupted = outbox_view(_outbox("edge:sending", status="sending"), [])
    assert interrupted["delivery_state"] == "receipt_unknown"
    assert interrupted["state_reason"] == "worker_interrupted"

    failed = outbox_view(_outbox("edge:failed", status="failed"), [])
    assert failed["delivery_state"] == "unknown"
    assert failed["state_reason"] == "no_attempt_evidence"

    failed_with_result = outbox_view(_outbox("edge:failed-result", status="failed", send_result="failed:http_400"), [])
    assert failed_with_result["delivery_state"] == "confirmed_not_delivered"
    assert failed_with_result["state_reason"] == "attempt_failed"

    pending = outbox_view(_outbox("edge:pending", status="pending"), [])
    assert pending["state_reason"] == "awaiting_send"

    shadow = outbox_view(_outbox("edge:shadow", mode="shadow", status="shadowed"), [])
    assert shadow["state_reason"] == "shadow_mode_not_sent"

    unknown = outbox_view(_outbox("edge:unknown", mode="shadow", status="failed"), [])
    assert unknown["delivery_state"] == "unknown"
    assert unknown["state_reason"] == "no_attempt_evidence"


def _clean(engine) -> None:
    with Session(engine) as session:
        session.execute(delete(Alert).where(Alert.key.like("notify:outbox:%")))
        session.execute(delete(DeliveryAttempt))
        session.execute(delete(Outbox))
        session.commit()


def _seed_states(engine) -> None:
    with Session(engine) as session:
        delivered = _outbox("opsstate:delivered", status="sent", send_result="sent")
        unknown = _outbox("opsstate:unknown", status="failed", send_result="failed:delivery_unknown")
        failed = _outbox("opsstate:failed", status="failed", send_result="failed:http_400")
        session.add_all([delivered, unknown, failed])
        session.flush()
        session.add_all(
            [
                DeliveryAttempt(
                    outbox_id=delivered.id,
                    mode="live",
                    ok=True,
                    at=NOW,
                    detail={"attempt": 1, "message_id": 501, "send_job_run_id": 1},
                ),
                DeliveryAttempt(
                    outbox_id=unknown.id,
                    mode="live",
                    ok=None,
                    at=NOW,
                    detail={"attempt": 1, "error": "delivery_unknown", "send_job_run_id": 1},
                ),
                DeliveryAttempt(
                    outbox_id=failed.id,
                    mode="live",
                    ok=False,
                    at=NOW,
                    detail={"attempt": 1, "error": "http_400", "status_code": 400, "send_job_run_id": 1},
                ),
            ]
        )
        session.commit()


def _token(engine) -> str:
    from qp.auth.sessions import create_service_token

    with Session(engine) as session:
        token = create_service_token(session, f"delivery-state-{uuid.uuid4().hex[:8]}", ["ops:read"])
        session.commit()
    return token


def test_ops_delivery_api_returns_states_and_raw_attempts(engine, client):
    _clean(engine)
    try:
        _seed_states(engine)
        headers = {"authorization": f"Bearer {_token(engine)}"}
        response = client.get("/api/ops/deliveries", headers=headers)
        assert response.status_code == 200
        body = response.json()
        assert body["read_only"] is True
        assert body["counts"]["delivered"] == 1
        assert body["counts"]["receipt_unknown"] == 1
        assert body["counts"]["confirmed_not_delivered"] == 1
        rows = {row["dedup_key"]: row for row in body["rows"]}
        assert rows["opsstate:delivered"]["delivery_state"] == "delivered"
        assert rows["opsstate:unknown"]["delivery_state"] == "receipt_unknown"
        assert rows["opsstate:failed"]["delivery_state"] == "confirmed_not_delivered"
        assert rows["opsstate:unknown"]["attempts"][0]["raw_detail"]["error"] == "delivery_unknown"
        assert rows["opsstate:failed"]["attempts"][0]["status_code"] == 400

        filtered = client.get("/api/ops/deliveries?state=receipt_unknown", headers=headers).json()
        assert [row["dedup_key"] for row in filtered["rows"]] == ["opsstate:unknown"]
        assert client.get("/api/ops/deliveries?state=bad", headers=headers).status_code == 422

        health = client.get("/api/ops/health", headers=headers).json()
        assert health["outbox"]["states"]["delivered"] == 1
        assert health["outbox"]["states"]["receipt_unknown"] == 1
        assert health["outbox"]["states"]["confirmed_not_delivered"] == 1
    finally:
        _clean(engine)


def _live_env(monkeypatch, tmp_path) -> None:
    token = tmp_path / "telegram_bot_token"
    chat = tmp_path / "telegram_chat_id"
    token.write_text("123456:test-token\n", encoding="utf-8")
    chat.write_text("6325485529\n", encoding="utf-8")
    monkeypatch.setenv("QP_TELEGRAM_BOT_TOKEN_FILE", str(token))
    monkeypatch.setenv("QP_TELEGRAM_CHAT_ID_FILE", str(chat))
    monkeypatch.setenv("QP_NOTIFY_MAX_ATTEMPTS", "2")
    monkeypatch.setenv("QP_NOTIFY_KILL_SWITCH", "0")
    monkeypatch.setenv("QP_NOTIFY_DISABLED_FILE", str(tmp_path / "notify.disabled"))


def test_telegram_unavailable_is_visible_and_then_ambiguous_is_not_resent(engine, monkeypatch, tmp_path, client):
    _clean(engine)
    _live_env(monkeypatch, tmp_path)
    headers = {"authorization": f"Bearer {_token(engine)}"}
    try:
        with Session(engine) as session:
            session.add(_outbox("watchdog:2030-03-01:daily"))
            session.commit()

        def _offline(self, text):
            raise TelegramError("network_error", retryable=True)

        monkeypatch.setattr(TelegramSender, "send", _offline)
        run_job(engine, "notify.send", trigger="timer")
        second = run_job(engine, "notify.send", trigger="timer")
        assert second.result["failed"] == 1
        with Session(engine) as session:
            row = session.scalar(select(Outbox).where(Outbox.dedup_key == "watchdog:2030-03-01:daily"))
            attempts = list(session.scalars(select(DeliveryAttempt).where(DeliveryAttempt.outbox_id == row.id)))
            alert = session.scalar(select(Alert).where(Alert.key == f"notify:outbox:{row.id}"))
            assert row.status == "failed" and row.send_result == "failed:network_error"
            assert len(attempts) == 2 and all(attempt.ok is False for attempt in attempts)
            assert alert is not None and alert.state == "firing"
            assert outbox_view(row, attempts)["delivery_state"] == "confirmed_not_delivered"
        with Session(engine) as session:
            assert counts(session)["confirmed_not_delivered"] == 1
        visible = client.get("/api/ops/deliveries", headers=headers).json()
        visible_row = next(row for row in visible["rows"] if row["dedup_key"] == "watchdog:2030-03-01:daily")
        assert visible_row["delivery_state"] == "confirmed_not_delivered"
        assert visible_row["attempt_count"] == 2
        assert visible["counts"]["confirmed_not_delivered"] == 1
        health = client.get("/api/ops/health", headers=headers).json()
        assert health["outbox"]["states"]["confirmed_not_delivered"] == 1

        # A later ambiguous result may have reached Telegram; it must stay failed.
        _clean(engine)
        with Session(engine) as session:
            session.add(_outbox("watchdog:2030-03-02:daily"))
            session.commit()

        def _lost_receipt(self, text):
            raise TelegramError("delivery_unknown", retryable=False)

        monkeypatch.setattr(TelegramSender, "send", _lost_receipt)
        assert run_job(engine, "notify.send", trigger="timer").result["failed"] == 1
        with Session(engine) as session:
            row = session.scalar(select(Outbox).where(Outbox.dedup_key == "watchdog:2030-03-02:daily"))
            attempts = list(session.scalars(select(DeliveryAttempt).where(DeliveryAttempt.outbox_id == row.id)))
            assert row.status == "failed" and row.send_result == "failed:delivery_unknown"
            assert outbox_view(row, attempts)["delivery_state"] == "receipt_unknown"

        # Recovery: notify.send must not select the failed ambiguous row again.
        def _healthy(self, text):
            return type("Result", (), {"message_id": 900, "latency_ms": 1})()

        monkeypatch.setattr(TelegramSender, "send", _healthy)
        recovered = run_job(engine, "notify.send", trigger="timer")
        assert recovered.result["sent"] == 0
        with Session(engine) as session:
            row = session.scalar(select(Outbox).where(Outbox.dedup_key == "watchdog:2030-03-02:daily"))
            attempts = list(session.scalars(select(DeliveryAttempt).where(DeliveryAttempt.outbox_id == row.id)))
            assert len(attempts) == 1
            assert row.status == "failed" and row.send_result == "failed:delivery_unknown"
            view = outbox_view(row, attempts)
            assert view["delivery_state"] == "receipt_unknown"
            assert view["auto_retry_allowed"] is False
        after_recovery = client.get("/api/ops/deliveries", headers=headers).json()
        row = next(row for row in after_recovery["rows"] if row["dedup_key"] == "watchdog:2030-03-02:daily")
        assert row["delivery_state"] == "receipt_unknown"
        assert row["attempt_count"] == 1
        assert row["retry_policy"] == "never_auto_resend_unknown_receipt"
    finally:
        _clean(engine)


def test_report_rejects_unknown_state_and_bad_limit(engine):
    _clean(engine)
    try:
        with Session(engine) as session:
            empty = report(session)
            assert empty["counts"]["delivered"] == 0
            assert empty["rows"] == []
            with pytest.raises(ValueError, match="unknown delivery state"):
                report(session, state="not_a_state")
            with pytest.raises(ValueError, match="limit"):
                report(session, limit=0)
            with pytest.raises(ValueError, match="scan"):
                report(session, limit=10, scan=5)
    finally:
        _clean(engine)
