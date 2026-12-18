from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[1]
DROPIN = DEPLOY / "systemd" / "qp-telegram-routes.service.d" / "20-jd-independent.conf"
UNIT = DEPLOY / "systemd" / "qp-telegram-routes.service"
EXEC = "ExecStart=/usr/bin/python3 -IB /opt/qp/current/deploy/bin/qp-telegram-routes"


def test_route_validator_runs_current_release_without_pinned_dropin():
    assert not DROPIN.exists()
    lines = UNIT.read_text(encoding="utf-8").splitlines()
    assert EXEC in lines
    assert "/usr/local/lib/qp-telegram-jd" not in UNIT.read_text(encoding="utf-8")
