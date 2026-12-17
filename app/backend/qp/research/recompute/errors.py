"""Errors for historical full recomputation."""

from __future__ import annotations


class RecomputeError(Exception):
    """Base error for historical recomputation."""


class RecomputeInputError(RecomputeError):
    """Frozen research inputs or protocol prerequisites are invalid."""


class RecomputeVerificationError(RecomputeError):
    """Independent verification or canonical ledger checks failed."""
