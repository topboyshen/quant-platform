"""No network or real messages. Exercise both worker transports and the parent deadline."""

import json
import smtplib
import ssl
import subprocess
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from qp.notify import egress_backup as backup

URL = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=secret-key"
SMTP = {
    "host": "smtp.test",
    "username": "bot",
    "password": "private-password",
    "sender": "bot@example.test",
    "recipient": "ops@example.test",
}


@pytest.fixture
def transports(monkeypatch, tmp_path):
    for key in backup._FILES.values():
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("QP_NOTIFY_MODE", "live")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.test:7890")
    monkeypatch.setenv("QP_TELEGRAM_PROXY", "http://proxy.test:7890")
    https = MagicMock()
    smtp = MagicMock()
    monkeypatch.setattr(backup.http.client, "HTTPSConnection", https)
    monkeypatch.setattr(backup.smtplib, "SMTP_SSL", smtp)

    def worker(argv, **kwargs):
        assert "secret" not in str(argv) and "private" not in str(argv)
        assert kwargs["timeout"] == 8 and kwargs["stderr"] == subprocess.DEVNULL
        outcome = backup._deliver(argv[-1], kwargs["input"].decode())
        return SimpleNamespace(returncode=backup._EXIT[outcome])

    run = MagicMock(side_effect=worker)
    monkeypatch.setattr(backup.subprocess, "run", run)

    def configure(channel, contents):
        path = tmp_path / channel
        path.write_text(contents)
        monkeypatch.setenv(backup._FILES[channel], str(path))

    return SimpleNamespace(run=run, https=https, smtp=smtp, configure=configure)


def send():
    return backup.send_backup("critical", "private-id", "private-summary")


def test_unconfigured_marks_local_journal_only(transports, caplog):
    assert send() == "local_only"
    assert "telegram_egress_backup channel=none outcome=local_only" in caplog.text
    assert "private" not in caplog.text
    transports.run.assert_not_called()


@pytest.mark.parametrize("mode", ["shadow", "kill", "file"])
def test_respects_live_and_kill_switches(transports, monkeypatch, tmp_path, mode):
    transports.configure("wecom", URL)
    if mode == "shadow":
        monkeypatch.setenv("QP_NOTIFY_MODE", "shadow")
    elif mode == "kill":
        monkeypatch.setenv("QP_NOTIFY_KILL_SWITCH", "1")
    else:
        marker = tmp_path / "disabled"
        marker.touch()
        monkeypatch.setenv("QP_NOTIFY_DISABLED_FILE", str(marker))
    assert send() == backup._deliver("wecom", "test") == "local_only"
    transports.run.assert_not_called()
    transports.https.assert_not_called()


def test_never_fans_out_over_two_channels(transports):
    transports.configure("wecom", URL)
    transports.configure("smtp", json.dumps(SMTP))
    assert send() == "failed"
    transports.run.assert_not_called()


@pytest.mark.parametrize(
    "url",
    ["", URL.replace("https:", "http:"), URL.replace(".com/", ".com.attacker.test/"), URL + "&redirect=third"],
)
def test_webhook_pin(transports, url):
    transports.configure("wecom", url)
    assert send() == "failed"
    transports.https.assert_not_called()


@pytest.mark.parametrize(
    "status,body,result",
    [
        (200, b'{"errcode":0}', "sent"),
        (200, b'{"errcode":1002,"errmsg":"private-error"}', "failed"),
        (200, b'{"errcode":false}', "unknown"),
        (200, b"bad", "unknown"),
        (200, b"x" * 4097, "unknown"),
        (302, b"", "unknown"),
        (403, b"", "failed"),
        (503, b"", "unknown"),
    ],
)
def test_wecom_direct_tls_no_redirects_or_retries(transports, caplog, status, body, result):
    transports.configure("wecom", URL)
    conn = transports.https.return_value
    response = conn.getresponse.return_value.__enter__.return_value
    response.status = status
    response.read.return_value = body
    assert send() == result
    assert transports.https.call_args.args == ("qyapi.weixin.qq.com",)
    assert transports.https.call_args.kwargs["context"].verify_mode == ssl.CERT_REQUIRED
    assert transports.https.call_args.kwargs["timeout"] == 4
    conn.request.assert_called_once()
    method, path, payload, _ = conn.request.call_args.args
    assert method == "POST" and path == "/cgi-bin/webhook/send?key=secret-key"
    assert "private-summary" in json.loads(payload)["text"]["content"]
    assert "secret" not in caplog.text and "private" not in caplog.text
    transports.smtp.assert_not_called()


@pytest.mark.parametrize("phase,expected", [("connect", "failed"), ("request", "unknown"), ("getresponse", "unknown")])
def test_https_uncertain_response_never_retried(transports, caplog, phase, expected):
    transports.configure("wecom", URL)
    getattr(transports.https.return_value, phase).side_effect = TimeoutError("private-error")
    assert send() == expected and "private" not in caplog.text
    transports.run.assert_called_once()
    transports.https.assert_called_once()


@pytest.mark.parametrize(
    "error,result",
    [
        (None, "sent"),
        (smtplib.SMTPRecipientsRefused({SMTP["recipient"]: (550, b"private-error")}), "failed"),
        (smtplib.SMTPDataError(554, b"private-error"), "failed"),
        (smtplib.SMTPServerDisconnected("private-error"), "unknown"),
        (TimeoutError("private-error"), "unknown"),
    ],
)
def test_smtp_tls_explicit_recipient_and_redaction(transports, caplog, error, result):
    transports.configure("smtp", json.dumps(SMTP))
    conn = transports.smtp.return_value
    conn.send_message.return_value = {}
    conn.send_message.side_effect = error
    assert send() == result
    assert transports.smtp.call_args.args == ("smtp.test", 465)
    assert transports.smtp.call_args.kwargs["context"].verify_mode == ssl.CERT_REQUIRED
    conn.login.assert_called_once_with(SMTP["username"], SMTP["password"])
    conn.send_message.assert_called_once()
    assert conn.send_message.call_args.kwargs["to_addrs"] == [SMTP["recipient"]]
    assert "private" not in caplog.text and SMTP["recipient"] not in caplog.text
    transports.https.assert_not_called()


@pytest.mark.parametrize("contents", ["{}", "bad", json.dumps({**SMTP, "port": 0})])
def test_bad_smtp_config_never_connects(transports, contents):
    transports.configure("smtp", contents)
    assert send() == "failed"
    transports.smtp.assert_not_called()


@pytest.mark.parametrize("failure", [subprocess.TimeoutExpired("private", 8), None])
def test_worker_timeout_or_crash_is_unknown(transports, caplog, failure):
    transports.configure("wecom", URL)
    transports.run.side_effect = failure
    transports.run.return_value = SimpleNamespace(returncode=1)
    assert send() == "unknown" and "private" not in caplog.text
    transports.run.assert_called_once()
