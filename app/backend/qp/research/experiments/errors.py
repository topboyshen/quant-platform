"""Errors raised by the experiment management workflow."""

from __future__ import annotations


class ExperimentError(Exception):
    """Base error for experiment registration, execution and reproduction."""


class ExperimentInputError(ExperimentError):
    """Invalid plan, identifier, dataset or input specification."""


class ExperimentPlanError(ExperimentError):
    """Plan is missing, unverifiable or inconsistent with its registration."""


class ExperimentImmutableError(ExperimentError):
    """Attempt to overwrite an immutable plan or experiment snapshot."""


class ExperimentReproductionError(ExperimentError):
    """Reproduction cannot proceed or does not verify its source snapshot."""
