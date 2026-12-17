"""Versioned, reproducible, read-only research data freeze layer.

The frozen bundle stores canonical tables as Parquet with a JSON manifest of
source hashes, field definitions, price-basis/visibility policies and table
digests.  Readers verify the manifest and table hashes before exposing PyArrow
tables or read-only DuckDB views.
"""

from .builder import build_frozen_dataset
from .errors import (
    FreezeError,
    FreezeImmutabilityError,
    FreezeIntegrityError,
    FreezeManifestError,
    FreezeSourceError,
    Issue,
)
from .experiments import EXPERIMENT_FORMAT, EXPERIMENT_SCHEMA_VERSION, ExperimentStore
from .reader import FrozenDataset, TableInfo, open_frozen_dataset, verify_frozen_dataset
from .schema import (
    EVENT_SET_DESCRIPTIONS,
    FORMAT_VERSION,
    PRICE_BASIS,
    SCHEMA_VERSION,
    TABLE_ORDER,
    TABLE_SCHEMAS,
    VISIBILITY_POLICY,
    date_visible_at,
    field_definitions,
    normalize_as_of,
)

__all__ = [
    "EVENT_SET_DESCRIPTIONS",
    "EXPERIMENT_FORMAT",
    "EXPERIMENT_SCHEMA_VERSION",
    "FORMAT_VERSION",
    "PRICE_BASIS",
    "SCHEMA_VERSION",
    "TABLE_ORDER",
    "TABLE_SCHEMAS",
    "VISIBILITY_POLICY",
    "ExperimentStore",
    "FreezeError",
    "FreezeImmutabilityError",
    "FreezeIntegrityError",
    "FreezeManifestError",
    "FreezeSourceError",
    "FrozenDataset",
    "Issue",
    "TableInfo",
    "build_frozen_dataset",
    "date_visible_at",
    "field_definitions",
    "normalize_as_of",
    "open_frozen_dataset",
    "verify_frozen_dataset",
]
