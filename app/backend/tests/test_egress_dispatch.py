"""Isolated PostgreSQL transactions, with all external delivery mocked."""

import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from qp.jobs import run_job
from qp.models.notify import Outbox
from qp.models.ops import Alert, HealthCheck
from qp.notify import egress_dispatch as dispatch
from qp.notify.telegram import TelegramError, TelegramSender

FLAG = "QP_TELEGRAM_EGRESS_ENABLED"


@pytest.fixture
def events(engine, monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    sender = Mock(return_value="sent")
    monkeypatch.setattr(dispatch, "send_backup", sender)
    rows = []
    run = uuid.uuid4().int % 2**62

    def add(row):
        with Session(engine, expire_on_commit=False) as s, s.begin():
            s.add(row)
            s.flush()
            rows.append((type(row), row.id))
            return row

    def health(event="warning", check="telegram.egress", run_id=run, delivery="pending"):
        detail = {"event": event, "backup_delivery": delivery, "routes": ["private-node"]}
        return add(HealthCheck(check=check, job_run_id=run_id, ok=event == "recovered", detail=detail))

    def failure(
        mode="live", channel="telegram", status="failed", state="firing", error="delivery_unknown", marked=True
    ):
        row = add(
            Outbox(
                mode=mode,
                channel=channel,
                status=status,
                recipient="private-recipient",
                body="private-message",
                dedup_key=f"private-{uuid.uuid4()}",
            )
        )
        detail = {"error": error, "outbox_id": row.id, "detail": "private-detail"}
        if marked:
            detail["backup_delivery"] = "pending"
        alert = add(
            Alert(
                key=f"notify:outbox:{row.id}", state=state, severity="critical", summary="private-error", detail=detail
            )
        )
        return row, alert

    yield SimpleNamespace(sender=sender, run=run, health=health, failure=failure, add=add)
    with Session(engine) as s, s.begin():
        for model, row_id in reversed(rows):
            if model is Outbox:
                s.execute(delete(Alert).where(Alert.key == f"notify:outbox:{row_id}"))
            s.execute(delete(model).where(model.id == row_id))


def read(engine, row):
    with Session(engine) as s:
        return s.get(type(row), row.id).detail


def test_only_current_pending_recognized_transitions_can_be_sent(engine, events):
    selected = [events.health(), events.health("critical", "telegram.egress.watchdog")]
    ignored = [
        events.health(run_id=events.run - 1),
        events.health(event=None),
        events.health(event="private-error"),
        events.health(check="other"),
        events.health(delivery="unknown"),
        events.health(delivery="sent"),
        events.health(delivery=None),
    ]
    observed = []

    def deliver(event, ref, summary):
        # On a different connection, the claim must already be committed.
        observed.append([read(engine, row)["backup_delivery"] for row in selected])
        dispatch.dispatch_health(engine, events.run)
        return "sent"

    events.sender.side_effect = deliver
    dispatch.dispatch_health(engine, events.run)
    dispatch.dispatch_health(engine, events.run)
    assert events.sender.call_count == 2
    assert observed[0] == ["unknown", "unknown"]
    assert {c.args[0] for c in events.sender.call_args_list} == {"warning", "critical"}
    assert {c.args[1] for c in events.sender.call_args_list} == {f"health:{row.id}" for row in selected}
    assert "private" not in str(events.sender.call_args_list)
    for row in selected:
        assert read(engine, row) == {**row.detail, "backup_delivery": "sent"}
    for row in ignored:
        assert read(engine, row) == row.detail


@pytest.mark.parametrize("result", ["local_only", "failed", "unknown", "sent"])
def test_failure_dispatch_claim_precedes_sender_and_never_replays(engine, events, result):
    row, alert = events.failure()
    observed = []

    def deliver(*args):
        observed.append(read(engine, alert)["backup_delivery"])
        dispatch.dispatch_failure(engine, row.id)
        return result

    events.sender.side_effect = deliver
    dispatch.dispatch_failure(engine, row.id)
    dispatch.dispatch_failure(engine, row.id)
    assert observed == ["unknown"]
    assert events.sender.call_args.args[:2] == ("critical", f"outbox:{row.id}")
    assert "回执不明" in events.sender.call_args.args[2] and "private" not in str(events.sender.call_args)
    assert read(engine, alert) == {**alert.detail, "backup_delivery": result}


def test_unmarked_historical_or_ineligible_failures_are_ignored(engine, events):
    for args in [{"marked": False}, {"state": "resolved"}, {"mode": "shadow"}, {"channel": "mail"}, {"status": "sent"}]:
        row, alert = events.failure(**args)
        dispatch.dispatch_failure(engine, row.id)
        assert read(engine, alert) == alert.detail
    events.sender.assert_not_called()


def test_worker_failure_leaves_committed_unknown_and_preserves_primary_results(engine, events, caplog):
    row, alert = events.failure(error="private-error")
    health = events.health("recovered")
    events.sender.side_effect = RuntimeError("private-content")
    for _ in range(2):
        dispatch.dispatch_health(engine, events.run)
        dispatch.dispatch_failure(engine, row.id)
    assert events.sender.call_count == 2
    assert "private" not in caplog.text and "private" not in str(events.sender.call_args_list)
    assert read(engine, alert)["backup_delivery"] == read(engine, health)["backup_delivery"] == "unknown"
    with Session(engine) as s:
        assert s.get(Outbox, row.id).status == "failed"
        assert s.get(Alert, alert.id).state == "firing"


def test_disabled_noop_and_locked_rows_not_double_claimed(engine, events, monkeypatch):
    row, alert = events.failure()
    health = events.health()
    monkeypatch.setenv(FLAG, "true")
    dispatch.dispatch_health(engine, events.run)
    dispatch.dispatch_failure(engine, row.id)
    monkeypatch.setenv(FLAG, "1")
    with Session(engine) as s, s.begin():
        s.get(Alert, alert.id, with_for_update=True)
        s.get(HealthCheck, health.id, with_for_update=True)
        dispatch.dispatch_health(engine, events.run)
        dispatch.dispatch_failure(engine, row.id)
    events.sender.assert_not_called()
    assert read(engine, alert)["backup_delivery"] == read(engine, health)["backup_delivery"] == "pending"


def test_backup_database_errors_do_not_escape_or_log_payloads(monkeypatch, caplog):
    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setattr(dispatch, "Session", Mock(side_effect=RuntimeError("private-query")))
    dispatch.dispatch_health(None, 100)
    dispatch.dispatch_failure(None, 101)
    assert "health_claim_failed" in caplog.text and "failure_claim_failed" in caplog.text
    assert "private" not in caplog.text


@pytest.mark.parametrize("error", ["http_403", "network_error", "delivery_unknown", "interrupted"])
def test_notify_send_dispatches_only_committed_terminal_failures(engine, events, monkeypatch, error):
    monkeypatch.setenv("QP_NOTIFY_MAX_ATTEMPTS", "2")
    primary = Mock()
    primary.send.side_effect = TelegramError(error, retryable=error == "network_error", detail="private-detail")
    monkeypatch.setattr(TelegramSender, "from_settings", Mock(return_value=primary))
    observed = []

    def capture(*args):
        with Session(engine) as s:
            alert = s.scalar(select(Alert).where(Alert.key == key).with_for_update(nowait=True))
            outbox = s.get(Outbox, row.id, with_for_update={"nowait": True})
            observed.append((alert.detail["backup_delivery"], outbox.status))
        return "sent"

    events.sender.side_effect = capture
    # The runner uses SKIP LOCKED. Keep other tests' rows out of this delivery pass.
    with Session(engine) as other, other.begin():
        other.execute(select(Outbox.id).where(Outbox.status.in_(("pending", "sending"))).with_for_update()).all()
        row = events.add(
            Outbox(
                channel="telegram",
                mode="live",
                recipient="private-recipient",
                body="private-message",
                dedup_key=f"private-{uuid.uuid4()}",
                status="sending" if error == "interrupted" else "pending",
            )
        )
        key = f"notify:outbox:{row.id}"
        if error == "network_error":
            retry = run_job(engine, "notify.send", trigger="test")
            assert retry.result["retry"] == 1 and retry.result["failed"] == 0
            events.sender.assert_not_called()
        terminal = run_job(engine, "notify.send", trigger="test")
        assert terminal.status == "failed" and terminal.result["failed"] == 1 and not terminal.error
        assert observed == [("unknown", "failed")]
        dispatch.dispatch_failure(engine, row.id)
        assert run_job(engine, "notify.send", trigger="test").result["failed"] == 0
        assert primary.send.call_count == {"interrupted": 0, "network_error": 2}.get(error, 1)
        events.sender.assert_called_once()
        assert "private" not in str(events.sender.call_args)
        unknown = error in {"delivery_unknown", "interrupted"}
        assert ("回执不明" in events.sender.call_args.args[2]) == unknown
        with Session(engine) as s:
            alert = s.scalar(select(Alert).where(Alert.key == key))
            assert alert.detail["backup_delivery"] == "sent" and alert.state == "firing"
            assert alert.detail["error"] == ("delivery_unknown" if unknown else error)
