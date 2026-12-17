"""Errors for independent statistical validation."""

from __future__ import annotations


class StatisticsError(Exception):
    """Base error for statistical validation."""


class StatisticsInputError(StatisticsError):
    """Input recomputation report or dataset is invalid or unverified."""


class StatisticsVerificationError(StatisticsError):
    """Independent statistical replication disagrees with recomputed results."""
