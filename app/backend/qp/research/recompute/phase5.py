"""Phase-5 C13 rotation recomputed from independent validated portfolio rows."""

from __future__ import annotations

from typing import Any

from qp.research.freeze import FrozenDataset
from qp.research.validation.parameters import C13_PARAMETERS
from qp.signals.return_convention import RETURN_CONVENTION_VERSION

from .common import require_accepted_report
from .errors import RecomputeVerificationError

_REBALANCE_FIELDS = (
    "signal_date",
    "execute_date",
    "target",
    "eligible",
    "missing",
    "fills",
    "traded",
    "value_open",
    "turnover",
    "n_target",
    "n_eligible",
    "cash_after",
    "shares_after",
    "nav_close",
)


def _spread_differences(a: float | None, b: float | None, c: float | None) -> dict[str, float] | None:
    if a is None or b is None or c is None:
        return None
    return {
        "top_minus_same_pool": a - b,
        "same_pool_minus_broad": b - c,
        "top_minus_broad": a - c,
    }


def _return_spreads(top: dict[str, Any], same: dict[str, Any], broad: dict[str, Any]) -> dict[str, Any]:
    top_yearly = top.get("yearly") or {}
    same_yearly = same.get("yearly") or {}
    broad_yearly = broad.get("yearly") or {}
    years = sorted(set(top_yearly) & set(same_yearly) & set(broad_yearly))
    return {
        "total_return": _spread_differences(
            top["metrics"].get("total_return"),
            same["metrics"].get("total_return"),
            broad["metrics"].get("total_return"),
        ),
        "cagr": _spread_differences(
            top["metrics"].get("cagr"),
            same["metrics"].get("cagr"),
            broad["metrics"].get("cagr"),
        ),
        "yearly": {
            year: _spread_differences(top_yearly[year], same_yearly[year], broad_yearly[year]) for year in years
        },
    }


def recompute_phase5(
    handle: FrozenDataset,
    modules: dict[str, Any],
    *,
    validation_c13_report: dict[str, Any],
) -> dict[str, Any]:
    require_accepted_report("c13", validation_c13_report)
    rotation = modules["c13_evaluation"]
    python_rows = [
        entry["python"] for entry in validation_c13_report.get("events", []) if isinstance(entry.get("python"), dict)
    ]
    if not python_rows:
        raise RecomputeVerificationError("C13 validation report contains no Python result rows")
    portfolios: dict[str, Any] = {}
    for portfolio in C13_PARAMETERS["portfolio_modes"]:
        summaries = [
            row for row in python_rows if row.get("record_type") == "summary" and row.get("portfolio") == portfolio
        ]
        if len(summaries) != 1:
            raise RecomputeVerificationError(f"C13 validation report has {len(summaries)} summary rows for {portfolio}")
        summary = summaries[0]
        rebalances = [
            {field: row.get(field) for field in _REBALANCE_FIELDS}
            for row in python_rows
            if row.get("record_type") == "rebalance" and row.get("portfolio") == portfolio
        ]
        rebalances.sort(key=lambda row: str(row.get("execute_date") or ""))
        if len(rebalances) != int(summary.get("rebalances_count") or 0):
            raise RecomputeVerificationError(
                f"C13 rebalance rows disagree with summary count for {portfolio}: "
                f"{len(rebalances)} != {summary.get('rebalances_count')}"
            )
        portfolios[portfolio] = {
            "return_status": summary.get("return_status"),
            "metrics": {key: summary.get(key) for key in ("total_return", "cagr", "vol", "sharpe", "max_drawdown")},
            "yearly": summary.get("yearly"),
            "rolling_3y": summary.get("rolling_3y"),
            "avg_exposure": summary.get("avg_exposure"),
            "avg_positions": summary.get("avg_positions"),
            "min_positions": summary.get("min_positions"),
            "max_positions": summary.get("max_positions"),
            "avg_turnover": summary.get("avg_turnover"),
            "initial_nav": summary.get("initial_nav"),
            "final_nav": summary.get("final_nav"),
            "nav_count": summary.get("nav_count"),
            "nav_min": summary.get("nav_min"),
            "nav_max": summary.get("nav_max"),
            "rebalances_count": summary.get("rebalances_count"),
            "missing_events": summary.get("missing_events"),
            "rebalances": rebalances,
        }
    top = portfolios["c13"]
    same = portfolios["ew_same_pool_20d"]
    broad = portfolios["ew_broad_20d"]
    notional = float(getattr(rotation, "NOTIONAL", 300_000.0))
    annual_target = float(getattr(rotation, "ANNUAL_TARGET", 360_000.0))
    top_cagr = top["metrics"].get("cagr")
    cagr_amount = None if top_cagr is None else float(top_cagr) * notional
    engines = validation_c13_report.get("engines", {})
    python_meta = engines.get("python", {}) if isinstance(engines, dict) else {}
    counts = python_meta.get("counts", {}) if isinstance(python_meta, dict) else {}
    window = handle.manifest["parameters"]["research_window"]
    return {
        "protocol": "phase5.same-pool.v2",
        "meta": {
            "analysis": "phase5_c13_recomputed",
            "return_convention": RETURN_CONVENTION_VERSION,
            "dataset_id": handle.manifest["dataset_id"],
            "rule": "qp-rotation.v1",
            "comparison_version": "phase5.same-pool.v2",
            "lookback": C13_PARAMETERS["lookback"],
            "top_k": C13_PARAMETERS["top_k"],
            "rebalance_sessions": C13_PARAMETERS["rebalance_sessions"],
            "min_amount": C13_PARAMETERS["min_amount"],
            "costs": {
                "commission": C13_PARAMETERS["commission"],
                "min_commission": C13_PARAMETERS["min_commission"],
                "slippage": C13_PARAMETERS["slippage"],
                "stamp_duty": C13_PARAMETERS["stamp_duty"],
                "lot": C13_PARAMETERS["lot"],
            },
            "initial": C13_PARAMETERS["initial"],
            "notional": notional,
            "price_basis": C13_PARAMETERS["price_basis"],
            "known_limitations": [
                "current 40-ETF pool, survivorship bias",
                "adjusted prices differ from the live shadow's raw-price ledger",
                "no parameter search; 250/8/20 frozen",
            ],
        },
        "period": {
            "start": str(window["start"]),
            "end": str(window["end"]),
            "calendar_open_days": counts.get("calendar_days") if isinstance(counts, dict) else None,
            "calendar_source": counts.get("calendar_source") if isinstance(counts, dict) else None,
        },
        "portfolios": portfolios,
        "return_spreads": _return_spreads(top, same, broad),
        "money_300k": {
            "single_year_cagr_amount": cagr_amount,
            "annual_target": annual_target,
            "coverage_cagr": (cagr_amount / annual_target) if cagr_amount is not None else None,
        },
    }
