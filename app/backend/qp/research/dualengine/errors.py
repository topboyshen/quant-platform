"""Errors raised by continuous dual-engine reconciliation."""

from __future__ import annotations


class DualEngineError(Exception):
    """Base error for dual-engine natural reconciliation."""


class DualEngineInputError(DualEngineError):
    """Invalid dataset, date, trigger, calendar or timing for an observation."""


class ObservationConflictError(DualEngineError):
    """A natural observation for this trading day already exists or is claimed."""


class ObservationIntegrityError(DualEngineError):
    """Stored observation records or reports failed integrity validation."""
