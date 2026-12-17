"""Constants and shared helpers for independent statistical validation."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from qp.research.freeze.source import sha256_file
from qp.research.validation.common import normalize_value
from qp.signals.return_convention import RETURN_CONVENTION_VERSION

STATISTICS_FORMAT = "qp-research-statistics"
STATISTICS_SCHEMA_VERSION = "1.0"
STATISTICS_METHOD_VERSION = "independent-statistical-validation.v2"

BOOTSTRAP_N = 10_000
BOOTSTRAP_SEED = 20261210
PERMUTATION_N = 10_000
PERMUTATION_SEED = 20261211
BLOCK_LENGTH = 4
ALPHA = 0.05
MIN_SPLIT_CLUSTERS = 12
ROLLING_OOS_TEST_YEARS = (2021, 2022, 2023, 2024, 2025)
ROLLING_OOS_PURGE_RULE = (
    "expanding walk-forward training rows require exit_date strictly before the test year start; "
    "training labels crossing the boundary are excluded and counted"
)
BOOTSTRAP_ROBUSTNESS_SEEDS = (BOOTSTRAP_SEED, BOOTSTRAP_SEED + 1, BOOTSTRAP_SEED + 2)
BOOTSTRAP_ROBUSTNESS_MAX_DRAWS = 2_000

FULL_YEARS = (2020, 2021, 2022, 2023, 2024, 2025)
PARTIAL_YEAR = 2026
WALK_YEARS = (2020, 2021, 2022, 2023, 2024, 2025, 2026)
ROLLING_WINDOWS = ((2020, 2022), (2021, 2023), (2022, 2024), (2023, 2025), (2024, 2026))
SPLITS = {
    "early_2020_2022": (2020, 2021, 2022),
    "late_2023_2025": (2023, 2024, 2025),
}
PAIRED_COMPARISONS = (
    ("c13", "ew_same_pool_20d", "c13_minus_ew_same_pool_20d"),
    ("c13", "ew_broad_20d", "c13_minus_ew_broad_20d"),
    ("ew_same_pool_20d", "ew_broad_20d", "ew_same_pool_minus_ew_broad_20d"),
)

PACKAGE_DIR = Path(__file__).resolve().parent


def statistics_code_version() -> dict[str, Any]:
    files = {path.name: sha256_file(path) for path in sorted(PACKAGE_DIR.glob("*.py")) if path.is_file()}
    return {
        "method_version": STATISTICS_METHOD_VERSION,
        "statistics_package": files,
        "return_convention": RETURN_CONVENTION_VERSION,
    }


def statistics_parameters(*, bootstrap_n: int, permutation_n: int) -> dict[str, Any]:
    return {
        "method_version": STATISTICS_METHOD_VERSION,
        "return_convention": RETURN_CONVENTION_VERSION,
        "bootstrap_n": int(bootstrap_n),
        "bootstrap_seed": BOOTSTRAP_SEED,
        "permutation_n": int(permutation_n),
        "permutation_seed": PERMUTATION_SEED,
        "block_length": BLOCK_LENGTH,
        "alpha": ALPHA,
        "walk_forward_years": list(WALK_YEARS),
        "rolling_windows": [list(window) for window in ROLLING_WINDOWS],
        "splits": {name: list(years) for name, years in SPLITS.items()},
        "full_years": list(FULL_YEARS),
        "partial_year": PARTIAL_YEAR,
        "min_split_clusters": MIN_SPLIT_CLUSTERS,
        "rolling_oos_test_years": list(ROLLING_OOS_TEST_YEARS),
        "rolling_oos_purge_rule": ROLLING_OOS_PURGE_RULE,
        "bootstrap_robustness_seeds": list(BOOTSTRAP_ROBUSTNESS_SEEDS),
        "bootstrap_robustness_max_draws": BOOTSTRAP_ROBUSTNESS_MAX_DRAWS,
        "survivorship_audit": "single_as_of_pool_check_and_disclosure",
        "same_data_exploration": True,
        "independent_unseen_holdout": False,
        "promotion_allowed": False,
    }


def _reject_non_finite(value: Any, path: str = "$") -> None:
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"non-finite numeric value at {path}: {value!r}")
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            _reject_non_finite(item, f"{path}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _reject_non_finite(item, f"{path}[{index}]")


def report_json_bytes(payload: Mapping[str, Any]) -> bytes:
    _reject_non_finite(payload)
    text = json.dumps(
        normalize_value(payload),
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    )
    return (text + "\n").encode("utf-8")


def write_statistics_report(payload: Mapping[str, Any], path: Path | str) -> Path:
    serialized = report_json_bytes(payload)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() or path.is_symlink():
        raise FileExistsError(f"refusing to overwrite existing statistics report: {path}")
    created = False
    try:
        with path.open("x", encoding="utf-8") as handle:
            created = True
            handle.write(serialized.decode("utf-8"))
    except Exception:
        if created:
            try:
                path.unlink()
            except OSError:
                pass
        raise
    return path


def canonical_report_sha256(payload: Mapping[str, Any]) -> str:
    text = json.dumps(
        normalize_value(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
