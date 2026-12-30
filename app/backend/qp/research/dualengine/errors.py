"""Errors raised by dual-engine reconciliation."""

from __future__ import annotations


class DualEngineError(Exception):
    """Base error for dual-engine reconciliation."""


class DualEngineInputError(DualEngineError):
    """Invalid dataset, date, trigger, calendar or timing for an observation."""


class ObservationIntegrityError(DualEngineError):
    """Stored observation records or reports failed integrity validation."""
