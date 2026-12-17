"""Continuous Python-vs-DuckDB dual-engine natural reconciliation."""

from __future__ import annotations

from .common import (
    OBSERVATION_FORMAT,
    OBSERVATION_SCHEMA_VERSION,
    REQUIRED_NATURAL_DAYS,
    ExplicitCalendar,
    SessionCalendar,
    calendar_from_dataset,
    engine_fingerprint,
)
from .errors import (
    DualEngineError,
    DualEngineInputError,
    ObservationConflictError,
    ObservationIntegrityError,
)
from .runner import run_observation
from .store import ObservationStore, verify_observations
from .window import evaluate_window

__all__ = [
    "OBSERVATION_FORMAT",
    "OBSERVATION_SCHEMA_VERSION",
    "REQUIRED_NATURAL_DAYS",
    "DualEngineError",
    "DualEngineInputError",
    "ExplicitCalendar",
    "ObservationConflictError",
    "ObservationIntegrityError",
    "ObservationStore",
    "SessionCalendar",
    "calendar_from_dataset",
    "engine_fingerprint",
    "evaluate_window",
    "run_observation",
    "verify_observations",
]
