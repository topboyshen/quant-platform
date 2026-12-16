"""Unified research experiment management: plans, snapshots, failure archive and reproduction."""

from __future__ import annotations

from .common import (
    PLAN_FORMAT,
    PLAN_SCHEMA_VERSION,
    REGISTRY_FORMAT,
    REGISTRY_SCHEMA_VERSION,
    REPRODUCTION_FORMAT,
    REPRODUCTION_SCHEMA_VERSION,
    capture_code_version,
    resolve_command,
    validate_command_template,
    validate_identifier,
    validate_outputs,
)
from .errors import (
    ExperimentError,
    ExperimentImmutableError,
    ExperimentInputError,
    ExperimentPlanError,
    ExperimentReproductionError,
)
from .manager import ExperimentManager

__all__ = [
    "ExperimentError",
    "ExperimentImmutableError",
    "ExperimentInputError",
    "ExperimentPlanError",
    "ExperimentReproductionError",
    "ExperimentManager",
    "PLAN_FORMAT",
    "PLAN_SCHEMA_VERSION",
    "REGISTRY_FORMAT",
    "REGISTRY_SCHEMA_VERSION",
    "REPRODUCTION_FORMAT",
    "REPRODUCTION_SCHEMA_VERSION",
    "capture_code_version",
    "resolve_command",
    "validate_command_template",
    "validate_identifier",
    "validate_outputs",
]
