"""Phase-3 quality analysis recomputed under the canonical return convention."""

from __future__ import annotations

import dataclasses
import datetime as dt
from collections import Counter
from contextlib import contextmanager
from typing import Any

from qp.research.freeze import FrozenDataset
from qp.research.validation.python_engine import frozen_sqlite_connection
from qp.research.validation.python_phase3 import load_phase3_bars
from qp.signals.return_convention import RETURN_CONVENTION_VERSION, compute_ledger

from .common import partial_year_flags, require_accepted_report
from .errors import RecomputeInputError, RecomputeVerificationError

PHASE3_NOTIONAL = 1_000_000.0
PHASE3_LOT = 100


def _as_date(value: Any) -> dt.date:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value)[:10])


def canonical_phase3_simulate(entry_price: float, exit_price: float, cost: Any) -> dict[str, Any] | None:
    """Drop-in replacement for frozen phase-3 ``simulate`` using the canonical ledger."""

    if entry_price is None or exit_price is None or entry_price <= 0 or exit_price <= 0:
        return None
    ledger = compute_ledger(
        float(entry_price),
        float(exit_price),
        notional=PHASE3_NOTIONAL,
        lot_size=PHASE3_LOT,
        commission_rate=float(cost.commission_rate),
        min_commission=float(cost.min_commission),
        slippage_rate=float(cost.slippage),
        stamp_duty_rate=float(getattr(cost, "stamp_duty", 0.0)),
    )
    if ledger is None:
        return None
    return {
        "shares": ledger.shares,
        "buy_amount": ledger.buy_amount,
        "buy_fee": ledger.buy_fee,
        "sell_amount": ledger.sell_amount,
        "sell_fee": ledger.sell_fee,
        "net": ledger.net_return,
    }


@contextmanager
def canonical_simulate_patch(qa: Any):
    original = qa.simulate
    qa.simulate = canonical_phase3_simulate
    try:
        yield
    finally:
        qa.simulate = original


def build_phase3_events(handle: FrozenDataset, qa: Any) -> list[Any]:
    events = []
    seen: set[tuple[str, dt.date]] = set()
    for row in handle.read_table("events").to_pylist():
        if row.get("event_set") != "weekly_macd":
            continue
        code = str(row["code"]).strip()
        data_date = _as_date(row["data_date"])
        key = (code, data_date)
        if key in seen:
            raise RecomputeInputError(f"duplicate weekly_macd event: {code}@{data_date}")
        seen.add(key)
        if not bool(row.get("allowed_any")):
            continue
        allowed_dates = tuple(sorted({_as_date(day) for day in (row.get("allowed_dates") or [])}))
        if not allowed_dates:
            raise RecomputeInputError(f"allowed_any weekly event lacks allowed_dates: {code}@{data_date}")
        events.append(
            qa.Event(
                code=code,
                name=str(row.get("name") or "").strip(),
                sector=str(row.get("sector") or "").strip(),
                data_date=data_date,
                first_decision_date=_as_date(row["first_decision_date"]),
                allowed_dates=allowed_dates,
                first_level=str(row.get("first_level") or "").strip(),
                allowed_first=bool(row.get("allowed_first")),
            )
        )
    events.sort(key=lambda item: (item.code, item.data_date.isoformat()))
    return events


def recompute_phase3(
    handle: FrozenDataset,
    modules: dict[str, Any],
    *,
    validation_phase3_report: dict[str, Any],
) -> dict[str, Any]:
    require_accepted_report("phase3", validation_phase3_report)
    qa = modules["quality_analysis"]
    if abs(float(qa.NOTIONAL) - PHASE3_NOTIONAL) > 1e-9 or int(qa.LOT) != PHASE3_LOT:
        raise RecomputeInputError("frozen phase-3 notional/lot differ from the recompute protocol")
    events = build_phase3_events(handle, qa)
    expected_keys = {
        (int(horizon), cost_name, str(event.code), event.data_date.isoformat())
        for event in events
        for cost_name in ("primary", "double")
        for horizon in qa.HORIZONS
    }
    actual_keys = set()
    for entry in validation_phase3_report.get("events", []):
        row = entry.get("python") if isinstance(entry, dict) else None
        if not isinstance(row, dict):
            raise RecomputeVerificationError("phase3 validation report lacks python event rows")
        try:
            key = (
                int(row["horizon"]),
                str(row["cost_model"]),
                str(row["code"]),
                str(row["data_date"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise RecomputeVerificationError(f"phase3 validation row is malformed: {exc}") from exc
        actual_keys.add(key)
    if actual_keys != expected_keys:
        missing = sorted(expected_keys - actual_keys)[:5]
        extra = sorted(actual_keys - expected_keys)[:5]
        raise RecomputeVerificationError(
            f"phase3 validation rows do not cover frozen events: missing={missing} extra={extra}"
        )
    window = handle.manifest["parameters"]["research_window"]
    window_start = dt.date.fromisoformat(str(window["start"]))
    window_end = dt.date.fromisoformat(str(window["end"]))
    connection = frozen_sqlite_connection(handle)
    try:
        calendar_rows = connection.execute(
            "select date from calendar where is_open=1 and date between ? and ? order by date",
            (window_start.isoformat(), window_end.isoformat()),
        ).fetchall()
        calendar = [dt.date.fromisoformat(str(row[0])[:10]) for row in calendar_rows]
        bars = load_phase3_bars(connection, qa, window_end)
    finally:
        connection.close()
    if not calendar:
        raise RecomputeInputError("frozen calendar has no open days")
    bar_dates = sorted({day for series in bars.values() for day in series})
    preheat_dates = [day for day in bar_dates if day < window_start]
    decision_bar_dates = [day for day in bar_dates if window_start <= day <= window_end]

    benchmark_bars = bars.get(qa.BENCHMARK_CODE, {})
    with canonical_simulate_patch(qa):
        results = qa.compute_results(events, calendar, bars)
        primary20 = qa.cluster_results(results, 20, "primary")
        full20 = qa.cluster_metrics(primary20)
        double20 = qa.cluster_metrics(qa.cluster_results(results, 20, "double"))
        t5 = qa.cluster_metrics(qa.cluster_results(results, 5, "primary"))
        t10 = qa.cluster_metrics(qa.cluster_results(results, 10, "primary"))
        stability = qa.stability_checks(events, calendar, bars)
        nonoverlap = {
            f"h{horizon}": qa.event_metrics(qa.nonoverlap_results(results, horizon, "primary", calendar))
            for horizon in qa.HORIZONS
        }
        episode = {
            f"h{horizon}": qa.event_metrics(qa.episode_results(results, horizon, "primary", calendar))
            for horizon in qa.HORIZONS
        }
        timing: dict[str, Any] = {}
        for name, predicate in (
            ("full", lambda event: True),
            ("ok", lambda event: event.first_level == "ok"),
            ("growth_blocked", lambda event: event.first_level == "growth_blocked"),
            ("critical", lambda event: event.first_level == "critical"),
        ):
            subset = [event for event in events if predicate(event)]
            horizon_metrics = {}
            for horizon in qa.HORIZONS:
                horizon_results = [
                    qa.horizon_result(event, horizon, calendar, bars, benchmark_bars, qa.PRIMARY_COST)
                    for event in subset
                ]
                horizon_metrics[f"h{horizon}"] = qa.cluster_metrics(
                    qa.cluster_results(horizon_results, horizon, "primary")
                )
            double_results = [
                qa.horizon_result(event, 20, calendar, bars, benchmark_bars, qa.DOUBLE_COST) for event in subset
            ]
            timing[name] = {
                "n_events": len(subset),
                **horizon_metrics,
                "h20_double_cost": qa.cluster_metrics(qa.cluster_results(double_results, 20, "double")),
                "stability": qa.stability_checks(subset, calendar, bars),
            }
        pvalues = {
            name: (
                timing[name]["h20"]["mean_excess_p"]
                if timing[name]["h20"]["n_usable_clusters"] >= 12 and len(timing[name]["h20"]["sample_years"]) >= 3
                else None
            )
            for name in qa.CONFIRMATORY_FAMILY
        }
        holm = qa.stable_holm(pvalues, family_size=len(qa.CONFIRMATORY_FAMILY))
        for name in qa.CONFIRMATORY_FAMILY:
            timing[name]["holm"] = holm.get(name)
            timing[name]["base_classification"] = (
                qa.classify(
                    full=timing[name]["h20"],
                    double=timing[name]["h20_double_cost"],
                    t5=timing[name]["h5"],
                    t10=timing[name]["h10"],
                    holm_reject=bool(holm.get(name, {}).get("reject")),
                    stability=timing[name]["stability"],
                    min_clusters=12,
                )
                if name != "full"
                else None
            )
        sector_rows = {}
        for sector in qa.SECTORS:
            subset = [event for event in events if event.sector == sector]
            sector_rows[sector] = {
                "n_events": len(subset),
                **qa.cluster_metrics(
                    qa.cluster_results(
                        [
                            qa.horizon_result(event, 20, calendar, bars, benchmark_bars, qa.PRIMARY_COST)
                            for event in subset
                        ],
                        20,
                        "primary",
                    )
                ),
                "exploratory": True,
            }
        sector_pvalues = {name: row["mean_excess_p"] for name, row in sector_rows.items()}
        sector_holm = qa.stable_holm(sector_pvalues, family_size=len(qa.SECTORS))
        for name, row in sector_rows.items():
            row["sample_ok"] = row["n_usable_clusters"] >= 12 and len(row["sample_years"]) >= 3
            row["holm"] = sector_holm.get(name)
        annual_medians = qa.annual_median_excess(primary20)
        year_rows = {}
        partial_flags = partial_year_flags(calendar, window_start, window_end)
        cluster_years = {cluster["year"] for cluster in primary20}
        for year in sorted(set(partial_flags) | cluster_years):
            clusters_year = [cluster for cluster in primary20 if cluster["year"] == year]
            partial_year = partial_flags.get(year, False)
            if not clusters_year or annual_medians.get(str(year)) is None:
                year_rows[str(year)] = {"no_sample": True, "partial": partial_year}
            else:
                year_rows[str(year)] = {
                    "median_excess": annual_medians[str(year)],
                    "n_clusters": len(clusters_year),
                    "partial": partial_year,
                }
        classification = qa.classify(
            full=full20,
            double=double20,
            t5=t5,
            t10=t10,
            holm_reject=bool(holm.get("full", {}).get("reject")),
            stability=stability,
        )

    return {
        "protocol": "phase3-quality-20261210",
        "meta": {
            "analysis": "phase3_quality_recomputed",
            "return_convention": RETURN_CONVENTION_VERSION,
            "protocol_sha256": qa.EXPECTED_PROTOCOL_SHA256,
            "dataset_id": handle.manifest["dataset_id"],
            "bootstrap_n": qa.BOOTSTRAP_N,
            "seed": qa.SEED,
            "horizons": list(qa.HORIZONS),
            "benchmark": qa.BENCHMARK_CODE,
            "costs": [dataclasses.asdict(qa.PRIMARY_COST), dataclasses.asdict(qa.DOUBLE_COST)],
        },
        "inputs": {
            "events_rows": len(events),
            "research_window_start": window_start.isoformat(),
            "research_window_end": window_end.isoformat(),
            "calendar_open_days": len(calendar),
            "calendar_first_open": calendar[0].isoformat(),
            "calendar_last_open": calendar[-1].isoformat(),
            "bar_first_date": bar_dates[0].isoformat() if bar_dates else None,
            "bar_last_date": bar_dates[-1].isoformat() if bar_dates else None,
            "preheat_bar_days": len(preheat_dates),
            "preheat_bar_first_date": preheat_dates[0].isoformat() if preheat_dates else None,
            "preheat_bar_last_date": preheat_dates[-1].isoformat() if preheat_dates else None,
            "decision_window_bar_days": len(decision_bar_dates),
            "first_level_counts": dict(sorted(Counter(e.first_level for e in events).items())),
        },
        "full_sample": {
            "h5": t5,
            "h10": t10,
            "h20": full20,
            "h20_double_cost": double20,
            "nonoverlap": nonoverlap,
            "episode": episode,
        },
        "timing_slices": timing,
        "sectors": sector_rows,
        "sector_holm": sector_holm,
        "years": year_rows,
        "stability": stability,
        "classification": classification,
    }
