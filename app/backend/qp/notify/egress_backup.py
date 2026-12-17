"""One independent, direct alert delivery. The caller owns durable deduplication.

Set exactly one of QP_EGRESS_BACKUP_WECOM_FILE (robot webhook URL) or
QP_EGRESS_BACKUP_SMTP_FILE (JSON with host, optional port, username, password,
sender and recipient). SMTP uses implicit TLS. The caller supplies a short
operational summary, never an outbox body or a raw exception.
"""

from __future__ import annotations

import http.client
import json
import logging
import os
import re
import smtplib
import ssl
import subprocess
import sys
from contextlib import closing
from email.message import EmailMessage
from pathlib import Path

from qp.config import get_settings

_LOG = logging.getLogger(__name__)
_FILES = {"wecom": "QP_EGRESS_BACKUP_WECOM_FILE", "smtp": "QP_EGRESS_BACKUP_SMTP_FILE"}
_SOCKET_TIMEOUT = 4
_DEADLINE = 8
_EXIT = {"sent": 0, "failed": 10, "unknown": 11, "local_only": 12}


def _wecom(url: str, text: str) -> str:
    # Pin both origin and path. HTTPSConnection ignores ambient proxies and never follows redirects.
    match = re.fullmatch(r"https://qyapi\.weixin\.qq\.com(/cgi-bin/webhook/send\?key=[A-Za-z0-9_-]+)", url)
    if not match:
        return "failed"
    payload = json.dumps({"msgtype": "text", "text": {"content": text}}, ensure_ascii=False).encode()
    with closing(
        http.client.HTTPSConnection(
            "qyapi.weixin.qq.com", timeout=_SOCKET_TIMEOUT, context=ssl.create_default_context()
        )
    ) as conn:
        conn.connect()
        try:
            conn.request("POST", match[1], payload, {"Content-Type": "application/json"})
            with conn.getresponse() as response:
                if 400 <= response.status < 500:
                    return "failed"
                if response.status != 200:
                    return "unknown"
                raw = response.read(4097)
                if len(raw) > 4096:
                    return "unknown"
                data = json.loads(raw)
                code = data.get("errcode") if isinstance(data, dict) else None
                if type(code) is not int:
                    return "unknown"
                return "sent" if code == 0 else "failed"
        except (OSError, http.client.HTTPException, ValueError, RecursionError):
            return "unknown"


def _smtp(config: str, text: str) -> str:
    settings = json.loads(config)
    required = ("host", "username", "password", "sender", "recipient")
    if not isinstance(settings, dict) or not all(isinstance(settings.get(k), str) and settings[k] for k in required):
        return "failed"
    port = settings.get("port", 465)
    if type(port) is not int or not 0 < port < 65536:
        return "failed"
    msg = EmailMessage()
    msg["From"], msg["To"] = settings["sender"], settings["recipient"]
    msg["Subject"] = "qp Telegram alert"
    msg.set_content(text)
    with closing(
        smtplib.SMTP_SSL(settings["host"], port, timeout=_SOCKET_TIMEOUT, context=ssl.create_default_context())
    ) as conn:
        conn.login(settings["username"], settings["password"])
        try:
            refused = conn.send_message(msg, from_addr=settings["sender"], to_addrs=[settings["recipient"]])
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPResponseException):
            return "failed"
        except OSError:  # Includes SMTPServerDisconnected after DATA.
            return "unknown"
        return "failed" if refused else "sent"


def _enabled() -> bool:
    st = get_settings()
    return st.notify_mode == "live" and not st.notify_kill_switch and not Path(st.notify_disabled_file).exists()


def _deliver(channel: str, text: str) -> str:
    try:
        if not _enabled():
            return "local_only"
        secret = Path(os.environ[_FILES[channel]]).read_text(encoding="utf-8").strip()
        return (_wecom if channel == "wecom" else _smtp)(secret, text)
    except (OSError, http.client.HTTPException, ValueError, KeyError):
        return "failed"


def send_backup(event: str, reference: str, summary: str) -> str:
    """Return sent, failed, unknown or local_only. Never retry or switch channels."""
    channels = [channel for channel, key in _FILES.items() if os.getenv(key)]
    channel = channels[0] if len(channels) == 1 else "none"
    result = "local_only"
    try:
        if channels and _enabled():
            if len(channels) != 1:
                result = "failed"
            else:
                # A separate process bounds DNS, TLS and slow reads together. Neither
                # credentials nor message contents appear on the command line.
                text = f"[qp] Telegram {event} ({reference})\n{summary}".encode()[:1900].decode("utf-8", "ignore")
                done = subprocess.run(
                    [sys.executable, "-m", "qp.notify.egress_backup", channel],
                    input=text.encode(),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    timeout=_DEADLINE,
                    check=False,
                )
                result = next((name for name, code in _EXIT.items() if code == done.returncode), "unknown")
    except subprocess.TimeoutExpired:
        result = "unknown"
    except (OSError, ValueError):
        result = "failed"
    # Do not expose arguments, response bodies or exception text to the journal.
    _LOG.warning("telegram_egress_backup channel=%s outcome=%s", channel, result)
    return result


if __name__ == "__main__":
    outcome = _deliver(sys.argv[1], sys.stdin.buffer.read(1900).decode())
    raise SystemExit(_EXIT[outcome])
