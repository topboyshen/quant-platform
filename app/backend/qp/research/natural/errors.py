"""Errors for the daily natural research freeze builder."""

from __future__ import annotations


class NaturalFreezeError(Exception):
    """Base error for the daily natural freeze pipeline."""


class NaturalSourceError(NaturalFreezeError):
    """An upstream source is missing, stale, malformed or inconsistent."""


class NaturalBuildError(NaturalFreezeError):
    """The source bundle or immutable frozen dataset could not be built."""
