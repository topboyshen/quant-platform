"""Independent statistical validation for verified historical research results."""

from .common import (
    ALPHA,
    BLOCK_LENGTH,
    BOOTSTRAP_N,
    BOOTSTRAP_SEED,
    PERMUTATION_N,
    PERMUTATION_SEED,
    STATISTICS_FORMAT,
    STATISTICS_METHOD_VERSION,
    STATISTICS_SCHEMA_VERSION,
    canonical_report_sha256,
    statistics_code_version,
    statistics_parameters,
    write_statistics_report,
)
from .engine import (
    analyze_recomputation_report,
    block_bootstrap_stat,
    bootstrap_stat,
    build_event_clusters,
    holm_correction,
    permutation_test,
    validate_recomputation_report,
)
from .errors import StatisticsError, StatisticsInputError, StatisticsVerificationError
from .runner import run_statistical_validation

__all__ = [
    "ALPHA",
    "BLOCK_LENGTH",
    "BOOTSTRAP_N",
    "BOOTSTRAP_SEED",
    "PERMUTATION_N",
    "PERMUTATION_SEED",
    "STATISTICS_FORMAT",
    "STATISTICS_METHOD_VERSION",
    "STATISTICS_SCHEMA_VERSION",
    "StatisticsError",
    "StatisticsInputError",
    "StatisticsVerificationError",
    "analyze_recomputation_report",
    "block_bootstrap_stat",
    "bootstrap_stat",
    "build_event_clusters",
    "canonical_report_sha256",
    "holm_correction",
    "permutation_test",
    "run_statistical_validation",
    "statistics_code_version",
    "statistics_parameters",
    "validate_recomputation_report",
    "write_statistics_report",
]
