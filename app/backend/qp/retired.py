"""Containers and units intentionally retired in M9.

They stay in the read-only inventory for audit, but a stopped retired container or a
failed/absent retired unit is an expected state: it must not page and it must not be
counted as unhealthy. Units are keyed as ``<scope>:<name>`` because the same unit name
can exist in both the system and user scopes.
"""

from __future__ import annotations

RETIRED_CONTAINERS = frozenset(
    {
        "radar-mihomo",
        "radar-prometheus",
        "radar-grafana",
        "radar-alertmanager",
        "radar-node-exporter",
        "radar-quantdinger-backend",
        "radar-quantdinger-frontend",
        "radar-integration-api",
        "radar-macro-risk",
        "radar-runtime-observer",
    }
)

RETIRED_UNITS = frozenset(
    {
        "system:research-trading-calendar-refresh.service",
    }
)


def is_retired_unit(scope: str, name: str) -> bool:
    """Whether this scope/unit pair was intentionally retired."""
    return f"{scope}:{name}" in RETIRED_UNITS
