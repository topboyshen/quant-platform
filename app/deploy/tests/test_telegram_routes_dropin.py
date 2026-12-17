from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[1]
DROPIN = DEPLOY / "systemd" / "qp-telegram-routes.service.d" / "20-jd-independent.conf"
EXEC = "ExecStart=/usr/bin/python3 -IB /usr/local/lib/qp-telegram-jd-0.3.150/qp-telegram-routes"


def test_route_validator_dropin_overrides_execstart_without_release_path():
    text = DROPIN.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert lines == ["[Service]", "ExecStart=", EXEC]
    assert "/opt/qp/releases/" not in text
    assert "BindReadOnlyPaths" not in text
