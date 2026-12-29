from types import SimpleNamespace

import pytest


@pytest.mark.parametrize(
    ("used", "free", "expected", "alarm"),
    [
        (86, 14, 86, False),
        (94, 6, 94, False),
        (95, 5, 95, True),
        (96, 4, 96, True),
        (100, 0, 100, True),
        (189, 11, 95, True),  # 94.5% is displayed as 95% by df -P.
    ],
)
def test_disk_health_and_inventory_match_df(engine, monkeypatch, used, free, expected, alarm):
    from qp import disk
    from qp.collect import legacy
    from qp.jobs import builtin, inventory, run_job

    # The filesystem has reserved space not available to the job user.
    # Use a small volume at 94% and a large one at 95% to exercise both
    # sides of the retired fixed free-space rule.
    scale = 1024**3 * (2 if alarm else 0.25)
    usage = SimpleNamespace(total=int((used + free + 10) * scale), used=int(used * scale), free=int(free * scale))
    monkeypatch.setattr(disk.shutil, "disk_usage", lambda path: usage)
    host = legacy.host()
    assert host["disk_root"]["used_percent"] == expected
    snap = {"host": host}
    firing = {key for key, *_ in inventory.evaluate(snap, [], 0)}
    cleared = inventory.recovery_evidence(snap, [], 0, {"host:disk"})
    assert ("host:disk" in firing) is alarm
    assert ("host:disk" in cleared) is not alarm
    monkeypatch.setattr(builtin, "_probe_api", lambda url: (True, {}))
    monkeypatch.setattr(builtin, "_backup_age_hours", lambda path: 1)
    monkeypatch.setattr(builtin, "_mem_available_mb", lambda: 2048)
    run = run_job(engine, "ops.healthcheck", trigger="test")
    check = run.result["checks"]["disk_root_free_gb"]
    assert check["ok"] is not alarm
    assert check["value"] == host["disk_root"]["free_gb"]


@pytest.mark.parametrize("value", [None, -1, 101, True, "94"])
def test_disk_missing_or_invalid_percentage_never_clears_previous_alert(value):
    from qp.jobs import inventory

    disk = {"free_gb": 10}
    if value is not None:
        disk["used_percent"] = value
    snap = {"host": {"disk_root": disk}}
    assert "host:disk" not in inventory.recovery_evidence(snap, [], 0, {"host:disk"})
    assert "host:disk" not in {key for key, *_ in inventory.evaluate(snap, [], 0)}
