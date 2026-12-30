"""On-demand Python/DuckDB reconciliation and read-only verification of existing archives."""

from __future__ import annotations

from .common import (
    OBSERVATION_FORMAT,
    OBSERVATION_SCHEMA_VERSION,
    ExplicitCalendar,
    SessionCalendar,
    calendar_from_dataset,
    engine_fingerprint,
)
from .errors import (
    DualEngineError,
    DualEngineInputError,
    ObservationIntegrityError,
)
from .runner import run_observation
from .store import ObservationStore, verify_observations

__all__ = [
    "OBSERVATION_FORMAT",
    "OBSERVATION_SCHEMA_VERSION",
    "DualEngineError",
    "DualEngineInputError",
    "ExplicitCalendar",
    "ObservationIntegrityError",
    "ObservationStore",
    "SessionCalendar",
    "calendar_from_dataset",
    "engine_fingerprint",
    "run_observation",
    "verify_observations",
]
