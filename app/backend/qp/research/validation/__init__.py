"""Independent DuckDB SQL validation engines and reconciliation reports.

PR 2 compares the existing Python research engines with independent DuckDB SQL
implementations over the same frozen Parquet dataset.  Both engines only share
frozen input protocols, field definitions and parameter lists.
"""

from .common import (
    ValidationEngineError,
    ValidationError,
    ValidationInputError,
    as_dataset,
    research_modules,
)
from .compare import EXPLAINED_DIFFERENCES, reconcile_results, write_report
from .parameters import (
    C3_COMPARE_FIELDS,
    C3_HORIZON,
    C3_PARAMETERS,
    C13_PARAMETERS,
    COST_MODELS,
)
from .runner import run_c3_reconciliation
from .runner_c13 import run_c13_reconciliation
from .runner_phase3 import run_phase3_reconciliation
from .runner_phase4 import run_phase4_reconciliation

__all__ = [
    "C3_COMPARE_FIELDS",
    "C3_HORIZON",
    "C3_PARAMETERS",
    "C13_PARAMETERS",
    "COST_MODELS",
    "EXPLAINED_DIFFERENCES",
    "ValidationEngineError",
    "ValidationError",
    "ValidationInputError",
    "as_dataset",
    "reconcile_results",
    "research_modules",
    "run_c3_reconciliation",
    "run_c13_reconciliation",
    "run_phase3_reconciliation",
    "run_phase4_reconciliation",
    "write_report",
]
