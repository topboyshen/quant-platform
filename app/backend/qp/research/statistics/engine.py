"""Independent statistical validation of verified historical recomputation results.

This module deliberately does not import the frozen phase-3/4/5 research
scripts or their bootstrap helpers.  It implements its own cluster grouping,
cluster bootstrap, sign-flip permutation tests, Holm correction, moving-block
bootstrap and temporal split/rolling summaries directly from verified
recomputation rows.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import random
import statistics
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, TypeGuard

from qp.research.recompute.common import RECOMPUTE_FORMAT, RECOMPUTE_SCHEMA_VERSION, values_close
from qp.research.validation.compare import business_value_problems, reconcile_results
from qp.research.validation.parameters import (
    C3_COMPARE_FIELDS,
    C13_REBALANCE_FIELDS,
    C13_SUMMARY_FIELDS,
    COST_MODELS,
)
from qp.research.validation.python_phase3 import PHASE3_COMPARE_FIELDS
from qp.research.validation.python_phase4 import PHASE4_COMPARE_FIELDS
from qp.signals.return_convention import RETURN_CONVENTION_VERSION

from .common import (
    ALPHA,
    BLOCK_LENGTH,
    BOOTSTRAP_N,
    BOOTSTRAP_ROBUSTNESS_MAX_DRAWS,
    BOOTSTRAP_ROBUSTNESS_SEEDS,
    BOOTSTRAP_SEED,
    HISTORICAL_WINDOW,
    MIN_SPLIT_CLUSTERS,
    PAIRED_COMPARISONS,
    PERMUTATION_N,
    PERMUTATION_SEED,
    ROLLING_OOS_PURGE_RULE,
    StatisticsWindow,
    statistics_parameters,
)
from .errors import StatisticsInputError, StatisticsVerificationError

CANDIDATES = ("C1", "C2", "C3", "C4")
CANDIDATE_MIN_CLUSTERS = {"C1": 30, "C2": MIN_SPLIT_CLUSTERS, "C3": MIN_SPLIT_CLUSTERS, "C4": MIN_SPLIT_CLUSTERS}
PORTFOLIOS = ("c13", "ew_same_pool_20d", "ew_broad_20d", "benchmark_510300")
CONSISTENCY_TOLERANCE = 1e-12
TOTAL_RETURN_TOLERANCE = 1e-9


def _finite_numbers(values: Sequence[float]) -> list[float]:
    numbers = [float(value) for value in values]
    if any(not math.isfinite(value) for value in numbers):
        raise ValueError("non-finite numeric input is not allowed")
    return numbers


def _close(left: Any, right: Any, *, tolerance: float = CONSISTENCY_TOLERANCE) -> bool:
    if left is None or right is None:
        return left is None and right is None
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        a = float(left)
        b = float(right)
        if not (math.isfinite(a) and math.isfinite(b)):
            return False
        return abs(a - b) <= tolerance * max(1.0, abs(a), abs(b))
    return left == right


def _stat_fn(stat: str):
    if stat == "mean":
        return statistics.mean
    if stat == "median":
        return statistics.median
    raise ValueError(f"unsupported statistic: {stat!r}")


def _percentile(sorted_values: Sequence[float], q: float) -> float | None:
    if not sorted_values:
        return None
    index = int(q * (len(sorted_values) - 1))
    return sorted_values[max(0, min(len(sorted_values) - 1, index))]


def bootstrap_stat(
    values: Sequence[float],
    stat: str = "mean",
    *,
    n: int = BOOTSTRAP_N,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    numbers = _finite_numbers(values)
    fn = _stat_fn(stat)
    if not numbers:
        return {"n": 0, "value": None, "ci_low": None, "ci_high": None, "p_two_sided": None}
    value = fn(numbers)
    if len(numbers) < 2 or int(n) <= 0:
        return {"n": len(numbers), "value": value, "ci_low": None, "ci_high": None, "p_two_sided": None}
    rng = random.Random(seed)
    m = len(numbers)
    draws = []
    for _ in range(int(n)):
        sample = [numbers[rng.randrange(m)] for _ in range(m)]
        draws.append(fn(sample))
    draws.sort()
    p_le = sum(1 for draw in draws if draw <= 0) / len(draws)
    p_ge = sum(1 for draw in draws if draw >= 0) / len(draws)
    return {
        "n": len(numbers),
        "value": value,
        "ci_low": _percentile(draws, 0.025),
        "ci_high": _percentile(draws, 0.975),
        "p_two_sided": min(1.0, 2.0 * min(p_le, p_ge)),
        "draws": len(draws),
        "seed": seed,
    }


def block_bootstrap_stat(
    values: Sequence[float],
    stat: str = "mean",
    *,
    block_length: int = BLOCK_LENGTH,
    n: int = BOOTSTRAP_N,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    numbers = _finite_numbers(values)
    fn = _stat_fn(stat)
    block_length = int(block_length)
    if block_length <= 0:
        raise ValueError("block_length must be positive")
    if not numbers:
        return {
            "n": 0,
            "value": None,
            "ci_low": None,
            "ci_high": None,
            "p_two_sided": None,
            "block_length": block_length,
        }
    value = fn(numbers)
    if len(numbers) < 2 or int(n) <= 0:
        return {
            "n": len(numbers),
            "value": value,
            "ci_low": None,
            "ci_high": None,
            "p_two_sided": None,
            "block_length": block_length,
        }
    rng = random.Random(seed)
    m = len(numbers)
    draws = []
    for _ in range(int(n)):
        sample: list[float] = []
        while len(sample) < m:
            start = rng.randrange(m)
            take = min(block_length, m - len(sample))
            for offset in range(take):
                sample.append(numbers[(start + offset) % m])
        draws.append(fn(sample))
    draws.sort()
    p_le = sum(1 for draw in draws if draw <= 0) / len(draws)
    p_ge = sum(1 for draw in draws if draw >= 0) / len(draws)
    return {
        "n": len(numbers),
        "value": value,
        "ci_low": _percentile(draws, 0.025),
        "ci_high": _percentile(draws, 0.975),
        "p_two_sided": min(1.0, 2.0 * min(p_le, p_ge)),
        "block_length": block_length,
        "draws": len(draws),
        "seed": seed,
    }


def permutation_test(
    values: Sequence[float],
    *,
    n: int = PERMUTATION_N,
    seed: int = PERMUTATION_SEED,
) -> dict[str, Any]:
    numbers = _finite_numbers(values)
    if not numbers:
        return {
            "n": 0,
            "observed_mean": None,
            "p_two_sided": None,
            "p_one_sided_positive": None,
            "n_permutations": int(n),
            "seed": seed,
        }
    m = len(numbers)
    observed = statistics.mean(numbers)
    if int(n) <= 0:
        return {
            "n": m,
            "observed_mean": observed,
            "p_two_sided": None,
            "p_one_sided_positive": None,
            "n_permutations": 0,
            "seed": seed,
        }
    rng = random.Random(seed)
    count_absolute = 0
    count_positive = 0
    abs_observed = abs(observed)
    for _ in range(int(n)):
        total = 0.0
        for value in numbers:
            total += -value if rng.getrandbits(1) else value
        permuted = total / m
        if abs(permuted) >= abs_observed - 1e-15:
            count_absolute += 1
        if permuted >= observed - 1e-15:
            count_positive += 1
    return {
        "n": m,
        "observed_mean": observed,
        "p_two_sided": count_absolute / int(n),
        "p_one_sided_positive": count_positive / int(n),
        "n_permutations": int(n),
        "seed": seed,
    }


def holm_correction(
    pvalues: Mapping[str, float | None],
    *,
    family_size: int | None = None,
    alpha: float = ALPHA,
) -> dict[str, dict[str, Any]]:
    total = len(pvalues) if family_size is None else int(family_size)
    if total <= 0:
        raise ValueError("family_size must be positive")
    non_null = [(name, float(value)) for name, value in pvalues.items() if value is not None]
    ordered = sorted(non_null, key=lambda item: (item[1], str(item[0])))
    output: dict[str, dict[str, Any]] = {}
    stopped = False
    running_adjusted = 0.0
    for index, (name, p_value) in enumerate(ordered):
        factor = total - index
        threshold = alpha / factor if factor > 0 else None
        reject = (not stopped) and threshold is not None and p_value <= threshold
        if not reject:
            stopped = True
        adjusted = min(1.0, p_value * factor) if factor > 0 else 1.0
        running_adjusted = max(running_adjusted, adjusted)
        output[name] = {
            "p": p_value,
            "rank": index + 1,
            "threshold": threshold,
            "adjusted_p": running_adjusted,
            "reject": reject,
        }
    for name, value in pvalues.items():
        if value is None:
            output[name] = {
                "p": None,
                "rank": None,
                "threshold": None,
                "adjusted_p": None,
                "reject": False,
            }
    return output


def build_event_clusters(
    events: Sequence[Mapping[str, Any]],
    candidate: str,
    cost_model: str,
) -> list[dict[str, Any]]:
    grouped: dict[tuple[int, int], list[tuple[Mapping[str, Any], dt.date]]] = defaultdict(list)
    for row in events:
        if row.get("candidate") != candidate or row.get("cost_model") != cost_model:
            continue
        decision = dt.date.fromisoformat(str(row["decision_date"])[:10])
        iso = decision.isocalendar()
        grouped[(iso.year, iso.week)].append((row, decision))
    clusters: list[dict[str, Any]] = []
    for key in sorted(grouped):
        items = grouped[key]
        matured = [row for row, _day in items if row.get("status") == "matured" and row.get("net_return") is not None]
        net_values = _finite_numbers([row["net_return"] for row in matured])
        excess_values = _finite_numbers(
            [row["excess_return"] for row in matured if row.get("excess_return") is not None]
        )
        clusters.append(
            {
                "week": [int(key[0]), int(key[1])],
                "year": min(day.year for _row, day in items),
                "n_events": len(items),
                "n_matured": len(matured),
                "net": statistics.mean(net_values) if net_values else None,
                "excess": statistics.mean(excess_values) if excess_values else None,
            }
        )
    return clusters


def _window_metrics(
    usable_clusters: Sequence[Mapping[str, Any]],
    *,
    nboot: int,
    nperm: int,
    min_clusters: int,
) -> dict[str, Any]:
    net_values = [float(cluster["net"]) for cluster in usable_clusters if cluster.get("net") is not None]
    excess_values = [float(cluster["excess"]) for cluster in usable_clusters if cluster.get("excess") is not None]
    net_mean = bootstrap_stat(net_values, "mean", n=nboot, seed=BOOTSTRAP_SEED)
    net_median = bootstrap_stat(net_values, "median", n=nboot, seed=BOOTSTRAP_SEED)
    excess_mean = bootstrap_stat(excess_values, "mean", n=nboot, seed=BOOTSTRAP_SEED)
    perm_net = permutation_test(net_values, n=nperm, seed=PERMUTATION_SEED)
    perm_excess = permutation_test(excess_values, n=nperm, seed=PERMUTATION_SEED)
    return {
        "n_clusters": len(usable_clusters),
        "n_usable_excess_clusters": len(excess_values),
        "mean_net": net_mean["value"],
        "mean_net_ci_low": net_mean["ci_low"],
        "mean_net_ci_high": net_mean["ci_high"],
        "p_two_sided_mean_net": net_mean["p_two_sided"],
        "median_net": net_median["value"],
        "median_net_ci_low": net_median["ci_low"],
        "median_net_ci_high": net_median["ci_high"],
        "mean_excess": excess_mean["value"],
        "mean_excess_ci_low": excess_mean["ci_low"],
        "mean_excess_ci_high": excess_mean["ci_high"],
        "p_two_sided_mean_excess": excess_mean["p_two_sided"],
        "median_excess": statistics.median(excess_values) if excess_values else None,
        "net_win_rate": sum(1 for value in net_values if value > 0) / len(net_values) if net_values else None,
        "excess_win_rate": sum(1 for value in excess_values if value > 0) / len(excess_values)
        if excess_values
        else None,
        "permutation": perm_net,
        "permutation_mean_excess": perm_excess,
        "sample_ok": len(net_values) >= int(min_clusters),
    }


def _double_metrics(
    usable_clusters: Sequence[Mapping[str, Any]],
    *,
    nboot: int,
    nperm: int,
) -> dict[str, Any]:
    values = [float(cluster["net"]) for cluster in usable_clusters if cluster.get("net") is not None]
    mean_boot = bootstrap_stat(values, "mean", n=nboot, seed=BOOTSTRAP_SEED)
    median_boot = bootstrap_stat(values, "median", n=nboot, seed=BOOTSTRAP_SEED)
    return {
        "n_clusters": len(usable_clusters),
        "mean_net": mean_boot["value"],
        "mean_net_ci_low": mean_boot["ci_low"],
        "mean_net_ci_high": mean_boot["ci_high"],
        "median_net": median_boot["value"],
        "median_net_ci_low": median_boot["ci_low"],
        "median_net_ci_high": median_boot["ci_high"],
        "permutation": permutation_test(values, n=nperm, seed=PERMUTATION_SEED),
    }


def _compare_published(pairs: Sequence[tuple[str, Any, Any]]) -> dict[str, Any]:
    mismatches = [
        {"field": field, "published": published, "replicated": replicated}
        for field, published, replicated in pairs
        if not _close(published, replicated)
    ]
    return {
        "ok": not mismatches,
        "tolerance": CONSISTENCY_TOLERANCE,
        "mismatches": mismatches,
    }


def _cluster_year_stats(
    usable: Sequence[Mapping[str, Any]],
    double_usable: Sequence[Mapping[str, Any]],
    year: int,
    *,
    min_clusters: int,
) -> dict[str, Any]:
    subset = [cluster for cluster in usable if cluster["year"] == year]
    net_values = [float(cluster["net"]) for cluster in subset if cluster.get("net") is not None]
    excess_values = [float(cluster["excess"]) for cluster in subset if cluster.get("excess") is not None]
    double_values = [
        float(cluster["net"]) for cluster in double_usable if cluster["year"] == year and cluster.get("net") is not None
    ]
    mean_net = statistics.mean(net_values) if net_values else None
    mean_excess = statistics.mean(excess_values) if excess_values else None
    return {
        "year": year,
        "n_clusters": len(subset),
        "n_events": sum(int(cluster["n_events"]) for cluster in subset),
        "n_matured": sum(int(cluster["n_matured"]) for cluster in subset),
        "mean_net": mean_net,
        "median_net": statistics.median(net_values) if net_values else None,
        "mean_excess": mean_excess,
        "median_excess": statistics.median(excess_values) if excess_values else None,
        "double_mean_net": statistics.mean(double_values) if double_values else None,
        "positive_mean_net": bool(mean_net is not None and mean_net > 0),
        "positive_mean_excess": bool(mean_excess is not None and mean_excess > 0),
        "sample_ok": len(net_values) >= int(min_clusters),
    }


def _rolling_summary(
    usable: Sequence[Mapping[str, Any]],
    start_year: int,
    end_year: int,
    *,
    window: StatisticsWindow,
    min_clusters: int,
) -> dict[str, Any]:
    subset = [cluster for cluster in usable if start_year <= cluster["year"] <= end_year]
    net_values = [float(cluster["net"]) for cluster in subset if cluster.get("net") is not None]
    excess_values = [float(cluster["excess"]) for cluster in subset if cluster.get("excess") is not None]
    mean_net = statistics.mean(net_values) if net_values else None
    mean_excess = statistics.mean(excess_values) if excess_values else None
    return {
        "start_year": start_year,
        "end_year": end_year,
        "n_clusters": len(subset),
        "n_events": sum(int(cluster["n_events"]) for cluster in subset),
        "n_matured": sum(int(cluster["n_matured"]) for cluster in subset),
        "mean_net": mean_net,
        "median_net": statistics.median(net_values) if net_values else None,
        "mean_excess": mean_excess,
        "median_excess": statistics.median(excess_values) if excess_values else None,
        "positive_mean_net": bool(mean_net is not None and mean_net > 0),
        "positive_mean_excess": bool(mean_excess is not None and mean_excess > 0),
        "sample_ok": len(net_values) >= int(min_clusters),
        **window.rolling_flags(start_year, end_year),
    }


def _split_summary(
    usable: Sequence[Mapping[str, Any]],
    double_usable: Sequence[Mapping[str, Any]],
    years: tuple[int, ...],
    *,
    nboot: int,
    nperm: int,
    min_clusters: int,
) -> dict[str, Any]:
    subset = [cluster for cluster in usable if cluster["year"] in years]
    double_subset = [cluster for cluster in double_usable if cluster["year"] in years]
    primary = _window_metrics(subset, nboot=nboot, nperm=nperm, min_clusters=min_clusters)
    double_values = [float(cluster["net"]) for cluster in double_subset if cluster.get("net") is not None]
    return {
        "years": list(years),
        "n_clusters": len(subset),
        "n_events": sum(int(cluster["n_events"]) for cluster in subset),
        "n_matured": sum(int(cluster["n_matured"]) for cluster in subset),
        "primary": primary,
        "double_cost": {
            "n_clusters": len(double_subset),
            "mean_net": statistics.mean(double_values) if double_values else None,
            "median_net": statistics.median(double_values) if double_values else None,
        },
        "sample_ok": primary["sample_ok"],
        "positive_mean_net": bool(primary["mean_net"] is not None and primary["mean_net"] > 0),
        "positive_mean_excess": bool(primary["mean_excess"] is not None and primary["mean_excess"] > 0),
    }


def _leave_one_year_out_clusters(
    usable: Sequence[Mapping[str, Any]],
    *,
    min_clusters: int,
    window: StatisticsWindow = HISTORICAL_WINDOW,
) -> dict[str, Any]:
    years = sorted({int(cluster["year"]) for cluster in usable if cluster.get("net") is not None})
    folds: dict[str, dict[str, Any]] = {}
    for year in years:
        rest = [cluster for cluster in usable if int(cluster["year"]) != year and cluster.get("net") is not None]
        net_values = [float(cluster["net"]) for cluster in rest]
        excess_values = [float(cluster["excess"]) for cluster in rest if cluster.get("excess") is not None]
        mean_net = statistics.mean(net_values) if net_values else None
        mean_excess = statistics.mean(excess_values) if excess_values else None
        folds[str(year)] = {
            "dropped_year": year,
            "partial_dropped": year in window.partial_years,
            "n_clusters": len(net_values),
            "n_events": sum(int(cluster["n_events"]) for cluster in rest),
            "n_matured": sum(int(cluster["n_matured"]) for cluster in rest),
            "mean_net": mean_net,
            "median_net": statistics.median(net_values) if net_values else None,
            "mean_excess": mean_excess,
            "median_excess": statistics.median(excess_values) if excess_values else None,
            "positive_mean_net": bool(mean_net is not None and mean_net > 0),
            "sample_ok": len(net_values) >= int(min_clusters),
        }
    evaluable = [item for item in folds.values() if item["n_clusters"] > 0]
    return {
        "years": years,
        "folds": folds,
        "all_remaining_positive": bool(evaluable) and all(item["positive_mean_net"] for item in evaluable),
        "all_sample_ok": bool(evaluable) and all(item["sample_ok"] for item in evaluable),
    }


def _bootstrap_robustness(usable: Sequence[Mapping[str, Any]], *, nboot: int) -> dict[str, Any]:
    net_values = [float(cluster["net"]) for cluster in usable if cluster.get("net") is not None]
    draws = max(0, min(int(nboot), BOOTSTRAP_ROBUSTNESS_MAX_DRAWS))
    results = []
    for seed in BOOTSTRAP_ROBUSTNESS_SEEDS:
        result = bootstrap_stat(net_values, "mean", n=draws, seed=seed)
        results.append(
            {
                "seed": seed,
                "value": result["value"],
                "ci_low": result["ci_low"],
                "ci_high": result["ci_high"],
                "p_two_sided": result["p_two_sided"],
            }
        )
    ci_lows = [item["ci_low"] for item in results if item["ci_low"] is not None]
    ci_highs = [item["ci_high"] for item in results if item["ci_high"] is not None]
    pvalues = [item["p_two_sided"] for item in results if item["p_two_sided"] is not None]
    return {
        "n_clusters": len(net_values),
        "n_draws_per_seed": draws,
        "seeds": list(BOOTSTRAP_ROBUSTNESS_SEEDS),
        "results": results,
        "ci_low_range": [min(ci_lows), max(ci_lows)] if ci_lows else None,
        "ci_high_range": [min(ci_highs), max(ci_highs)] if ci_highs else None,
        "p_two_sided_range": [min(pvalues), max(pvalues)] if pvalues else None,
        "ci_excludes_zero_all_seeds": bool(ci_lows and ci_highs)
        and all(low > 0 or high < 0 for low, high in zip(ci_lows, ci_highs, strict=True)),
        "p_below_0_05_all_seeds": bool(pvalues) and all(value < 0.05 for value in pvalues),
        "p_below_0_05_any_seed": any(value < 0.05 for value in pvalues),
    }


def _parse_event_date(row: Mapping[str, Any], field: str) -> dt.date | None:
    value = row.get(field)
    if value is None:
        return None
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except ValueError as exc:
        raise StatisticsInputError(f"invalid {field} in recomputation event row: {value!r}") from exc


def _simple_metrics(usable: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    net_values = [float(cluster["net"]) for cluster in usable if cluster.get("net") is not None]
    excess_values = [float(cluster["excess"]) for cluster in usable if cluster.get("excess") is not None]
    mean_net = statistics.mean(net_values) if net_values else None
    mean_excess = statistics.mean(excess_values) if excess_values else None
    return {
        "n_clusters": len(net_values),
        "n_events": sum(int(cluster["n_events"]) for cluster in usable),
        "n_matured": sum(int(cluster["n_matured"]) for cluster in usable),
        "mean_net": mean_net,
        "median_net": statistics.median(net_values) if net_values else None,
        "mean_excess": mean_excess,
        "median_excess": statistics.median(excess_values) if excess_values else None,
        "positive_mean_net": bool(mean_net is not None and mean_net > 0),
    }


def _rolling_oos_candidate(
    events: Sequence[Mapping[str, Any]],
    candidate: str,
    cost_model: str,
    *,
    nboot: int,
    nperm: int,
    min_clusters: int,
    window: StatisticsWindow = HISTORICAL_WINDOW,
) -> dict[str, Any]:
    rows = [row for row in events if row.get("candidate") == candidate and row.get("cost_model") == cost_model]
    folds: list[dict[str, Any]] = []
    leakage_checks_ok = True
    pooled_test_rows: list[Mapping[str, Any]] = []
    for year in window.oos_test_years:
        start = dt.date(year, 1, 1)
        end = dt.date(year, 12, 31)
        train_rows: list[Mapping[str, Any]] = []
        test_rows: list[Mapping[str, Any]] = []
        purged = 0
        undated = 0
        for row in rows:
            decision = _parse_event_date(row, "decision_date")
            if decision is None:
                raise StatisticsInputError(f"recomputation event row lacks decision_date for {candidate}")
            if start <= decision <= end:
                test_rows.append(row)
                continue
            if decision >= start:
                continue
            if row.get("status") != "matured" or row.get("net_return") is None:
                continue
            exit_date = _parse_event_date(row, "exit_date")
            if exit_date is None:
                undated += 1
                continue
            if exit_date < start:
                train_rows.append(row)
            else:
                purged += 1
        leaked = [
            row
            for row in train_rows
            if (row_exit := _parse_event_date(row, "exit_date")) is not None and row_exit >= start
        ]
        if leaked or any(
            (row_decision := _parse_event_date(row, "decision_date")) is not None and row_decision >= start
            for row in train_rows
        ):
            leakage_checks_ok = False
        train_clusters = build_event_clusters(train_rows, candidate, cost_model)
        test_clusters = build_event_clusters(test_rows, candidate, cost_model)
        usable_train = [cluster for cluster in train_clusters if cluster.get("net") is not None]
        usable_test = [cluster for cluster in test_clusters if cluster.get("net") is not None]
        train_metrics = _simple_metrics(usable_train)
        test_metrics = _window_metrics(usable_test, nboot=nboot, nperm=nperm, min_clusters=min_clusters)
        sign_consistent = (
            train_metrics["mean_net"] is not None
            and test_metrics["mean_net"] is not None
            and (train_metrics["mean_net"] > 0) == (test_metrics["mean_net"] > 0)
        )
        folds.append(
            {
                "test_year": year,
                "purge_boundary": start.isoformat(),
                "n_train_events": len(train_rows),
                "n_train_clusters": train_metrics["n_clusters"],
                "train": train_metrics,
                "n_purged_training_label_overlap": purged,
                "n_undated_training_rows": undated,
                "n_test_events": len(test_rows),
                "test_clusters": len(usable_test),
                "test_sample_ok": test_metrics["sample_ok"],
                "test": test_metrics,
                "positive_test_mean_net": bool(test_metrics["mean_net"] is not None and test_metrics["mean_net"] > 0),
                "sign_consistent_with_train": bool(sign_consistent),
                "label_overlap_check_ok": not leaked
                and all(
                    (row_exit := _parse_event_date(row, "exit_date")) is not None and row_exit < start
                    for row in train_rows
                ),
            }
        )
        pooled_test_rows.extend(test_rows)
    pooled_clusters = build_event_clusters(pooled_test_rows, candidate, cost_model)
    usable_pooled = [cluster for cluster in pooled_clusters if cluster.get("net") is not None]
    pooled_metrics = _window_metrics(usable_pooled, nboot=nboot, nperm=nperm, min_clusters=min_clusters)
    positive_years = [fold["test_year"] for fold in folds if fold["positive_test_mean_net"]]
    sample_ok_years = [fold["test_year"] for fold in folds if fold["test_sample_ok"]]
    return {
        "method": "purged_expanding_walk_forward_diagnostic",
        "purge_rule": ROLLING_OOS_PURGE_RULE,
        "test_years": list(window.oos_test_years),
        "excluded_partial_year": window.partial_year,
        "excluded_partial_years": list(window.partial_years),
        "folds": folds,
        "pooled_oos": {
            "years": list(window.oos_test_years),
            "n_events": len(pooled_test_rows),
            "n_clusters": len(usable_pooled),
            "primary": pooled_metrics,
        },
        "positive_test_years": positive_years,
        "positive_test_year_count": len(positive_years),
        "test_sample_ok_years": sample_ok_years,
        "sign_consistent_years": [fold["test_year"] for fold in folds if fold["sign_consistent_with_train"]],
        "label_leakage_check_ok": bool(leakage_checks_ok),
        "note": "Expanding walk-forward diagnostic on fixed pre-registered candidates; not an unseen holdout.",
    }


def _portfolio_leave_one_year_out(
    yearly_values: Mapping[str, float], *, window: StatisticsWindow = HISTORICAL_WINDOW
) -> dict[str, Any]:
    folds: dict[str, dict[str, Any]] = {}
    for dropped in window.full_years:
        remaining = [year for year in window.full_years if year != dropped]
        missing = [year for year in remaining if str(year) not in yearly_values]
        if missing or not remaining:
            folds[str(dropped)] = {
                "dropped_year": dropped,
                "available": False,
                "missing_years": missing,
            }
            continue
        product = math.prod(1.0 + float(yearly_values[str(year)]) for year in remaining)
        cumulative = product - 1.0
        folds[str(dropped)] = {
            "dropped_year": dropped,
            "available": True,
            "remaining_years": remaining,
            "cumulative_return": cumulative,
            "annualized": _annualize(cumulative, len(remaining)),
            "positive": cumulative > 0,
        }
    available = [item for item in folds.values() if item["available"]]
    return {
        "base_years": list(window.full_years),
        "partial_year_excluded": window.partial_year,
        "partial_years_excluded": list(window.partial_years),
        "folds": folds,
        "all_available_folds_positive": bool(available) and all(item["positive"] for item in available),
    }


def _analyze_candidate(
    events: Sequence[Mapping[str, Any]],
    candidate: str,
    published: Mapping[str, Any],
    *,
    min_clusters: int,
    nboot: int,
    nperm: int,
    window: StatisticsWindow = HISTORICAL_WINDOW,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    primary_rows = [row for row in events if row.get("candidate") == candidate and row.get("cost_model") == "primary"]
    if not primary_rows:
        raise StatisticsInputError(f"recomputation report has no primary event rows for candidate {candidate}")
    all_primary_clusters = build_event_clusters(events, candidate, "primary")
    all_double_clusters = build_event_clusters(events, candidate, "double")
    usable_primary = [cluster for cluster in all_primary_clusters if cluster.get("net") is not None]
    usable_double = [cluster for cluster in all_double_clusters if cluster.get("net") is not None]
    primary = _window_metrics(usable_primary, nboot=nboot, nperm=nperm, min_clusters=min_clusters)
    double = _double_metrics(usable_double, nboot=nboot, nperm=nperm)
    n_events = len(primary_rows)
    n_matured = sum(1 for row in primary_rows if row.get("status") == "matured")
    full_primary = {"n_events": n_events, "n_matured": n_matured, **primary}
    full_primary["sample_ok"] = bool(
        len(usable_primary) >= min_clusters and len({cluster["year"] for cluster in usable_primary}) >= 3
    )
    full_double = {"n_clusters": len(usable_double), **double}

    published_primary = published.get("primary", {}) if isinstance(published, Mapping) else {}
    published_auxiliary = published.get("auxiliary", {}) if isinstance(published, Mapping) else {}
    published_double = published.get("double_cost", {}) if isinstance(published, Mapping) else {}
    pairs: list[tuple[str, Any, Any]] = [
        ("n_events", published.get("n_events"), n_events),
        ("n_matured", published.get("n_matured"), n_matured),
        ("n_clusters", published.get("n_clusters"), full_primary["n_clusters"]),
    ]
    for key in (
        "mean_net",
        "median_net",
        "mean_net_ci_low",
        "mean_net_ci_high",
        "p_two_sided_mean_net",
        "median_net_ci_low",
        "median_net_ci_high",
        "net_win_rate",
    ):
        pairs.append((f"primary.{key}", published_primary.get(key), full_primary.get(key)))
    for key, our_key in (
        ("mean_excess", "mean_excess"),
        ("mean_excess_ci_low", "mean_excess_ci_low"),
        ("mean_excess_ci_high", "mean_excess_ci_high"),
        ("median_excess", "median_excess"),
        ("excess_win_rate", "excess_win_rate"),
    ):
        pairs.append((f"auxiliary.{key}", published_auxiliary.get(key), full_primary.get(our_key)))
    for key in ("mean_net", "median_net", "mean_net_ci_low", "mean_net_ci_high"):
        pairs.append((f"double_cost.{key}", published_double.get(key), full_double.get(key)))
    consistency = _compare_published(pairs)

    yearly = [
        _cluster_year_stats(usable_primary, usable_double, year, min_clusters=min_clusters) for year in window.years
    ]
    rolling = [
        _rolling_summary(usable_primary, start, end, min_clusters=min_clusters, window=window)
        for start, end in window.rolling_windows
    ]
    splits = {
        name: _split_summary(
            usable_primary,
            usable_double,
            years,
            nboot=nboot,
            nperm=nperm,
            min_clusters=MIN_SPLIT_CLUSTERS,
        )
        for name, years in window.splits.items()
    }
    positive_years = [item["year"] for item in yearly if item["positive_mean_net"]]
    stability = {
        "positive_years": positive_years,
        "positive_year_count": len(positive_years),
        "years_with_clusters": [item["year"] for item in yearly if item["n_clusters"] > 0],
        "positive_rolling_3y_windows": [
            f"{item['start_year']}-{item['end_year']}" for item in rolling if item["positive_mean_net"]
        ],
        "positive_rolling_3y_count": sum(1 for item in rolling if item["positive_mean_net"]),
        "early_positive_mean_net": splits.get("early_2020_2022", {}).get("positive_mean_net"),
        "late_positive_mean_net": splits.get("late_2023_2025", {}).get("positive_mean_net"),
        "early_sample_ok": splits.get("early_2020_2022", {}).get("sample_ok"),
        "late_sample_ok": splits.get("late_2023_2025", {}).get("sample_ok"),
    }
    entry = {
        "candidate": candidate,
        "min_clusters": int(min_clusters),
        "full_sample": {
            "n_events": n_events,
            "n_matured": n_matured,
            "n_clusters": full_primary["n_clusters"],
            "primary": full_primary,
            "double_cost": full_double,
            "consistency": consistency,
        },
        "walk_forward_yearly": yearly,
        "rolling_3y": rolling,
        "splits": splits,
        "stability": stability,
        "leave_one_year_out": _leave_one_year_out_clusters(usable_primary, min_clusters=min_clusters, window=window),
        "leave_one_year_out_double_cost": _leave_one_year_out_clusters(
            usable_double, min_clusters=min_clusters, window=window
        ),
        "rolling_oos": _rolling_oos_candidate(
            events,
            candidate,
            "primary",
            nboot=nboot,
            nperm=nperm,
            min_clusters=min_clusters,
            window=window,
        ),
        "bootstrap_robustness": _bootstrap_robustness(usable_primary, nboot=nboot),
    }
    errors = [] if consistency["ok"] else [{"scope": f"phase4.{candidate}.full_sample", **consistency}]
    return entry, errors


def _phase3_cross_check(
    candidates_result: Mapping[str, Mapping[str, Any]],
    phase3: Mapping[str, Any],
) -> dict[str, Any]:
    full_sample = phase3.get("full_sample")
    timing_slices = phase3.get("timing_slices")
    full_ref = full_sample.get("h20") if isinstance(full_sample, Mapping) else None
    critical = timing_slices.get("critical") if isinstance(timing_slices, Mapping) else None
    critical_ref = critical.get("h20") if isinstance(critical, Mapping) else None
    if not isinstance(full_ref, Mapping) or not isinstance(critical_ref, Mapping):
        raise StatisticsInputError("recomputation report lacks phase-3 T+20 reference metrics")
    checks = []
    mismatches = []
    for candidate, reference in (("C1", full_ref), ("C2", critical_ref)):
        primary = candidates_result[candidate]["full_sample"]["primary"]
        for field in (
            "n_matured",
            "mean_net",
            "median_net",
            "mean_excess",
            "median_excess",
        ):
            published = reference.get(field)
            replicated = primary.get(field)
            check = {
                "candidate": candidate,
                "field": field,
                "phase3": published,
                "independent": replicated,
                "match": _close(published, replicated),
            }
            checks.append(check)
            if not check["match"]:
                mismatches.append(check)
    return {
        "ok": not mismatches,
        "checks": checks,
        "mismatches": mismatches,
    }


def _yearly_values(portfolio: Mapping[str, Any]) -> dict[str, float]:
    yearly = portfolio.get("yearly")
    if not isinstance(yearly, Mapping):
        return {}
    result: dict[str, float] = {}
    for year, value in yearly.items():
        if value is not None:
            numeric = float(value)
            if not math.isfinite(numeric):
                raise StatisticsInputError(f"non-finite yearly return for {year}: {value!r}")
            result[str(year)] = numeric
    return dict(sorted(result.items()))


def _compounded(yearly_values: Mapping[str, float], years: Sequence[int]) -> float | None:
    if any(str(year) not in yearly_values for year in years):
        return None
    product = 1.0
    for year in years:
        product *= 1.0 + yearly_values[str(year)]
    return product - 1.0


def _annualize(cumulative: float | None, year_count: int) -> float | None:
    if cumulative is None or year_count <= 0:
        return None
    base = 1.0 + cumulative
    if base <= 0:
        return None
    return base ** (1.0 / year_count) - 1.0


def _portfolio_interval_returns(portfolio: Mapping[str, Any]) -> list[dict[str, Any]]:
    rebalances = portfolio.get("rebalances")
    if not isinstance(rebalances, list):
        return []
    points: list[tuple[str, float]] = []
    seen_dates: set[str] = set()
    for row in rebalances:
        if not isinstance(row, Mapping):
            continue
        execute = row.get("execute_date")
        nav = row.get("nav_close")
        if execute is None or nav is None:
            continue
        execute_text = str(execute)
        if execute_text in seen_dates:
            raise StatisticsVerificationError(f"duplicate rebalance execute_date: {execute_text}")
        seen_dates.add(execute_text)
        nav_value = float(nav)
        if not math.isfinite(nav_value) or nav_value <= 0:
            raise StatisticsVerificationError(f"non-positive or non-finite nav_close at {execute_text}: {nav!r}")
        points.append((execute_text, nav_value))
    points.sort(key=lambda item: item[0])
    intervals = []
    for index in range(1, len(points)):
        previous_date, previous_nav = points[index - 1]
        current_date, current_nav = points[index]
        intervals.append(
            {
                "start_date": previous_date,
                "end_date": current_date,
                "return": current_nav / previous_nav - 1.0,
            }
        )
    return intervals


def _analyze_portfolio(
    name: str,
    portfolio: Mapping[str, Any],
    *,
    nboot: int,
    nperm: int,
    window: StatisticsWindow = HISTORICAL_WINDOW,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    yearly_values = _yearly_values(portfolio)
    years = sorted(int(year) for year in yearly_values)
    positive_years = [year for year in years if yearly_values[str(year)] > 0]
    metrics = portfolio.get("metrics")
    published_total = metrics.get("total_return") if isinstance(metrics, Mapping) else None
    compounded_total = math.prod(1.0 + value for value in yearly_values.values()) - 1.0 if yearly_values else None
    diff = (
        abs(float(compounded_total) - float(published_total))
        if compounded_total is not None and published_total is not None
        else None
    )
    return_status = portfolio.get("return_status")
    if return_status == "available":
        yearly_ok = bool(
            compounded_total is not None
            and published_total is not None
            and diff is not None
            and diff <= TOTAL_RETURN_TOLERANCE * max(1.0, abs(float(published_total)))
        )
    else:
        yearly_ok = bool(compounded_total is None and published_total is None)
    yearly_consistency = {
        "ok": yearly_ok,
        "published_total_return": published_total,
        "compounded_from_yearly": compounded_total,
        "abs_diff": diff,
        "tolerance": TOTAL_RETURN_TOLERANCE,
    }

    rolling_windows = []
    for start, end in window.rolling_windows:
        window_years = tuple(range(start, end + 1))
        cumulative = _compounded(yearly_values, window_years)
        flags = window.rolling_flags(start, end)
        annualized = None if flags["includes_partial_year"] else _annualize(cumulative, len(window_years))
        rolling_windows.append(
            {
                "start_year": start,
                "end_year": end,
                "available": cumulative is not None,
                "cumulative_return": cumulative,
                "window_start": max(window.start, dt.date(start, 1, 1)).isoformat(),
                "window_end": min(window.end, dt.date(end, 12, 31)).isoformat(),
                "annualized": annualized,
                "annualization_status": "partial_year"
                if flags["includes_partial_year"]
                else ("available" if annualized is not None else "unavailable"),
                **flags,
            }
        )
    rolling_3y = {
        "windows": rolling_windows,
        "available_windows": sum(1 for item in rolling_windows if item["available"]),
        "positive_windows": [
            f"{item['start_year']}-{item['end_year']}"
            for item in rolling_windows
            if item["available"] and item["cumulative_return"] is not None and item["cumulative_return"] > 0
        ],
    }
    split_results = {}
    for split_name, split_years in window.splits.items():
        cumulative = _compounded(yearly_values, split_years)
        missing = [year for year in split_years if str(year) not in yearly_values]
        split_results[split_name] = {
            "years": list(split_years),
            "available": cumulative is not None,
            "missing_years": missing,
            "cumulative_return": cumulative,
            "annualized": _annualize(cumulative, len(split_years)),
        }

    intervals = _portfolio_interval_returns(portfolio)
    period_returns: dict[str, Any] = {
        "available": len(intervals) >= 1,
        "method": "rebalance_close_to_close",
        "reason": None if len(intervals) >= 1 else "fewer_than_two_rebalances_with_nav_close",
        "n": len(intervals),
        "start_date": intervals[0]["start_date"] if intervals else None,
        "end_date": intervals[-1]["end_date"] if intervals else None,
        "mean": None,
        "median": None,
        "std": None,
        "positive_rate": None,
        "mean_block_bootstrap": None,
        "mean_permutation": None,
        "excluded_segments": [
            "initial stub before first rebalance close",
            "final segment after last rebalance close",
        ],
    }
    if intervals:
        values = [item["return"] for item in intervals]
        period_returns.update(
            mean=statistics.mean(values),
            median=statistics.median(values),
            std=statistics.stdev(values) if len(values) >= 2 else None,
            positive_rate=sum(1 for value in values if value > 0) / len(values),
            mean_block_bootstrap=block_bootstrap_stat(
                values,
                "mean",
                block_length=BLOCK_LENGTH,
                n=nboot,
                seed=BOOTSTRAP_SEED,
            ),
            mean_permutation=permutation_test(values, n=nperm, seed=PERMUTATION_SEED),
        )

    entry = {
        "portfolio": name,
        "return_status": portfolio.get("return_status"),
        "yearly": {
            "returns": yearly_values,
            "years": years,
            "positive_years": positive_years,
            "n_years": len(years),
            "n_positive_years": len(positive_years),
            "partial_year": window.partial_year,
            "partial_year_return": yearly_values.get(str(window.partial_year)),
            "partial_years": list(window.partial_years),
            "partial_year_returns": {str(y): yearly_values.get(str(y)) for y in window.partial_years},
        },
        "yearly_consistency": yearly_consistency,
        "rolling_3y_calendar": rolling_3y,
        "splits": split_results,
        "period_returns": period_returns,
        "leave_one_year_out": _portfolio_leave_one_year_out(yearly_values, window=window),
    }
    errors = [] if yearly_ok else [{"scope": f"phase5.{name}.yearly_consistency", **yearly_consistency}]
    return entry, errors


def _paired_comparisons(
    portfolios: Mapping[str, Mapping[str, Any]],
    *,
    nboot: int,
    nperm: int,
) -> dict[str, Any]:
    interval_maps: dict[str, dict[tuple[str, str], float]] = {}
    for name in PORTFOLIOS:
        if name not in portfolios:
            continue
        intervals = _portfolio_interval_returns(portfolios[name])
        interval_maps[name] = {(item["start_date"], item["end_date"]): item["return"] for item in intervals}
    output: dict[str, Any] = {}
    for left_name, right_name, alias in PAIRED_COMPARISONS:
        if left_name not in interval_maps or right_name not in interval_maps:
            output[alias] = {"available": False, "reason": "portfolio_unavailable"}
            continue
        left = interval_maps[left_name]
        right = interval_maps[right_name]
        common_keys = sorted(set(left) & set(right), key=lambda item: (item[1], item[0]))
        if not common_keys:
            output[alias] = {"available": False, "reason": "no_common_rebalance_intervals"}
            continue
        diffs = [left[key] - right[key] for key in common_keys]
        output[alias] = {
            "available": True,
            "left": left_name,
            "right": right_name,
            "n": len(diffs),
            "start_date": common_keys[0][0],
            "end_date": common_keys[-1][1],
            "mean_diff": statistics.mean(diffs),
            "median_diff": statistics.median(diffs),
            "std_diff": statistics.stdev(diffs) if len(diffs) >= 2 else None,
            "positive_rate": sum(1 for value in diffs if value > 0) / len(diffs),
            "mean_block_bootstrap": block_bootstrap_stat(
                diffs,
                "mean",
                block_length=BLOCK_LENGTH,
                n=nboot,
                seed=BOOTSTRAP_SEED,
            ),
            "permutation": permutation_test(diffs, n=nperm, seed=PERMUTATION_SEED),
        }
    return output


RECOMPUTE_VERIFICATION_CASES = {
    "c3": "c3_t20",
    "c13": "c13_same_pool",
    "phase4": "phase4_c1_c4",
    "phase3": "phase3_t5_t10_t20",
}
VERIFICATION_KEY_FIELDS = {
    "c3": ("event_id", "cost_model"),
    "c13": ("record_type", "portfolio", "execute_date"),
    "phase3": ("horizon", "cost_model", "code", "data_date"),
    "phase4": ("candidate", "cost_model", "code", "data_date"),
}
VERIFICATION_COMPARE_FIELDS = {
    "c3": C3_COMPARE_FIELDS,
    "c13": tuple(dict.fromkeys([*C13_REBALANCE_FIELDS, *C13_SUMMARY_FIELDS])),
    "phase3": PHASE3_COMPARE_FIELDS,
    "phase4": PHASE4_COMPARE_FIELDS,
}
_HEX_DIGITS = frozenset("0123456789abcdef")


def _json_normalize(value: Any) -> Any:
    if isinstance(value, dt.datetime):
        return value.isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        return value
    if isinstance(value, Mapping):
        return {str(key): _json_normalize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_normalize(item) for item in value]
    return value


def _verification_report_bytes(payload: Mapping[str, Any]) -> bytes:
    text = json.dumps(
        _json_normalize(payload),
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    )
    return (text + "\n").encode("utf-8")


def _strict_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_verification_summary_counts(case: str, summary: Mapping[str, Any]) -> None:
    if summary.get("accepted") is not True:
        raise StatisticsInputError(f"recomputation report verification summary is not accepted for {case}")
    unexplained = summary.get("n_unexplained")
    if not _strict_int(unexplained) or unexplained != 0:
        raise StatisticsInputError(f"recomputation report summary unexplained count is invalid for {case}")
    integrity_errors = summary.get("integrity_errors")
    if not isinstance(integrity_errors, list) or integrity_errors:
        raise StatisticsInputError(f"recomputation report verification has integrity errors for {case}")
    n_keys = summary.get("n_keys")
    if not _strict_int(n_keys) or n_keys <= 0:
        raise StatisticsInputError(f"recomputation report verification has zero or invalid coverage for {case}")
    n_matched = summary.get("n_matched_keys")
    if not _strict_int(n_matched) or n_matched < 0:
        raise StatisticsInputError(f"recomputation report matched key count is invalid for {case}")
    n_diff = summary.get("n_diff_keys")
    if not _strict_int(n_diff) or n_diff < 0 or n_matched + n_diff != n_keys:
        raise StatisticsInputError(f"recomputation report key counts are inconsistent for {case}")
    difference_count = summary.get("difference_count")
    if not _strict_int(difference_count) or difference_count < 0:
        raise StatisticsInputError(f"recomputation report difference count is invalid for {case}")
    explained_count = summary.get("explained_count")
    n_explained = summary.get("n_explained")
    if not _strict_int(explained_count) or explained_count < 0:
        raise StatisticsInputError(f"recomputation report explained count is invalid for {case}")
    if not _strict_int(n_explained) or n_explained != explained_count:
        raise StatisticsInputError(f"recomputation report explained counts disagree for {case}")
    if difference_count != n_explained + unexplained:
        raise StatisticsInputError(f"recomputation report difference counts are inconsistent for {case}")
    if (n_diff == 0) != (difference_count == 0):
        raise StatisticsInputError(f"recomputation report key/difference counts disagree for {case}")
    for field in ("field_diff_counts", "diff_type_counts"):
        counts = summary.get(field)
        if not isinstance(counts, Mapping):
            raise StatisticsInputError(f"recomputation report {field} is missing for {case}")
        total = 0
        for value in counts.values():
            if not _strict_int(value) or value < 0:
                raise StatisticsInputError(f"recomputation report {field} has an invalid count for {case}")
            total += value
        if total != difference_count:
            raise StatisticsInputError(f"recomputation report {field} does not sum to difference_count for {case}")
    if summary.get("coverage_complete") is False:
        raise StatisticsInputError(f"recomputation report coverage is incomplete for {case}")
    if summary.get("no_events") is True:
        raise StatisticsInputError(f"recomputation report has no events and cannot count as sample evidence for {case}")
    n_expected = summary.get("n_expected_keys")
    if n_expected is not None:
        if not _strict_int(n_expected) or n_expected <= 0 or n_expected != n_keys:
            raise StatisticsInputError(f"recomputation report expected coverage is invalid for {case}")


def _load_actual_verification_report(
    case: str,
    entry: Mapping[str, Any],
    expected_digest: str,
    *,
    base_dir: Path | str | None = None,
) -> Mapping[str, Any]:
    digest = expected_digest.lower()
    path_value = entry.get("path")
    embedded = entry.get("report")
    actual_report: Any = None
    if isinstance(path_value, str) and path_value.strip():
        path = Path(path_value)
        if not path.is_absolute():
            candidates: list[Path] = []
            if base_dir is not None:
                candidates.append(Path(base_dir) / path)
            candidates.append(Path.cwd() / path)
            resolved = next((candidate for candidate in candidates if candidate.is_file()), None)
            if resolved is None:
                raise StatisticsInputError(f"verification report file for {case} is unreadable: {path_value}")
            path = resolved
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise StatisticsInputError(f"verification report file for {case} is unreadable: {exc}") from exc
        if hashlib.sha256(raw).hexdigest() != digest:
            raise StatisticsInputError(f"verification report file digest does not match report_sha256 for {case}")
        try:
            actual_report = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise StatisticsInputError(f"verification report file for {case} is not valid JSON: {exc}") from exc
        if embedded is not None:
            if not isinstance(embedded, Mapping):
                raise StatisticsInputError(f"embedded verification report for {case} is not an object")
            if hashlib.sha256(_verification_report_bytes(embedded)).hexdigest() != digest:
                raise StatisticsInputError(f"embedded verification report digest differs for {case}")
            if _json_normalize(embedded) != _json_normalize(actual_report):
                raise StatisticsInputError(f"embedded and on-disk verification reports differ for {case}")
    elif embedded is not None:
        if not isinstance(embedded, Mapping):
            raise StatisticsInputError(f"embedded verification report for {case} is not an object")
        if hashlib.sha256(_verification_report_bytes(embedded)).hexdigest() != digest:
            raise StatisticsInputError(f"embedded verification report content does not match report_sha256 for {case}")
        actual_report = embedded
    else:
        raise StatisticsInputError(
            f"recomputation report verification for {case} has neither original report content nor a report path"
        )
    if not isinstance(actual_report, Mapping):
        raise StatisticsInputError(f"original verification report for {case} is not a JSON object")
    return actual_report


def _replay_verification_report(
    case: str,
    actual_report: Mapping[str, Any],
    actual_summary: Mapping[str, Any],
    *,
    expected_keys: Mapping[str, Sequence[Sequence[Any]]] | None,
) -> None:
    """Recompute reconciliation from the original report details and compare its outcome."""

    verification_case = RECOMPUTE_VERIFICATION_CASES[case]
    key_fields = VERIFICATION_KEY_FIELDS[case]
    compare_fields = VERIFICATION_COMPARE_FIELDS[case]
    events = actual_report.get("events")
    if not isinstance(events, list):
        raise StatisticsInputError(f"original verification report events are missing for {case}")
    required_fields = tuple(dict.fromkeys([*key_fields, *compare_fields]))
    python_rows: list[Mapping[str, Any]] = []
    sql_rows: list[Mapping[str, Any]] = []
    derived_keys: list[tuple[Any, ...]] = []
    for event in events:
        if not isinstance(event, Mapping):
            raise StatisticsInputError(f"original verification report event is not an object for {case}")
        key = event.get("key")
        if not isinstance(key, Mapping) or any(field not in key for field in key_fields):
            raise StatisticsInputError(f"original verification report event key is malformed for {case}")
        python_row = event.get("python")
        sql_row = event.get("sql")
        if not isinstance(python_row, Mapping) or not isinstance(sql_row, Mapping):
            raise StatisticsInputError(f"original verification report event lacks python/sql details for {case}")
        for engine_name, row in (("python", python_row), ("sql", sql_row)):
            missing_fields = [field for field in required_fields if field not in row]
            if missing_fields:
                raise StatisticsInputError(
                    f"original verification report event {engine_name} detail lacks fields for {case}: "
                    f"{missing_fields[:5]}"
                )
            for field in key_fields:
                if _json_normalize(row.get(field)) != _json_normalize(key.get(field)):
                    raise StatisticsInputError(
                        f"original verification report event {engine_name} key field {field!r} disagrees with "
                        f"the outer key for {case}"
                    )
        python_rows.append(dict(python_row))
        sql_rows.append(dict(sql_row))
        derived_keys.append(tuple(key.get(field) for field in key_fields))
    replay_expected: Sequence[Sequence[Any]] | None
    if expected_keys is not None:
        raw_expected = expected_keys.get(case)
        if not isinstance(raw_expected, Sequence) or isinstance(raw_expected, (str, bytes)):
            raise StatisticsInputError(f"frozen dataset has no expected key set for {case}")
        replay_expected = raw_expected
    else:
        replay_expected = derived_keys
    replayed = reconcile_results(
        verification_case,
        left_name="python",
        left_rows=python_rows,
        right_name="sql",
        right_rows=sql_rows,
        key_fields=key_fields,
        compare_fields=compare_fields,
        expected_keys=replay_expected,
    )
    replayed_summary = replayed.get("summary")
    if not isinstance(replayed_summary, Mapping) or replayed_summary.get("accepted") is not True:
        details = replayed_summary if isinstance(replayed_summary, Mapping) else {}
        raise StatisticsInputError(
            f"original verification report details do not reconcile for {case}: "
            f"n_unexplained={details.get('n_unexplained')!r} "
            f"integrity_errors={len(details.get('integrity_errors') or [])}"
        )
    if _json_normalize(replayed_summary) != _json_normalize(actual_summary):
        raise StatisticsInputError(
            f"original verification report summary disagrees with its recomputed details for {case}"
        )
    replayed_events = replayed.get("events")
    if not isinstance(replayed_events, list):
        raise StatisticsInputError(f"recomputed reconciliation lacks events for {case}")
    replay_by_key: dict[tuple[Any, ...], Mapping[str, Any]] = {}
    for entry in replayed_events:
        if not isinstance(entry, Mapping):
            continue
        entry_key = entry.get("key")
        if not isinstance(entry_key, Mapping):
            continue
        replay_by_key[tuple(_json_normalize(entry_key.get(field)) for field in key_fields)] = entry
    for event in events:
        key = event["key"]
        normalized_key = tuple(_json_normalize(key.get(field)) for field in key_fields)
        replay_event = replay_by_key.get(normalized_key)
        if replay_event is None:
            raise StatisticsInputError(f"recomputed reconciliation lacks event {normalized_key!r} for {case}")
        if bool(event.get("match")) != bool(replay_event.get("match")):
            raise StatisticsInputError(
                f"original verification report match flag disagrees with recomputed details for {case}: "
                f"{normalized_key!r}"
            )
        if _json_normalize(event.get("diffs")) != _json_normalize(replay_event.get("diffs")):
            raise StatisticsInputError(
                f"original verification report differences disagree with recomputed details for {case}: "
                f"{normalized_key!r}"
            )


def _require_verified_fields(
    label: str,
    row: Mapping[str, Any],
    verified: Mapping[str, Any],
    fields: Sequence[str],
) -> None:
    # These are copies of the Python rows, not a fresh comparison against SQL.
    # The cross-engine tolerance was already applied during reconciliation.
    for field in fields:
        if field not in row or not values_close(row[field], verified[field], tolerance=0.0):
            raise StatisticsInputError(f"{label} {field} differs from verified detail")


def _bind_phase4_events(
    events: Sequence[Mapping[str, Any]],
    verified: Sequence[Mapping[str, Any]],
) -> None:
    key_fields = VERIFICATION_KEY_FIELDS["phase4"]
    remaining = {tuple(row[field] for field in key_fields): row for row in verified}
    for row in events:
        key = tuple(row.get(field) for field in key_fields)
        if not all(isinstance(value, str) for value in key) or key not in remaining:
            raise StatisticsInputError(f"phase4 duplicate or unverified event: {key!r}")
        expected = remaining.pop(key)
        if row.get("event_key") != f"{expected['code']}@{expected['data_date']}":
            raise StatisticsInputError(f"phase4 event_key differs from verified detail for {key!r}")
        _require_verified_fields(f"phase4 event {key!r}", row, expected, PHASE4_COMPARE_FIELDS)
    if remaining:
        raise StatisticsInputError(f"phase4 missing verified event: {next(iter(remaining))!r}")


def _bind_phase5_portfolios(
    portfolios: Mapping[str, Any],
    verified: Sequence[Mapping[str, Any]],
) -> None:
    remaining = {(row["record_type"], row["portfolio"], row["execute_date"]): row for row in verified}
    metric_fields = ("total_return", "cagr", "vol", "sharpe", "max_drawdown")
    summary_fields = [field for field in C13_SUMMARY_FIELDS if field != "portfolio" and field not in metric_fields]
    rebalance_fields = [field for field in C13_REBALANCE_FIELDS if field != "portfolio"]
    for name, portfolio in portfolios.items():
        label = f"phase5 portfolio {name}"
        summary = remaining.pop(("summary", name, None), None)
        metrics = portfolio.get("metrics")
        rebalances = portfolio.get("rebalances")
        if summary is None or not isinstance(metrics, Mapping) or not isinstance(rebalances, list):
            raise StatisticsInputError(f"{label} lacks verified summary, metrics or rebalances")
        _require_verified_fields(label, portfolio, summary, summary_fields)
        _require_verified_fields(label, metrics, summary, metric_fields)
        if not _strict_int(summary["rebalances_count"]) or len(rebalances) != summary["rebalances_count"]:
            raise StatisticsInputError(f"{label} rebalance count differs from verified detail")
        for row in rebalances:
            day = row.get("execute_date") if isinstance(row, Mapping) else None
            key = ("rebalance", name, day)
            if not isinstance(day, str) or key not in remaining:
                raise StatisticsInputError(f"{label} duplicate or unverified rebalance: {day!r}")
            _require_verified_fields(f"{label} rebalance {day}", row, remaining.pop(key), rebalance_fields)
    if remaining:
        raise StatisticsInputError(f"phase5 missing verified detail: {next(iter(remaining))!r}")


def validate_recomputation_report(
    report: Mapping[str, Any],
    *,
    expected_coverage: Mapping[str, int] | None = None,
    expected_keys: Mapping[str, Sequence[Sequence[Any]]] | None = None,
    report_base_dir: Path | str | None = None,
) -> None:
    if not isinstance(report, Mapping):
        raise StatisticsInputError("recomputation report must be a JSON object")
    if report.get("format") != RECOMPUTE_FORMAT:
        raise StatisticsInputError(f"unsupported recomputation report format: {report.get('format')!r}")
    if report.get("schema_version") != RECOMPUTE_SCHEMA_VERSION:
        raise StatisticsInputError(f"unsupported recomputation schema version: {report.get('schema_version')!r}")
    parameters = report.get("parameters")
    if not isinstance(parameters, Mapping) or parameters.get("return_convention") != RETURN_CONVENTION_VERSION:
        raise StatisticsInputError("recomputation report does not declare the canonical return convention")
    dataset = report.get("dataset")
    if not isinstance(dataset, Mapping):
        raise StatisticsInputError("recomputation report lacks dataset metadata")
    verification = report.get("verification")
    if not isinstance(verification, Mapping):
        raise StatisticsInputError("recomputation report lacks verification metadata")
    verified_rows: dict[str, list[Mapping[str, Any]]] = {}
    for case in ("c3", "c13", "phase4", "phase3"):
        entry = verification.get(case)
        if not isinstance(entry, Mapping) or entry.get("accepted") is not True:
            raise StatisticsInputError(f"recomputation report verification is not accepted for {case}")
        unexplained = entry.get("n_unexplained")
        if not _strict_int(unexplained) or unexplained != 0:
            raise StatisticsInputError(
                f"recomputation report has invalid unexplained verification count for {case}: {unexplained!r}"
            )
        summary = entry.get("summary")
        if not isinstance(summary, Mapping):
            raise StatisticsInputError(f"recomputation report verification summary is missing for {case}")
        _validate_verification_summary_counts(case, summary)
        for field in (
            "n_keys",
            "n_matched_keys",
            "n_diff_keys",
            "difference_count",
            "n_expected_keys",
            "no_events",
            "coverage_complete",
        ):
            if field in entry and entry.get(field) != summary.get(field):
                raise StatisticsInputError(
                    f"recomputation report verification {field} disagrees with summary for {case}"
                )
        if entry.get("no_events") is True:
            raise StatisticsInputError(f"recomputation report verification marks no events for {case}")
        if entry.get("coverage_complete") is False:
            raise StatisticsInputError(f"recomputation report verification marks incomplete coverage for {case}")
        report_sha = entry.get("report_sha256")
        if (
            not isinstance(report_sha, str)
            or len(report_sha) != 64
            or any(character not in _HEX_DIGITS for character in report_sha.lower())
        ):
            raise StatisticsInputError(f"recomputation report verification lacks a valid report_sha256 for {case}")
        actual_report = _load_actual_verification_report(case, entry, report_sha, base_dir=report_base_dir)
        verification_case = RECOMPUTE_VERIFICATION_CASES[case]
        if actual_report.get("case") != verification_case:
            raise StatisticsInputError(f"original verification report case differs for {case}")
        actual_dataset = actual_report.get("dataset")
        if not isinstance(actual_dataset, Mapping):
            raise StatisticsInputError(f"original verification report lacks dataset identity for {case}")
        for field in ("dataset_id", "content_sha256", "manifest_sha256"):
            if actual_dataset.get(field) != dataset.get(field):
                raise StatisticsInputError(f"original verification report dataset identity differs for {case}: {field}")
        if _json_normalize(actual_dataset.get("research_window")) != _json_normalize(dataset.get("research_window")):
            raise StatisticsInputError(f"original verification report research window differs for {case}")
        if case in {"c3", "phase3", "phase4"}:
            actual_parameters = actual_report.get("parameters")
            actual_models = actual_parameters.get("cost_models") if isinstance(actual_parameters, Mapping) else None
            if not isinstance(actual_models, Mapping) or _json_normalize(actual_models) != _json_normalize(COST_MODELS):
                raise StatisticsInputError(f"{case} verification report cost models differ from the frozen protocol")
        actual_summary = actual_report.get("summary")
        if not isinstance(actual_summary, Mapping):
            raise StatisticsInputError(f"original verification report lacks summary for {case}")
        _validate_verification_summary_counts(case, actual_summary)
        if _json_normalize(summary) != _json_normalize(actual_summary):
            raise StatisticsInputError(
                f"recomputation report verification summary differs from original report content for {case}"
            )
        events = actual_report.get("events")
        if not isinstance(events, list) or len(events) != actual_summary["n_keys"]:
            raise StatisticsInputError(f"original verification report event coverage differs for {case}")
        key_fields = VERIFICATION_KEY_FIELDS[case]
        compare_fields = VERIFICATION_COMPARE_FIELDS[case]
        seen_keys: set[tuple[Any, ...]] = set()
        for event in events:
            if not isinstance(event, Mapping):
                raise StatisticsInputError(f"original verification report event is not an object for {case}")
            key = event.get("key")
            if not isinstance(key, Mapping) or any(field not in key for field in key_fields):
                raise StatisticsInputError(f"original verification report event key is malformed for {case}")
            normalized_key = tuple(_json_normalize(key.get(field)) for field in key_fields)
            if normalized_key in seen_keys:
                raise StatisticsInputError(
                    f"original verification report contains duplicate event key for {case}: {normalized_key!r}"
                )
            seen_keys.add(normalized_key)
            for engine_name in ("python", "sql"):
                row = event.get(engine_name)
                if not isinstance(row, Mapping):
                    raise StatisticsInputError(
                        f"original verification report event lacks {engine_name} detail for {case}"
                    )
                for problem in business_value_problems(verification_case, row, compare_fields):
                    raise StatisticsInputError(
                        f"original verification report event {normalized_key!r} has invalid {engine_name} "
                        f"{problem['field']}: {problem['reason']}"
                    )
        _replay_verification_report(case, actual_report, actual_summary, expected_keys=expected_keys)
        if expected_keys is not None:
            raw_expected = expected_keys.get(case)
            if not isinstance(raw_expected, Sequence) or isinstance(raw_expected, (str, bytes)):
                raise StatisticsInputError(f"frozen dataset has no expected key set for {case}")
            expected_norm: set[tuple[Any, ...]] = set()
            for expected_key in raw_expected:
                if len(expected_key) != len(key_fields):
                    raise StatisticsInputError(f"expected key length mismatch for {case}")
                expected_norm.add(tuple(_json_normalize(value) for value in expected_key))
            expected = len(expected_norm)
            if expected <= 0:
                raise StatisticsInputError(f"frozen dataset has no expected coverage for {case}")
            if seen_keys != expected_norm:
                missing = sorted(str(key) for key in expected_norm - seen_keys)[:3]
                extra = sorted(str(key) for key in seen_keys - expected_norm)[:3]
                raise StatisticsInputError(
                    f"original verification report event keys differ from frozen input for {case}: "
                    f"missing={missing} extra={extra}"
                )
            if summary["n_keys"] != expected:
                raise StatisticsInputError(
                    f"recomputation report coverage for {case} differs from frozen input: "
                    f"{summary['n_keys']} != {expected}"
                )
            if summary.get("n_expected_keys") is not None and summary.get("n_expected_keys") != expected:
                raise StatisticsInputError(f"recomputation report expected coverage differs for {case}")
        elif expected_coverage is not None:
            expected = expected_coverage.get(case, 0)
            if not _strict_int(expected) or expected <= 0:
                raise StatisticsInputError(f"frozen dataset has no expected coverage for {case}")
            if summary["n_keys"] != expected:
                raise StatisticsInputError(
                    f"recomputation report coverage for {case} differs from frozen input: "
                    f"{summary['n_keys']} != {expected}"
                )
            if summary.get("n_expected_keys") is not None and summary.get("n_expected_keys") != expected:
                raise StatisticsInputError(f"recomputation report expected coverage differs for {case}")
        if case in ("phase4", "c13"):
            verified_rows[case] = [event["python"] for event in events]
    results = report.get("results")
    if not isinstance(results, Mapping):
        raise StatisticsInputError("recomputation report lacks results")
    for phase in ("phase3", "phase4", "phase5"):
        if not isinstance(results.get(phase), Mapping):
            raise StatisticsInputError(f"recomputation report lacks required phase: {phase}")
    phase4 = results["phase4"]
    candidates = phase4.get("candidates")
    if not isinstance(candidates, Mapping) or not all(name in candidates for name in CANDIDATES):
        raise StatisticsInputError("phase4 candidates C1-C4 are required for statistical validation")
    for name in CANDIDATES:
        candidate_entry = candidates.get(name)
        if not isinstance(candidate_entry, Mapping):
            raise StatisticsInputError(f"phase4 candidate {name} must be a JSON object")
        for section in ("primary", "auxiliary", "double_cost"):
            if not isinstance(candidate_entry.get(section), Mapping):
                raise StatisticsInputError(f"phase4 candidate {name}.{section} must be a JSON object")
    events = phase4.get("events")
    if not isinstance(events, list) or not events or not all(isinstance(row, Mapping) for row in events):
        raise StatisticsInputError("phase4 event rows must be a non-empty list of JSON objects")
    meta = phase4.get("meta")
    if meta is not None:
        if not isinstance(meta, Mapping):
            raise StatisticsInputError("phase4 meta must be a JSON object")
        min_clusters = meta.get("min_clusters")
        if min_clusters is not None:
            if not isinstance(min_clusters, Mapping):
                raise StatisticsInputError("phase4 meta.min_clusters must be a JSON object")
            for name, expected in CANDIDATE_MIN_CLUSTERS.items():
                if name in min_clusters:
                    value = min_clusters[name]
                    if isinstance(value, bool) or not isinstance(value, int) or value != expected:
                        raise StatisticsInputError(
                            f"phase4 meta.min_clusters for {name} differs from protocol: {value!r} != {expected}"
                        )
    phase5 = results["phase5"]
    portfolios = phase5.get("portfolios")
    if not isinstance(portfolios, Mapping) or set(portfolios) != set(PORTFOLIOS):
        raise StatisticsInputError("phase5 portfolios are required for statistical validation")
    for name in PORTFOLIOS:
        if not isinstance(portfolios.get(name), Mapping):
            raise StatisticsInputError(f"phase5 portfolio {name} must be a JSON object")
    _bind_phase4_events(events, verified_rows["phase4"])
    _bind_phase5_portfolios(portfolios, verified_rows["c13"])
    phase3 = results["phase3"]
    full_sample = phase3.get("full_sample")
    timing_slices = phase3.get("timing_slices")
    full_h20 = full_sample.get("h20") if isinstance(full_sample, Mapping) else None
    critical = timing_slices.get("critical") if isinstance(timing_slices, Mapping) else None
    critical_h20 = critical.get("h20") if isinstance(critical, Mapping) else None
    if not isinstance(full_h20, Mapping):
        raise StatisticsInputError("phase3 full_sample.h20 is required for T+20 cross-check")
    if not isinstance(critical_h20, Mapping):
        raise StatisticsInputError("phase3 critical T+20 slice is required for cross-check")


def analyze_recomputation_report(
    report: Mapping[str, Any],
    *,
    bootstrap_n: int = BOOTSTRAP_N,
    permutation_n: int = PERMUTATION_N,
    expected_keys: Mapping[str, Sequence[Sequence[Any]]] | None = None,
    report_base_dir: Path | str | None = None,
) -> dict[str, Any]:
    if int(bootstrap_n) <= 0 or int(permutation_n) <= 0:
        raise StatisticsInputError("bootstrap_n and permutation_n must be positive")
    validate_recomputation_report(
        report,
        expected_keys=expected_keys,
        report_base_dir=report_base_dir,
    )
    window = StatisticsWindow.from_manifest(report["dataset"].get("research_window"))
    results = report["results"]
    phase4 = results["phase4"]
    candidates_result: dict[str, Any] = {}
    consistency_errors: list[dict[str, Any]] = []
    for candidate in CANDIDATES:
        min_clusters = CANDIDATE_MIN_CLUSTERS[candidate]
        entry, errors = _analyze_candidate(
            phase4["events"],
            candidate,
            phase4["candidates"][candidate],
            min_clusters=min_clusters,
            nboot=int(bootstrap_n),
            nperm=int(permutation_n),
            window=window,
        )
        candidates_result[candidate] = entry
        consistency_errors.extend(errors)
    phase3_check = _phase3_cross_check(candidates_result, results["phase3"])
    if not phase3_check["ok"]:
        consistency_errors.append({"scope": "phase3_t20_cross_check", **phase3_check})
    holm = {
        "full_sample": holm_correction(
            {
                candidate: candidates_result[candidate]["full_sample"]["primary"]["permutation"]["p_two_sided"]
                for candidate in CANDIDATES
            },
            family_size=len(CANDIDATES),
            alpha=ALPHA,
        ),
        "splits": {
            split_name: holm_correction(
                {
                    candidate: candidates_result[candidate]["splits"][split_name]["primary"]["permutation"][
                        "p_two_sided"
                    ]
                    for candidate in CANDIDATES
                },
                family_size=len(CANDIDATES),
                alpha=ALPHA,
            )
            for split_name in window.splits
        },
    }
    candidate_verdicts = {}
    for candidate in CANDIDATES:
        rolling_oos = candidates_result[candidate]["rolling_oos"]
        candidate_verdicts[candidate] = {
            "full_sample_permutation_holm_reject": holm["full_sample"][candidate]["reject"],
            "early_split_permutation_holm_reject": holm["splits"]
            .get("early_2020_2022", {})
            .get(candidate, {})
            .get("reject"),
            "late_split_permutation_holm_reject": holm["splits"]
            .get("late_2023_2025", {})
            .get(candidate, {})
            .get("reject"),
            "rolling_oos_positive_test_years": rolling_oos["positive_test_year_count"],
            "rolling_oos_pooled_permutation_p": rolling_oos["pooled_oos"]["primary"]["permutation"]["p_two_sided"],
            "confirmed_v2": False,
            "confirmation_status": "unconfirmed_no_unseen_holdout",
        }

    portfolios_result: dict[str, Any] = {}
    for name in PORTFOLIOS:
        entry, errors = _analyze_portfolio(
            name,
            results["phase5"]["portfolios"][name],
            nboot=int(bootstrap_n),
            nperm=int(permutation_n),
            window=window,
        )
        portfolios_result[name] = entry
        consistency_errors.extend(errors)
    paired = _paired_comparisons(results["phase5"]["portfolios"], nboot=int(bootstrap_n), nperm=int(permutation_n))
    paired_pvalues = {
        alias: (entry.get("permutation", {}).get("p_two_sided") if entry.get("available") else None)
        for alias, entry in paired.items()
    }
    paired_holm = holm_correction(
        paired_pvalues,
        family_size=len(PAIRED_COMPARISONS),
        alpha=ALPHA,
    )
    if consistency_errors:
        summary_text = ", ".join(str(item.get("scope")) for item in consistency_errors[:5])
        raise StatisticsVerificationError(
            f"independent statistical replication disagrees with recomputation: {summary_text}"
        )

    yearly_consistency_ok = all(entry["yearly_consistency"]["ok"] for entry in portfolios_result.values())
    summary = {
        "phase4_full_replication_ok": all(
            entry["full_sample"]["consistency"]["ok"] for entry in candidates_result.values()
        ),
        "phase3_t20_cross_check_ok": phase3_check["ok"],
        "phase5_yearly_consistency_ok": yearly_consistency_ok,
        "candidates": candidate_verdicts,
        "paired_comparisons_holm": paired_holm,
        "portfolios": {
            name: {
                "yearly_consistency_ok": entry["yearly_consistency"]["ok"],
                "positive_year_count": entry["yearly"]["n_positive_years"],
                "period_returns_available": entry["period_returns"]["available"],
                "period_mean": entry["period_returns"]["mean"],
                "period_mean_block_bootstrap_p": (
                    entry["period_returns"]["mean_block_bootstrap"]["p_two_sided"]
                    if entry["period_returns"]["mean_block_bootstrap"] is not None
                    else None
                ),
            }
            for name, entry in portfolios_result.items()
        },
        "promotion_allowed": False,
        "independent_unseen_holdout": False,
        "same_data_exploration": True,
        "warnings": [
            "candidates_and_pool_were_selected_on_the_same_full_sample_not_blind_oos",
            "no_independent_unseen_holdout",
            *[f"{year}_is_a_partial_year_in_research_window" for year in window.partial_years],
            "portfolio_period_returns_are_rebalance_close_to_close_intervals_not_daily_nav",
            "period_returns_exclude_initial_stub_and_final_segment_after_last_rebalance",
            "paired_comparisons_use_common_rebalance_intervals_and_dependent_family_holm_is_exploratory",
            "rolling_oos_is_purged_expanding_diagnostic_not_unseen_holdout",
        ],
    }
    return {
        "parameters": statistics_parameters(bootstrap_n=bootstrap_n, permutation_n=permutation_n, window=window),
        "results": {
            "phase4_candidates": {
                "candidates": candidates_result,
                "holm": holm,
                "phase3_t20_cross_check": phase3_check,
                "verdicts": candidate_verdicts,
            },
            "phase5_portfolios": {
                "portfolios": portfolios_result,
                "paired_comparisons": paired,
                "holm": {"paired_period_differences": paired_holm},
                "verdicts": {
                    name: {
                        "period_returns_available": entry["period_returns"]["available"],
                        "confirmed": False,
                        "confirmation_status": "unconfirmed_no_unseen_holdout",
                    }
                    for name, entry in portfolios_result.items()
                },
            },
        },
        "summary": summary,
    }
