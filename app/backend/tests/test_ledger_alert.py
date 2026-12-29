"""Exercise the ledger alert's receipt and cooldown logic without contacting Telegram."""

import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.assets
ALERT = Path(__file__).resolve().parents[3] / "research/research-ledger/scripts/research-ledger-alert.sh"


@pytest.mark.parametrize(
    ("status", "receipt", "expected_id"),
    [
        (0, '{"success":true,"message_id":23}', "23"),
        (0, '{"success":true}', "unknown"),
        (0, '{"skipped":true}', None),
        (0, '{"success":false,"message_id":23}', None),
        (0, "invalid", None),
        (124, '{"success":true,"message_id":"23"}', "23"),
        (124, '{"success":true}', None),
        (124, '{"success":true,"message_id":0}', None),
        (124, '{"success":true,"message_id":"１２"}', None),
        (124, '{"success":true,"message_id":23,"error":"failed"}', None),
        (124, '{"success":true,"skipped":true,"message_id":23}', None),
        (124, '{"message_id":23}', None),
        (124, '{"success":true,', None),
        (1, '{"success":true,"message_id":23}', None),
    ],
)
def test_ledger_alert_cooldown(tmp_path, status, receipt, expected_id):
    # Intercept the timeout wrapper, so even a broken launcher override cannot start Hermes.
    stub = tmp_path / "timeout"
    stub.write_text(
        "#!/bin/sh\n"
        'test "$*" = "60 $HERMES_BIN send --to telegram --file - --json" || exit 2\n'
        'test "$HERMES_DISABLE_LAZY_INSTALLS" = 1 || exit 2\n'
        "cat >/dev/null\n"
        'echo invoked >> "$LEDGER_ALERT_STATE_ROOT/calls"\n'
        'echo "$RECEIPT"\n'
        'exit "$STATUS"\n'
    )
    stub.chmod(0o700)
    env = {
        "PATH": f"{tmp_path}:/usr/bin:/bin",
        "LEDGER_ALERT_STATE_ROOT": str(tmp_path),
        "HERMES_BIN": str(stub),
        "RECEIPT": receipt,
        "STATUS": str(status),
    }
    for _ in range(2):
        result = subprocess.run([ALERT, "test.service"], env=env, capture_output=True, timeout=5)
        assert result.returncode == (0 if expected_id else 1), result.stderr
    assert not (tmp_path / ".test.service.send.json").exists()
    assert (tmp_path / "test.service.last").exists() == bool(expected_id)
    calls = (tmp_path / "calls").read_text().splitlines()
    records = tmp_path / "test.service.receipts"
    if expected_id:
        assert calls == ["invoked"]
        assert records.read_text().split()[1:] == [f"message_id={expected_id}"]
    else:
        assert calls == ["invoked", "invoked"]
        assert not records.exists()
