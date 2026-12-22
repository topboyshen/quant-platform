"""Phase-4 four-candidate comparison recomputed from frozen inputs."""

from __future__ import annotations

import datetime as dt
import math
import statistics
from collections import Counter, defaultdict
from typing import Any

from qp.research.freeze import FrozenDataset
from qp.research.validation.parameters import LOT, NOTIONAL
from qp.research.validation.python_engine import frozen_sqlite_connection
from qp.signals.return_convention import (
    RETURN_CONVENTION_VERSION,
    compute_benchmark_return,
    compute_ledger,
)

from .common import partial_year_flags, require_accepted_report, values_close
from .errors import RecomputeInputError, RecomputeVerificationError


def _as_date(value: Any) -> dt.date:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value)[:10])


def _iso(value: Any) -> str | None:
    return _as_date(value).isoformat() if value is not None else None


def _event_rows(handle: FrozenDataset, event_set: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    seen: set[tuple[str, dt.date]] = set()
    for raw in handle.read_table("events").to_pylist():
        if raw.get("event_set") != event_set:
            continue
        code = str(raw["code"])
        data_date = _as_date(raw["data_date"])
        key = (code, data_date)
        if key in seen:
            raise RecomputeInputError(f"duplicate {event_set} event key: {code}@{data_date}")
        seen.add(key)
        allowed_dates = sorted(_as_date(day) for day in (raw.get("allowed_dates") or []))
        rows.append(
            {
                "code": code,
                "name": str(raw.get("name") or ""),
                "sector": str(raw.get("sector") or ""),
                "data_date": data_date.isoformat(),
                "first_decision_date": _as_date(raw["first_decision_date"]).isoformat(),
                "last_decision_date": _as_date(raw["last_decision_date"]).isoformat()
                if raw.get("last_decision_date") is not None
                else "",
                "days_triggered": "" if raw.get("days_triggered") is None else str(raw["days_triggered"]),
                "allowed_any": "True" if bool(raw.get("allowed_any")) else "False",
                "allowed_first": "True" if bool(raw.get("allowed_first")) else "False",
                "allowed_dates": "|".join(day.isoformat() for day in allowed_dates),
                "first_level": str(raw.get("first_level") or ""),
                "levels": str(raw.get("levels") or ""),
                "gates": str(raw.get("gates") or ""),
                "gate": str(raw.get("gate") or ""),
                "dif": "" if raw.get("dif") is None else str(raw["dif"]),
                "dea": "" if raw.get("dea") is None else str(raw["dea"]),
                "weekly_close": "" if raw.get("weekly_close") is None else str(raw["weekly_close"]),
                "close": "" if raw.get("close") is None else str(raw["close"]),
                "oil_ambiguous": ""
                if raw.get("oil_ambiguous") is None
                else ("True" if raw["oil_ambiguous"] else "False"),
            }
        )
    rows.sort(key=lambda row: (row["code"], row["data_date"]))
    return rows


def _canonical_params(cost: Any, qa: Any) -> dict[str, Any]:
    return {
        "notional": float(qa.NOTIONAL),
        "lot_size": int(qa.LOT),
        "commission_rate": float(cost.commission_rate),
        "min_commission": float(cost.min_commission),
        "slippage_rate": float(cost.slippage),
        "stamp_duty_rate": float(getattr(cost, "stamp_duty", 0.0)),
    }


def _check_protocol(qa: Any) -> None:
    if abs(float(qa.NOTIONAL) - NOTIONAL) > 1e-9 or int(qa.LOT) != LOT:
        raise RecomputeInputError("frozen phase-4 notional/lot differ from shared validation parameters")


def _verify_and_describe_result(
    *,
    candidate: str,
    result: Any,
    cost: Any,
    qa: Any,
    weekly: Any,
    bars: dict[str, dict[dt.date, Any]],
    tol: float = 1e-12,
) -> dict[str, Any]:
    params = _canonical_params(cost, qa)
    entry_price = result.entry_price
    exit_price = result.exit_price
    entry_ledger = None
    exit_ledger = None
    if entry_price is not None:
        entry_ledger = compute_ledger(
            float(entry_price),
            float(exit_price if exit_price is not None else entry_price),
            **params,
        )
        if entry_ledger is None:
            raise RecomputeVerificationError(
                f"{candidate}/{cost.name} entry ledger missing: {result.event.key} status={result.status}"
            )
    if result.status == "matured":
        if entry_price is None or exit_price is None:
            raise RecomputeVerificationError(f"{candidate}/{cost.name} matured row lacks prices: {result.event.key}")
        exit_ledger = compute_ledger(float(entry_price), float(exit_price), **params)
        if exit_ledger is None:
            raise RecomputeVerificationError(
                f"{candidate}/{cost.name} canonical ledger rejects matured row: {result.event.key}"
            )
        if result.net is None or not values_close(exit_ledger.net_return, result.net, tolerance=tol):
            raise RecomputeVerificationError(
                f"{candidate}/{cost.name} net return differs from canonical ledger: {result.event.key}"
            )
        if result.gross is None or not values_close(exit_ledger.gross_return, result.gross, tolerance=tol):
            raise RecomputeVerificationError(
                f"{candidate}/{cost.name} gross return differs from canonical ledger: {result.event.key}"
            )
        benchmark_bars = bars.get(qa.BENCHMARK_CODE, {})
        benchmark_entry = benchmark_bars.get(result.entry_date)
        benchmark_exit = benchmark_bars.get(result.exit_date)
        expected_benchmark = None
        if (
            benchmark_entry is not None
            and benchmark_exit is not None
            and weekly.tradable(benchmark_entry, "open")
            and weekly.tradable(benchmark_exit, "close")
        ):
            expected = compute_benchmark_return(float(benchmark_entry.open), float(benchmark_exit.close), **params)
            expected_benchmark = expected.net_return
        if not values_close(expected_benchmark, result.benchmark_net, tolerance=tol):
            raise RecomputeVerificationError(
                f"{candidate}/{cost.name} benchmark differs from canonical ledger: {result.event.key}"
            )
        expected_excess = (
            None if result.net is None or result.benchmark_net is None else result.net - result.benchmark_net
        )
        if not values_close(expected_excess, result.excess, tolerance=tol):
            raise RecomputeVerificationError(
                f"{candidate}/{cost.name} excess differs from net minus benchmark net: {result.event.key}"
            )

    row: dict[str, Any] = {
        "candidate": candidate,
        "cost_model": cost.name,
        "event_key": f"{result.event.code}@{result.event.data_date.isoformat()}",
        "code": result.event.code,
        "name": result.event.name,
        "sector": result.event.sector,
        "data_date": result.event.data_date.isoformat(),
        "decision_date": result.event.first_allowed_date.isoformat(),
        "first_decision_date": result.event.first_decision_date.isoformat(),
        "first_level": result.event.first_level,
        "allowed_first": bool(result.event.allowed_first),
        "status": result.status,
        "entry_date": _iso(result.entry_date),
        "exit_date": _iso(result.exit_date),
        "entry_price": entry_price,
        "exit_price": exit_price,
        "gross_return": result.gross,
        "net_return": result.net,
        "benchmark_net_return": result.benchmark_net,
        "excess_return": result.excess,
        "mdd": result.mdd,
        "benchmark_mdd": result.benchmark_mdd,
        "buy_price": entry_ledger.entry_fill if entry_ledger is not None else None,
        "shares": entry_ledger.shares if entry_ledger is not None else None,
        "buy_amount": entry_ledger.buy_amount if entry_ledger is not None else None,
        "buy_fee": entry_ledger.buy_fee if entry_ledger is not None else None,
        "cash_after_buy": entry_ledger.cash_after_buy if entry_ledger is not None else None,
        "sell_price": exit_ledger.exit_fill if exit_ledger is not None else None,
        "sell_amount": exit_ledger.sell_amount if exit_ledger is not None else None,
        "sell_fee": exit_ledger.sell_fee if exit_ledger is not None else None,
        "cash_final": exit_ledger.final_equity if exit_ledger is not None else None,
        "fees_return": exit_ledger.fees_return if exit_ledger is not None else None,
        "slippage_return": exit_ledger.slippage_return if exit_ledger is not None else None,
        "gross_return_on_notional": exit_ledger.gross_return_on_notional if exit_ledger is not None else None,
        "invested_fraction": exit_ledger.invested_fraction if exit_ledger is not None else None,
    }
    return row


def _verify_phase4_c3_against_validation(details: list[dict[str, Any]], validation_report: dict[str, Any]) -> None:
    expected = {
        (
            entry["python"]["code"],
            entry["python"]["data_date"],
            entry["python"]["cost_model"],
        ): entry["python"]
        for entry in validation_report.get("events", [])
        if entry.get("python", {}).get("selected") is True
    }
    actual = {(row["code"], row["data_date"], row["cost_model"]): row for row in details if row["candidate"] == "C3"}
    if set(actual) != set(expected):
        missing = sorted(set(expected) - set(actual))[:5]
        extra = sorted(set(actual) - set(expected))[:5]
        raise RecomputeVerificationError(
            f"phase4 C3 detail keys differ from validated C3 keys: missing={missing} extra={extra}"
        )
    for key, left in expected.items():
        right = actual[key]
        for field in (
            "status",
            "entry_date",
            "exit_date",
            "gross_return",
            "net_return",
            "benchmark_net_return",
            "excess_return",
            "mdd",
        ):
            if not values_close(left.get(field), right.get(field)):
                raise RecomputeVerificationError(
                    f"phase4 C3 {field} differs from independent validation at {key}: "
                    f"{left.get(field)!r} != {right.get(field)!r}"
                )


def _verify_phase4_against_validation(
    details: list[dict[str, Any]],
    validation_report: dict[str, Any],
) -> None:
    require_accepted_report("phase4", validation_report)
    expected = {
        (
            entry["python"]["candidate"],
            entry["python"]["cost_model"],
            entry["python"]["code"],
            entry["python"]["data_date"],
        ): entry["python"]
        for entry in validation_report.get("events", [])
    }
    actual = {(row["candidate"], row["cost_model"], row["code"], row["data_date"]): row for row in details}
    if set(actual) != set(expected):
        missing = sorted(set(expected) - set(actual))[:5]
        extra = sorted(set(actual) - set(expected))[:5]
        raise RecomputeVerificationError(
            f"phase4 details differ from validated candidate keys: missing={missing} extra={extra}"
        )
    for key, left in expected.items():
        right = actual[key]
        for field in (
            "decision_date",
            "status",
            "entry_date",
            "exit_date",
            "entry_price",
            "buy_price",
            "shares",
            "buy_amount",
            "buy_fee",
            "cash_after_buy",
            "exit_price",
            "sell_price",
            "sell_amount",
            "sell_fee",
            "cash_final",
            "gross_return",
            "net_return",
            "benchmark_net_return",
            "excess_return",
            "mdd",
            "benchmark_mdd",
        ):
            if not values_close(left.get(field), right.get(field)):
                raise RecomputeVerificationError(
                    f"phase4 {field} differs from independent validation at {key}: "
                    f"{left.get(field)!r} != {right.get(field)!r}"
                )


def _rebase_year_summary(
    summary: dict[str, Any],
    *,
    events: list[Any],
    calendar: list[dt.date],
    bars: dict[str, Any],
    qa: Any,
    weekly: Any,
    window_start: dt.date,
    window_end: dt.date,
) -> None:
    """Re-express frozen-protocol annual buckets over the dataset's actual years.

    The archived phase-4 script pins FULL_YEARS/PARTIAL_YEAR to the original
    2020-2026 history.  For other manifest windows its per-year dicts silently
    report zeros and its full-year aggregates become misleading; rebase those
    fields over the frozen calendar years while keeping all other protocol
    output untouched.  The default historical window reproduces the original
    values exactly.
    """

    primary_results = weekly.compute_horizon(events, calendar, bars, qa.PRIMARY_COST)
    partial = partial_year_flags(calendar, window_start, window_end)
    years = sorted(set(partial) | {item.entry_date.year for item in primary_results if item.entry_date is not None})
    if not years:
        years = sorted({window_start.year, window_end.year})
    full_years = [year for year in years if not partial.get(year, False)]
    frozen_full_years = [2020, 2021, 2022, 2023, 2024, 2025]

    entered = [item for item in primary_results if item.entry_price is not None]
    nonoverlap_selected = qa.nonoverlap_results(entered, weekly.HORIZON, "primary", calendar)
    nonoverlap_counts = Counter(item.entry_date.year for item in nonoverlap_selected if item.entry_date is not None)
    capacity_selected = weekly.capacity_slots(primary_results)
    capacity_counts = Counter(item.entry_date.year for item in capacity_selected if item.entry_date is not None)
    per_year_years = sorted(set(years) | set(nonoverlap_counts) | set(capacity_counts))

    def per_year(counts: Counter) -> dict[str, int]:
        return {str(year): counts.get(year, 0) for year in per_year_years}

    def full_stats(counts: Counter, *, include_minmax: bool) -> dict[str, float | int | None]:
        values = [counts.get(year, 0) for year in full_years]
        if not values:
            stats: dict[str, float | int | None] = {"full_year_median": None, "full_year_mean": None}
            if include_minmax:
                stats.update({"full_year_min": None, "full_year_max": None})
            return stats
        stats = {
            "full_year_median": statistics.median(values),
            "full_year_mean": statistics.mean(values),
        }
        if include_minmax:
            stats.update({"full_year_min": min(values), "full_year_max": max(values)})
        return stats

    nonoverlap = summary["nonoverlap_20"]
    nonoverlap["n_selected"] = len(nonoverlap_selected)
    nonoverlap["per_year"] = per_year(nonoverlap_counts)
    nonoverlap.update(full_stats(nonoverlap_counts, include_minmax=False))

    capacity = summary["capacity"]
    capacity["n_selected"] = len(capacity_selected)
    capacity["per_year"] = per_year(capacity_counts)
    capacity.update(full_stats(capacity_counts, include_minmax=True))
    if full_years == frozen_full_years and window_end == dt.date(2026, 11, 13):
        capacity["partial_2026_note"] = "2026 calendar ends 2026-11-13; excluded from full-year median"
    elif not full_years:
        capacity["partial_2026_note"] = (
            "no full calendar year in research_window; full-year aggregates are not applicable"
        )
    else:
        capacity["partial_2026_note"] = "full-year aggregates use calendar years fully covered by research_window"

    per_year_nets: dict[int, list[float | None]] = defaultdict(list)
    for item in capacity_selected:
        per_year_nets[item.entry_date.year].append(item.net)
    unresolved = capacity_selected[-1] if capacity_selected and capacity_selected[-1].net is None else None
    compounded_years: dict[str, dict[str, Any]] = {}
    raw_factors: dict[int, float | None] = {}
    for year in per_year_years:
        values = per_year_nets.get(year, [])
        tied_up = unresolved is not None and unresolved.entry_date.year <= year
        product = None if tied_up else math.prod(1.0 + value for value in values)
        raw_factors[year] = product
        compounded_years[str(year)] = {
            "n_trades": len(values),
            "compounded_return": product - 1.0 if product is not None else None,
            "profit_300k": (product - 1.0) * weekly.NOTIONAL if product is not None else None,
        }
    protocol_full_years = full_years == frozen_full_years
    compound: float | None = 1.0
    if protocol_full_years:
        for year in frozen_full_years:
            product = raw_factors.get(year)
            compound = compound * product if compound is not None and product is not None else None
    else:
        compound = None
    compounding = summary["compounding"]
    default_main_window = window_start == dt.date(2020, 1, 2) and window_end == dt.date(2026, 11, 13)
    if protocol_full_years and default_main_window:
        # Preserve the frozen protocol's presentation for the default history:
        # only the six complete years are listed in the annual compounding rows.
        compounding["years"] = {
            str(year): compounded_years[str(year)] for year in frozen_full_years if str(year) in compounded_years
        }
    else:
        # Other windows list every calendar year in the manifest window so the
        # annual rows account for all selected trades (including partial edge years).
        compounding["years"] = compounded_years
    compounding["compound_2020_2025"] = compound - 1.0 if compound is not None else None
    compounding["annualized_2020_2025"] = (
        compound ** (1.0 / len(frozen_full_years)) - 1.0 if compound is not None else None
    )
    compounding["profit_300k_2020_2025"] = (compound - 1.0) * weekly.NOTIONAL if compound is not None else None
    compounding["n_selected"] = len(capacity_selected)

    money = summary["money"]
    single_amount = money.get("single_amount_from_median")
    raw_annual_target = money.get("annual_target")
    annual_target = float(raw_annual_target) if raw_annual_target else 360_000.0
    annual_nonoverlap = (
        nonoverlap["full_year_median"] * single_amount
        if nonoverlap["full_year_median"] is not None and single_amount is not None
        else None
    )
    annual_capacity = (
        capacity["full_year_median"] * single_amount
        if capacity["full_year_median"] is not None and single_amount is not None
        else None
    )
    money["annual_amount_nonoverlap"] = annual_nonoverlap
    money["coverage_nonoverlap"] = annual_nonoverlap / annual_target if annual_nonoverlap is not None else None
    money["annual_amount_capacity"] = annual_capacity
    money["coverage_capacity"] = annual_capacity / annual_target if annual_capacity is not None else None


def recompute_phase4(
    handle: FrozenDataset,
    modules: dict[str, Any],
    *,
    validation_c3_report: dict[str, Any],
    validation_phase4_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    require_accepted_report("c3", validation_c3_report)
    qa = modules["quality_analysis"]
    weekly = modules["net_income_compare"]
    script = modules["run_phase4_comparison"]
    _check_protocol(qa)
    weekly_rows = _event_rows(handle, "weekly_macd")
    daily_rows = _event_rows(handle, "daily_macd")
    candidates = script.build_candidates(weekly_rows, daily_rows)
    if set(candidates) != set(script.FAMILY):
        raise RecomputeInputError(f"phase4 candidates differ from family: {sorted(candidates)}")
    window = handle.manifest["parameters"]["research_window"]
    window_start = dt.date.fromisoformat(str(window["start"]))
    window_end = dt.date.fromisoformat(str(window["end"]))
    connection = frozen_sqlite_connection(handle)
    original_bar_end = qa.BAR_END
    try:
        lower = max(window_start, dt.date(2020, 1, 2))
        calendar_rows = connection.execute(
            "select date from calendar where is_open=1 and date between ? and ? order by date",
            (lower.isoformat(), window_end.isoformat()),
        ).fetchall()
        calendar = [dt.date.fromisoformat(str(row[0])[:10]) for row in calendar_rows]
        if window_end.isoformat() > str(qa.BAR_END):
            qa.BAR_END = window_end.isoformat()
        bars = weekly.load_bars(connection)
    finally:
        qa.BAR_END = original_bar_end
        connection.close()
    if not calendar:
        raise RecomputeInputError("frozen calendar has no open days")

    summaries: dict[str, Any] = {}
    details: list[dict[str, Any]] = []
    for name in script.FAMILY:
        events = candidates[name]
        summaries[name] = script.summarize(name, events, calendar, bars)
        _rebase_year_summary(
            summaries[name],
            events=events,
            calendar=calendar,
            bars=bars,
            qa=qa,
            weekly=weekly,
            window_start=window_start,
            window_end=window_end,
        )
        for cost in (qa.PRIMARY_COST, qa.DOUBLE_COST):
            results = weekly.compute_horizon(events, calendar, bars, cost)
            for result in results:
                details.append(
                    _verify_and_describe_result(
                        candidate=name,
                        result=result,
                        cost=cost,
                        qa=qa,
                        weekly=weekly,
                        bars=bars,
                    )
                )
    details.sort(key=lambda row: (row["candidate"], row["cost_model"], row["code"], row["data_date"]))
    pvalues = {name: summaries[name]["primary"]["p_two_sided_mean_net"] for name in script.FAMILY}
    holm = qa.stable_holm(pvalues, family_size=len(script.FAMILY))
    for name in script.FAMILY:
        summaries[name]["holm"] = holm[name]
        summaries[name]["worth_v2_hypothesis"] = bool(
            summaries[name]["positive_ok"]
            and summaries[name]["double_positive_ok"]
            and summaries[name]["sample_ok"]
            and summaries[name]["leave_one_year_out_all_positive"]
            and holm[name]["reject"]
        )
    any_worth = any(summaries[name]["worth_v2_hypothesis"] for name in script.FAMILY)
    conclusion = (
        "至少一个候选达到 v2 假设标准；仍需独立样本确认。"
        if any_worth
        else "4 个候选都不达标；周线 MACD + ETF 这条路本身撑不起覆盖开支的目标。"
    )
    _verify_phase4_c3_against_validation(details, validation_c3_report)
    if validation_phase4_report is not None:
        _verify_phase4_against_validation(details, validation_phase4_report)
    return {
        "protocol": weekly.C3_DEFINITION,
        "meta": {
            "analysis": "phase4_candidates_recomputed",
            "return_convention": RETURN_CONVENTION_VERSION,
            "phase3_protocol_sha256": qa.EXPECTED_PROTOCOL_SHA256,
            "weekly_protocol": weekly.weekly_protocol(weekly_rows),
            "dataset_id": handle.manifest["dataset_id"],
            "horizon": script.HORIZON,
            "bootstrap_n": qa.BOOTSTRAP_N,
            "bootstrap_seed": qa.SEED,
            "execution_notional": qa.NOTIONAL,
            "notional_per_trade": script.NOTIONAL,
            "monthly_target": script.MONTHLY_TARGET,
            "annual_target": script.ANNUAL_TARGET,
            "family": list(script.FAMILY),
            "min_clusters": dict(script.MIN_CLUSTERS),
        },
        "candidates": summaries,
        "holm_family": holm,
        "overlap_week_keys": script.overlap_matrix(candidates),
        "any_worth_v2_hypothesis": any_worth,
        "conclusion": conclusion,
        "events": details,
    }
