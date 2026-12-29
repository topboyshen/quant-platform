"""Common root filesystem measurement for the collector and health job."""

import shutil

ROOT_DISK_ALERT_PERCENT = 95


def root_disk() -> dict[str, float]:
    du = shutil.disk_usage("/")
    # Match df -P Use%: exclude reserved blocks and round up to a whole percent.
    available = du.used + du.free
    if available <= 0:
        raise ValueError("root disk capacity unavailable")
    return {
        "total_gb": round(du.total / 1024**3, 1),
        "free_gb": round(du.free / 1024**3, 2),
        "used_percent": (100 * du.used + available - 1) // available,
    }
