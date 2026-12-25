"""Constants and shared helpers for independent statistical validation."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from qp.research.freeze.source import sha256_file
from qp.research.recompute.common import partial_year_flags
from qp.research.validation.common import normalize_value
from qp.research.validation.parameters import C3_CALENDAR_END, C3_CALENDAR_START
from qp.signals.return_convention import RETURN_CONVENTION_VERSION

from .errors import StatisticsInputError

STATISTICS_FORMAT = "qp-research-statistics"
STATISTICS_SCHEMA_VERSION = "1.0"
STATISTICS_METHOD_VERSION = "independent-statistical-validation.v4"

BOOTSTRAP_N = 10_000
BOOTSTRAP_SEED = 20261210
PERMUTATION_N = 10_000
PERMUTATION_SEED = 20261211
BLOCK_LENGTH = 4
ALPHA = 0.05
MIN_SPLIT_CLUSTERS = 12
ROLLING_OOS_PURGE_RULE = (
    "expanding walk-forward training rows require exit_date strictly before the test year start; "
    "training labels crossing the boundary are excluded and counted"
)
BOOTSTRAP_ROBUSTNESS_SEEDS = (BOOTSTRAP_SEED, BOOTSTRAP_SEED + 1, BOOTSTRAP_SEED + 2)
BOOTSTRAP_ROBUSTNESS_MAX_DRAWS = 2_000

# These two splits are pre-registered. Never relabel other years as a
# pre-registered test when the frozen window changes.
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


@dataclass(frozen=True)
class StatisticsWindow:
    years: tuple[int, ...]
    partial_years: tuple[int, ...]
    start: dt.date
    end: dt.date

    @classmethod
    def from_manifest(cls, window: Mapping[str, Any]) -> StatisticsWindow:
        try:
            start = dt.date.fromisoformat(str(window["start"]))
            end = dt.date.fromisoformat(str(window["end"]))
        except (TypeError, KeyError, ValueError) as exc:
            raise StatisticsInputError("invalid frozen research_window") from exc
        if start > end:
            raise StatisticsInputError("reversed frozen research_window")
        flags = partial_year_flags((), start, end)
        return cls(
            tuple(range(start.year, end.year + 1)),
            tuple(year for year, partial in flags.items() if partial),
            start,
            end,
        )

    @property
    def full_years(self) -> tuple[int, ...]:
        return tuple(year for year in self.years if year not in self.partial_years)

    @property
    def partial_year(self) -> int | None:
        # Retain the old singular field only when it is unambiguous.
        return self.partial_years[0] if len(self.partial_years) == 1 else None

    @property
    def rolling_windows(self) -> tuple[tuple[int, int], ...]:
        return tuple((year, year + 2) for year in self.years[:-2])

    @property
    def oos_test_years(self) -> tuple[int, ...]:
        return self.full_years[1:]

    @property
    def splits(self) -> dict[str, tuple[int, ...]]:
        return {name: years for name, years in SPLITS.items() if set(years).issubset(self.full_years)}

    def rolling_flags(self, start: int, end: int) -> dict[str, Any]:
        partial = [year for year in self.partial_years if start <= year <= end]
        return {"includes_partial_year": bool(partial), "partial_years": partial}


# Default for callers describing the original protocol without a report.
# Analysis always supplies the window attested by the verification reports.
HISTORICAL_WINDOW = StatisticsWindow.from_manifest({"start": C3_CALENDAR_START, "end": C3_CALENDAR_END})


def statistics_code_version() -> dict[str, Any]:
    files = {path.name: sha256_file(path) for path in sorted(PACKAGE_DIR.glob("*.py")) if path.is_file()}
    return {
        "method_version": STATISTICS_METHOD_VERSION,
        "statistics_package": files,
        "return_convention": RETURN_CONVENTION_VERSION,
    }


def statistics_parameters(
    *, bootstrap_n: int, permutation_n: int, window: StatisticsWindow = HISTORICAL_WINDOW
) -> dict[str, Any]:
    return {
        "method_version": STATISTICS_METHOD_VERSION,
        "return_convention": RETURN_CONVENTION_VERSION,
        "bootstrap_n": int(bootstrap_n),
        "bootstrap_seed": BOOTSTRAP_SEED,
        "permutation_n": int(permutation_n),
        "permutation_seed": PERMUTATION_SEED,
        "block_length": BLOCK_LENGTH,
        "alpha": ALPHA,
        "walk_forward_years": list(window.years),
        "rolling_annualization": "geometric_full_calendar_years_only",
        "rolling_windows": [list(bounds) for bounds in window.rolling_windows],
        "splits": {name: list(years) for name, years in window.splits.items()},
        "full_years": list(window.full_years),
        "partial_year": window.partial_year,
        "partial_years": list(window.partial_years),
        "min_split_clusters": MIN_SPLIT_CLUSTERS,
        "rolling_oos_test_years": list(window.oos_test_years),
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
