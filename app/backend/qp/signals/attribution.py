"""Read-only performance attribution for the ETF record chain.

The report joins the latest chain outcome revision to the current eligibility
and state, then groups matured filled outcomes by eligibility, sector, signal
type, origin, signal state or risk state.  It never writes, never sends
notifications and does not change the chain.

Historical ``migrated_v1`` decisions usually have no ``raw_signals`` detail.
Their signal type is reported as ``unknown`` instead of being inferred; the
coverage block and warnings make that limitation explicit.
"""

from __future__ import annotations

import datetime as dt
import math
import statistics
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from qp.signals.chain import ELIGIBILITY_POLICY, HORIZONS, SAMPLE_THRESHOLD
from qp.signals.return_roles import (
    COUNTERFACTUAL_UNGATED,
    EXECUTABLE,
    RESEARCH_COUNTERFACTUAL,
    UNKNOWN,
    role_for_chain_row,
)

CST = dt.timezone(dt.timedelta(hours=8))
DIMENSIONS = ("eligibility", "sector", "signal_type", "origin", "signal_state", "risk_state")
DEFAULT_GROUP_BY = ("eligibility", "sector", "signal_type")
DIMENSION_LABELS = {
    "eligibility": "资格",
    "sector": "板块",
    "signal_type": "信号类型",
    "origin": "数据来源",
    "signal_state": "信号状态",
    "risk_state": "风控状态",
}
STATUS_LABELS = {
    "sufficient": "样本达标",
    "insufficient": "样本不足",
    "baseline_only": "仅基线",
    "empty": "无样本",
}
# Calendar days after which the newest recorded outcome is considered stale.
# The weekly report is read on Mondays; 14 days means two full weeks without a
# new result, long enough that a healthy collector with sparse signals should
# still have produced one for at least one horizon.
OUTCOME_STALE_DAYS = 14
SIGNIFICANCE_MIN_CLUSTERS = 5
# Two-sided 97.5% Student-t quantiles. Values for df between table rows use the
# next lower (more conservative) row; df > 120 uses the normal 1.96.
_T975 = {
    1: 12.706,
    2: 4.303,
    3: 3.182,
    4: 2.776,
    5: 2.571,
    6: 2.447,
    7: 2.365,
    8: 2.306,
    9: 2.262,
    10: 2.228,
    11: 2.201,
    12: 2.179,
    13: 2.160,
    14: 2.145,
    15: 2.131,
    16: 2.120,
    17: 2.110,
    18: 2.101,
    19: 2.093,
    20: 2.086,
    21: 2.080,
    22: 2.074,
    23: 2.069,
    24: 2.064,
    25: 2.060,
    26: 2.056,
    27: 2.052,
    28: 2.048,
    29: 2.045,
    30: 2.042,
    40: 2.021,
    60: 2.000,
    120: 1.980,
}


def _now() -> dt.datetime:
    return dt.datetime.now(CST)


def _normalise_group_by(group_by: str | Iterable[str] | None) -> tuple[str, ...]:
    if group_by is None:
        return DEFAULT_GROUP_BY
    if isinstance(group_by, str):
        values = [item.strip() for item in group_by.split(",")]
    else:
        values = [str(item).strip() for item in group_by]
    values = [item for item in values if item]
    if not values:
        return DEFAULT_GROUP_BY
    unknown = sorted(set(values) - set(DIMENSIONS))
    if unknown:
        raise ValueError(f"unknown group_by: {', '.join(unknown)}; allowed: {', '.join(DIMENSIONS)}")
    return tuple(dict.fromkeys(values))


def _is_matured(row: dict[str, Any]) -> bool:
    return (
        row.get("result_state") == "matured"
        and row.get("execution_state") == "filled"
        and row.get("net_return") is not None
    )


def _stats(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    returns = [float(row["net_return"]) for row in rows if row.get("net_return") is not None]
    excess = [float(row["excess_return"]) for row in rows if row.get("excess_return") is not None]
    benchmark = [float(row["benchmark_return"]) for row in rows if row.get("benchmark_return") is not None]
    wins = [value for value in returns if value > 0]
    losses = [value for value in returns if value < 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    eligible_n = sum(1 for row in rows if row.get("verdict") == "eligible")
    if not returns:
        status = "empty"
    elif eligible_n == 0:
        status = "baseline_only"
    elif eligible_n < SAMPLE_THRESHOLD:
        status = "insufficient"
    else:
        status = "sufficient"
    return {
        "n": len(returns),
        "eligible_n": eligible_n,
        "win_rate": (len(wins) / len(returns)) if returns else None,
        "avg_net_return": statistics.mean(returns) if returns else None,
        "median_net_return": statistics.median(returns) if returns else None,
        "avg_excess_return": statistics.mean(excess) if excess else None,
        "median_excess_return": statistics.median(excess) if excess else None,
        "avg_benchmark_return": statistics.mean(benchmark) if benchmark else None,
        "avg_win_return": statistics.mean(wins) if wins else None,
        "avg_loss_return": statistics.mean(losses) if losses else None,
        "best_net_return": max(returns) if returns else None,
        "worst_net_return": min(returns) if returns else None,
        "profit_factor": (gross_win / gross_loss) if gross_loss else None,
        "sample_status": status,
        "sample_status_label": STATUS_LABELS[status],
    }


def _t_critical(df: int) -> float | None:
    if df <= 0:
        return None
    if df > max(_T975):
        return 1.960
    return _T975[max(row_df for row_df in _T975 if row_df <= df)]


def _metric_significance(values: Sequence[tuple[float, str]]) -> dict[str, Any]:
    if not values:
        return {
            "n": 0,
            "clusters": 0,
            "avg": None,
            "standard_error": None,
            "ci_low": None,
            "ci_high": None,
            "crosses_zero": False,
            "insufficient": True,
        }
    numbers = [value for value, _ in values]
    n = len(numbers)
    mean = statistics.mean(numbers)
    clusters: dict[str, list[float]] = defaultdict(list)
    for value, key in values:
        clusters[key].append(value)
    groups = len(clusters)
    if groups <= 1:
        standard_error = None
        ci_low = ci_high = None
    else:
        # Cluster-robust variance of the mean: sum_g (sum_i (x_i - mean))^2,
        # scaled by G/(G-1) to correct the finite number of clusters.
        residual_sums = [sum(value - mean for value in group) for group in clusters.values()]
        variance = (groups / (groups - 1)) * sum(residual**2 for residual in residual_sums) / (n * n)
        standard_error = math.sqrt(variance)
        critical = _t_critical(groups - 1)
        if critical is None:
            ci_low = ci_high = None
        else:
            ci_low = mean - critical * standard_error
            ci_high = mean + critical * standard_error
    return {
        "n": n,
        "clusters": groups,
        "avg": mean,
        "standard_error": standard_error,
        "ci_low": ci_low,
        "ci_high": ci_high,
        "crosses_zero": ci_low is not None and ci_high is not None and ci_low <= 0 <= ci_high,
        "insufficient": n < SAMPLE_THRESHOLD or groups < SIGNIFICANCE_MIN_CLUSTERS,
    }


def _significance(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Cluster-robust 95% CI by entry date (fallback decision date)."""
    net: list[tuple[float, str]] = []
    excess: list[tuple[float, str]] = []
    for index, row in enumerate(rows):
        day = _as_date(row.get("entry_date")) or _as_date(row.get("trade_date"))
        key = day.isoformat() if day is not None else f"row:{index}"
        if row.get("net_return") is not None:
            net.append((float(row["net_return"]), key))
        if row.get("excess_return") is not None:
            excess.append((float(row["excess_return"]), key))
    net_result = _metric_significance(net)
    excess_result = _metric_significance(excess)
    return {
        "cluster": "entry_date",
        "method": "cluster-robust 95% t",
        "min_clusters": SIGNIFICANCE_MIN_CLUSTERS,
        "n": net_result["n"],
        "clusters": net_result["clusters"],
        "insufficient": net_result["insufficient"] or excess_result["insufficient"],
        "crosses_zero": net_result["crosses_zero"] or excess_result["crosses_zero"],
        "net": net_result,
        "excess": excess_result,
    }


def _bucket(row: dict[str, Any], dimension: str) -> str:
    if dimension == "eligibility":
        return str(row.get("reason_code") or row.get("verdict") or "unknown")
    if dimension == "signal_type":
        # signal types are exploded by _group_rows; this is only a fallback.
        return "unknown"
    return str(row.get(dimension) or "unknown")


def _group_rows(rows: Sequence[dict[str, Any]], dimension: str) -> tuple[list[dict[str, Any]], bool]:
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    overlap = False
    for row in rows:
        if dimension == "signal_type":
            types = row.get("signal_types") or ["unknown"]
            if len(types) > 1:
                overlap = True
            for signal_type in types:
                buckets[str(signal_type)].append(row)
        else:
            buckets[_bucket(row, dimension)].append(row)
    groups = []
    for bucket, bucket_rows in buckets.items():
        stat = _stats(bucket_rows)
        groups.append({"bucket": bucket, **stat})
    groups.sort(key=lambda item: (-int(item["n"]), str(item["bucket"])))
    return groups, overlap


def _signal_types(row: dict[str, Any], trend_types: dict[tuple[dt.date, str], set[str]]) -> list[str]:
    types: set[str] = set()
    raw = row.get("raw_signals") or []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                value = item.get("signal_type")
                if value:
                    types.add(str(value))
    types.update(trend_types.get((row["trade_date"], str(row["code"])), set()))
    return sorted(types) or ["unknown"]


def _fetch_rows(session: Session, *, horizon: int, start: dt.date | None, end: dt.date | None) -> list[dict[str, Any]]:
    where = []
    params: dict[str, Any] = {"policy": ELIGIBILITY_POLICY, "horizon": horizon}
    if start is not None:
        where.append("d.trade_date >= :start")
        params["start"] = start
    if end is not None:
        where.append("d.trade_date <= :end")
        params["end"] = end
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    sql = text(
        f"""
        SELECT d.decision_uid, d.trade_date, d.code, d.name, d.origin,
               d.universe_version, d.batch_key,
               e.verdict, e.reason_code,
               COALESCE(ss.state, CASE WHEN td.raw_trigger_count > 0 THEN 'triggered'
                                       WHEN td.raw_trigger_count = 0 THEN 'not_triggered' END) AS signal_state,
               COALESCE(sr.state, CASE WHEN td.decision_state = 'blocked' OR td.risk_action = 'blocked' THEN 'blocked'
                                       WHEN td.risk_action = 'not_applicable' THEN 'not_applicable'
                                       WHEN td.decision_state IS NOT NULL THEN 'allowed' END) AS risk_state,
               CASE WHEN ss.state IS NOT NULL THEN 'chain'
                    WHEN td.raw_trigger_count IS NOT NULL THEN 'legacy_target_decision'
                    ELSE 'unknown' END AS signal_state_source,
               CASE WHEN sr.state IS NOT NULL THEN 'chain'
                    WHEN td.decision_state IS NOT NULL THEN 'legacy_target_decision'
                    ELSE 'unknown' END AS risk_state_source,
               o.horizon_sessions, o.result_state, o.execution_state,
               o.entry_date, o.exit_date,
               o.net_return, o.excess_return, o.benchmark_return,
               o.expected_maturity_date, o.evaluation_as_of,
               COALESCE(um.sector, td.sector, 'unknown') AS sector,
               td.raw_signals,
               c.run_id
        FROM signals.chain_decision d
        LEFT JOIN signals.chain_decision_current_eligibility e
          ON e.decision_uid = d.decision_uid AND e.policy_version = :policy
        LEFT JOIN signals.chain_decision_current_state ss
          ON ss.decision_uid = d.decision_uid AND ss.aspect = 'signal'
        LEFT JOIN signals.chain_decision_current_state sr
          ON sr.decision_uid = d.decision_uid AND sr.aspect = 'risk'
        LEFT JOIN signals.chain_decision_current_outcome o
          ON o.decision_uid = d.decision_uid AND o.horizon_sessions = :horizon
        LEFT JOIN signals.chain_decision_canonical_attempt c
          ON c.decision_uid = d.decision_uid
        LEFT JOIN LATERAL (
            SELECT td.sector, td.raw_signals, td.raw_trigger_count, td.decision_state, td.risk_action
            FROM signals.target_decision td
            WHERE td.run_id = c.run_id AND td.code = d.code
            ORDER BY td.id DESC
            LIMIT 1
        ) td ON TRUE
        LEFT JOIN signals.chain_universe_member um
          ON um.universe_version = d.universe_version AND um.code = d.code
        {clause}
        """
    )
    return [dict(row) for row in session.execute(sql, params).mappings().all()]


def _trend_types(
    session: Session, *, start: dt.date | None, end: dt.date | None
) -> dict[tuple[dt.date, str], set[str]]:
    where = []
    params: dict[str, Any] = {}
    if start is not None:
        where.append("decision_date >= :start")
        params["start"] = start
    if end is not None:
        where.append("decision_date <= :end")
        params["end"] = end
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    result: dict[tuple[dt.date, str], set[str]] = defaultdict(set)
    for row in session.execute(
        text(f"SELECT decision_date, code, signal_type FROM signals.trend_signal {clause}"), params
    ).mappings():
        if row["signal_type"]:
            result[(row["decision_date"], str(row["code"]))].add(str(row["signal_type"]))
    return result


def _as_date(value: Any) -> dt.date | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _freshness(rows: Sequence[dict[str, Any]], matured: Sequence[dict[str, Any]], *, as_of: dt.date) -> dict[str, Any]:
    """Describe how old the newest recorded outcome is.

    ``rows`` includes decisions without an outcome (left join), so the gap
    between the newest decision and the newest result stays visible. A result
    is any row carrying an outcome field, matured or not: a stalled collector
    must be reported even before the next horizon matures.
    """
    decisions = [day for row in rows if (day := _as_date(row.get("trade_date"))) is not None]
    with_outcome = [row for row in rows if row.get("result_state") is not None or row.get("entry_date") is not None]
    outcome_decisions = [day for row in with_outcome if (day := _as_date(row.get("trade_date"))) is not None]
    entries = [day for row in with_outcome if (day := _as_date(row.get("entry_date"))) is not None]
    exits = [day for row in with_outcome if (day := _as_date(row.get("exit_date"))) is not None]
    evaluations = [day for row in with_outcome if (day := _as_date(row.get("evaluation_as_of"))) is not None]
    matured_exits = [day for row in matured if (day := _as_date(row.get("exit_date"))) is not None]
    latest_decision = max(decisions) if decisions else None
    latest_outcome_decision = max(outcome_decisions) if outcome_decisions else None
    latest_entry = max(entries) if entries else None
    latest_exit = max(exits) if exits else None
    latest_evaluation = max(evaluations) if evaluations else None
    latest_matured_exit = max(matured_exits) if matured_exits else None
    # entry_date is tied to the decision date (about horizon sessions before the
    # result exists), so it is not a cutoff. Use the latest matured exit, or the
    # latest exit/evaluation date when nothing has matured, to describe how
    # current the data is.
    data_through = latest_matured_exit or latest_exit or latest_evaluation
    stale_days = (as_of - data_through).days if data_through is not None else None
    if not with_outcome:
        status = "empty"
    elif data_through is None:
        status = "unknown"
    elif stale_days is not None and stale_days > OUTCOME_STALE_DAYS:
        status = "stale"
    else:
        status = "fresh"
    return {
        "status": status,
        "stale_days": stale_days,
        "stale_after_days": OUTCOME_STALE_DAYS,
        "data_through": data_through.isoformat() if data_through else None,
        "latest_decision_date": latest_decision.isoformat() if latest_decision else None,
        "latest_outcome_decision_date": (latest_outcome_decision.isoformat() if latest_outcome_decision else None),
        "latest_entry_date": latest_entry.isoformat() if latest_entry else None,
        "latest_exit_date": latest_exit.isoformat() if latest_exit else None,
        "latest_evaluation_date": latest_evaluation.isoformat() if latest_evaluation else None,
        "latest_matured_exit_date": latest_matured_exit.isoformat() if latest_matured_exit else None,
        "decisions_after_last_outcome": (
            sum(1 for day in decisions if latest_outcome_decision is not None and day > latest_outcome_decision)
            if latest_outcome_decision is not None
            else 0
        ),
    }


def _warnings(report: dict[str, Any]) -> list[dict[str, str]]:
    sample = report["sample"]
    warnings: list[dict[str, str]] = []
    freshness = report.get("freshness") or {}
    if freshness.get("status") == "stale":
        anchor = freshness.get("data_through") or "未知日期"
        warnings.append(
            {
                "code": "outcome_stale",
                "message": (
                    f"数据截至 {anchor}，距报告日 {freshness.get('stale_days')} 天"
                    f"（阈值 {freshness.get('stale_after_days')} 天）；其后新增决策 "
                    f"{freshness.get('decisions_after_last_outcome', 0)} 条。"
                    "请先确认结果采集是否仍在运行（记录链模式下只采集 allowed 决策），"
                    "不要把旧样本当成最新结论。"
                ),
            }
        )
    if sample["matured_filled"] == 0:
        warnings.append({"code": "no_matured_outcomes", "message": "没有成熟且成交的结果，暂不能做绩效归因。"})
    if sample["eligible_matured"] < SAMPLE_THRESHOLD:
        warnings.append(
            {
                "code": "eligible_sample_below_threshold",
                "message": f"合格样本 {sample['eligible_matured']} < {SAMPLE_THRESHOLD}，只能作描述性参考。",
            }
        )
    if sample["matured_filled"] and sample["signal_type_known"] == 0:
        warnings.append(
            {
                "code": "signal_type_detail_missing",
                "message": "历史决策缺少 raw_signals 明细，signal_type 全部归为 unknown。",
            }
        )
    elif sample["matured_filled"] and sample["signal_type_known"] < sample["matured_filled"]:
        warnings.append(
            {
                "code": "signal_type_partial",
                "message": (
                    f"仅 {sample['signal_type_known']}/{sample['matured_filled']} 条成熟结果有信号类型明细，"
                    "signal_type 分组不完整。"
                ),
            }
        )
    if sample["native_matured"] == 0:
        warnings.append(
            {
                "code": "no_native_matured_outcomes",
                "message": "native 记录链尚无成熟结果；当前成熟样本全部来自 migrated_v1。",
            }
        )
    if sample.get("state_fallback_legacy"):
        warnings.append(
            {
                "code": "state_fallback_legacy",
                "message": (
                    f"{sample['state_fallback_legacy']} 条 migrated_v1 结果没有链内 state，"
                    "signal_state/risk_state 回退 target_decision（来源字段已标记）。"
                ),
            }
        )
    significance = report.get("significance") or {}
    executable_sig = significance.get("executable") or {}
    eligible_sig = significance.get("eligible") or {}
    if executable_sig.get("n"):
        if executable_sig.get("insufficient"):
            warnings.append(
                {
                    "code": "executable_significance_insufficient",
                    "message": (
                        f"可执行样本 {executable_sig.get('n')} 条、"
                        f"{executable_sig.get('clusters')} 个入场日，显著性不足"
                        f"（阈值 {SAMPLE_THRESHOLD} 条 / {SIGNIFICANCE_MIN_CLUSTERS} 个入场日）。"
                    ),
                }
            )
        elif executable_sig.get("crosses_zero"):
            excess = executable_sig.get("excess") or {}
            warnings.append(
                {
                    "code": "executable_ci_crosses_zero",
                    "message": (
                        f"可执行超额 95% CI [{_pct(excess.get('ci_low'))}, {_pct(excess.get('ci_high'))}] "
                        "跨 0，不能判定为正。"
                    ),
                }
            )
    if eligible_sig.get("n") and not eligible_sig.get("insufficient") and eligible_sig.get("crosses_zero"):
        excess = eligible_sig.get("excess") or {}
        warnings.append(
            {
                "code": "eligible_ci_crosses_zero",
                "message": (
                    f"合格样本超额 95% CI [{_pct(excess.get('ci_low'))}, {_pct(excess.get('ci_high'))}] "
                    "跨 0，不能判定为正。"
                ),
            }
        )
    return warnings


def build_report(
    rows: Sequence[dict[str, Any]],
    *,
    horizon: int = 20,
    group_by: str | Iterable[str] | None = None,
    as_of: dt.date | None = None,
) -> dict[str, Any]:
    """Aggregate already-fetched rows; kept separate for deterministic tests."""
    if horizon not in HORIZONS:
        raise ValueError(f"horizon must be one of {', '.join(map(str, HORIZONS))}")
    dimensions = _normalise_group_by(group_by)
    enriched = []
    for row in rows:
        item = dict(row)
        if "signal_types" not in item:
            item["signal_types"] = ["unknown"]
        enriched.append(item)
    matured = [row for row in enriched if _is_matured(row)]
    for row in matured:
        row["return_role"] = role_for_chain_row(row)
    eligible = [row for row in matured if row.get("verdict") == "eligible"]
    baseline_rows = [row for row in matured if row.get("return_role") == RESEARCH_COUNTERFACTUAL]
    counterfactual_rows = [row for row in matured if row.get("return_role") == COUNTERFACTUAL_UNGATED]
    executable_rows = [row for row in matured if row.get("return_role") == EXECUTABLE]
    unclassified_rows = [row for row in matured if row.get("return_role") == UNKNOWN]
    triggered = [row for row in matured if row.get("signal_state") == "triggered"]
    signal_type_known = sum(1 for row in matured if row.get("signal_types") != ["unknown"])
    native_matured = sum(1 for row in matured if row.get("origin") == "native")
    state_fallback_legacy = sum(
        1
        for row in matured
        if row.get("signal_state_source") == "legacy_target_decision"
        or row.get("risk_state_source") == "legacy_target_decision"
    )
    groups: dict[str, Any] = {}
    overlap_flags: dict[str, bool] = {}
    for dimension in dimensions:
        group_rows, overlap = _group_rows(matured, dimension)
        groups[dimension] = group_rows
        overlap_flags[dimension] = overlap
    report_as_of = as_of or _now().date()
    report: dict[str, Any] = {
        "as_of": report_as_of.isoformat(),
        "horizon": horizon,
        "threshold": SAMPLE_THRESHOLD,
        "freshness": _freshness(enriched, matured, as_of=report_as_of),
        "group_by": list(dimensions),
        "dimension_labels": {dimension: DIMENSION_LABELS[dimension] for dimension in dimensions},
        "definitions": {
            "overall": "所有成熟且成交的结果，含未触发基线和未过闸样本，不是可执行收益",
            "baseline": "未触发或数据失败的成熟结果，仅作研究基线，不是策略收益",
            "counterfactual": "被风控拦截的成熟结果，仅作反事实参考，不是可执行收益",
            "executable": "获准交易的记录收益；撮合校验未完成，不是确认成交",
            "confirmed": "确认成交收益。本批不产出该数字，不能用获准记录代替",
            "unclassified": "角色无法判定的成熟结果，不计入基线/反事实/可执行",
            "eligible": "当前资格判定为 eligible 的成熟结果",
            "triggered": "当前信号状态为 triggered 的成熟结果",
            "significance": "按 entry_date 聚类的稳健 95% 置信区间；clusters 是入场日数，不是行数",
            "sample_status": "eligible_n 达到阈值才为 sufficient",
        },
        "fill_validation": "incomplete",
        "overall": _stats(matured),
        "baseline": _stats(baseline_rows),
        "counterfactual": _stats(counterfactual_rows),
        "executable": {**_stats(executable_rows), "fill_validation": "incomplete", "confirmed_fill": False},
        "unclassified": _stats(unclassified_rows),
        "confirmed": {
            "n": 0,
            "avg_net_return": None,
            "avg_excess_return": None,
            "fill_validation": "incomplete",
            "confirmed_fill": False,
            "status": "unvalidated",
        },
        "eligible": _stats(eligible),
        "triggered": _stats(triggered),
        "significance": {
            "overall": _significance(matured),
            "baseline": _significance(baseline_rows),
            "counterfactual": _significance(counterfactual_rows),
            "executable": _significance(executable_rows),
            "eligible": _significance(eligible),
            "unclassified": _significance(unclassified_rows),
        },
        "sample": {
            "decisions": len(enriched),
            "triggered": sum(1 for row in enriched if row.get("signal_state") == "triggered"),
            "matured_filled": len(matured),
            "eligible_matured": len(eligible),
            "baseline_matured": len(baseline_rows),
            "counterfactual_matured": len(counterfactual_rows),
            "executable_matured": len(executable_rows),
            "unclassified_matured": len(unclassified_rows),
            "native_matured": native_matured,
            "legacy_matured": len(matured) - native_matured,
            "signal_type_known": signal_type_known,
            "signal_type_unknown": len(matured) - signal_type_known,
            "signal_state_chain": sum(1 for row in matured if row.get("signal_state_source") == "chain"),
            "signal_state_legacy": sum(
                1 for row in matured if row.get("signal_state_source") == "legacy_target_decision"
            ),
            "risk_state_chain": sum(1 for row in matured if row.get("risk_state_source") == "chain"),
            "risk_state_legacy": sum(1 for row in matured if row.get("risk_state_source") == "legacy_target_decision"),
            "state_fallback_legacy": state_fallback_legacy,
        },
        "groups": groups,
        "overlap": overlap_flags,
        "warnings": [],
    }
    report["warnings"] = _warnings(report)
    return report


def report(
    session: Session,
    *,
    horizon: int = 20,
    start: dt.date | None = None,
    end: dt.date | None = None,
    group_by: str | Iterable[str] | None = None,
    as_of: dt.date | None = None,
) -> dict[str, Any]:
    """Compute the read-only attribution report for one horizon."""
    if horizon not in HORIZONS:
        raise ValueError(f"horizon must be one of {', '.join(map(str, HORIZONS))}")
    dimensions = _normalise_group_by(group_by)
    rows = _fetch_rows(session, horizon=horizon, start=start, end=end)
    trend_types = _trend_types(session, start=start, end=end)
    for row in rows:
        row["signal_types"] = _signal_types(row, trend_types)
    result = build_report(rows, horizon=horizon, group_by=dimensions, as_of=as_of)
    result["start"] = start.isoformat() if start else None
    result["end"] = end.isoformat() if end else None
    return result


FRESHNESS_LABELS = {
    "empty": "无结果",
    "stale": "滞后",
    "fresh": "新鲜",
    "unknown": "未知",
}


def freshness_text(freshness: Mapping[str, Any]) -> str:
    """One-line operator summary of the outcome data cutoff."""
    status = str(freshness.get("status") or "unknown")
    label = FRESHNESS_LABELS.get(status, status)
    if status == "empty":
        return "尚无可用的结果记录"
    anchor = freshness.get("data_through") or "未知日期"
    stale = freshness.get("stale_days")
    age = f"{stale} 天前" if stale is not None else "年龄未知"
    after = freshness.get("decisions_after_last_outcome")
    tail = f"；其后新增决策 {after} 条" if after else ""
    threshold = freshness.get("stale_after_days")
    limit = f"，阈值 {threshold} 天" if status == "stale" and threshold is not None else ""
    return f"截至 {anchor}（{age}，{label}{limit}）{tail}"


def _pct(value: Any) -> str:
    return "—" if value is None else f"{float(value) * 100:.2f}%"


def markdown(data: dict[str, Any]) -> str:
    """Compact operator-facing rendering of an attribution report."""
    lines = [
        f"# 信号链绩效归因（{data['horizon']} 日）",
        "",
        f"- 截至：{data['as_of']}；范围：{data.get('start') or '全部'} → {data.get('end') or '全部'}",
        f"- 数据新鲜度：{freshness_text(data.get('freshness') or {})}",
        f"- 成熟且成交：{data['sample']['matured_filled']}；合格：{data['sample']['eligible_matured']}"
        f"；阈值：{data['threshold']}",
        f"- 总体（含研究/未过闸，不是可执行收益）：胜率 {_pct(data['overall']['win_rate'])}，"
        f"平均净收益 {_pct(data['overall']['avg_net_return'])}，"
        f"平均超额 {_pct(data['overall']['avg_excess_return'])}",
        "- 确认成交：撮合校验未完成，无确认成交收益，不能用获准记录代替",
        f"- 获准记录（非确认成交）：胜率 {_pct(data['executable']['win_rate'])}，"
        f"平均记录收益 {_pct(data['executable']['avg_net_return'])}，"
        f"平均超额 {_pct(data['executable']['avg_excess_return'])}",
        f"- 合格样本：胜率 {_pct(data['eligible']['win_rate'])}，平均净收益 {_pct(data['eligible']['avg_net_return'])}，"
        f"平均超额 {_pct(data['eligible']['avg_excess_return'])}",
    ]
    for label, key in (("获准记录", "executable"), ("合格样本", "eligible")):
        block = (data.get("significance") or {}).get(key) or {}
        if not block.get("n"):
            continue
        excess = block.get("excess") or {}
        if excess.get("ci_low") is None:
            lines.append(f"- {label}显著性：置信区间不可计算（n={block.get('n')}，G={block.get('clusters')}）")
        else:
            lines.append(
                f"- {label}显著性：平均超额 {_pct(excess.get('avg'))}，"
                f"95% CI [{_pct(excess.get('ci_low'))}, {_pct(excess.get('ci_high'))}]"
                f"（n={block.get('n')}，G={block.get('clusters')}）"
            )
    lines.append("")
    for warning in data["warnings"]:
        lines.append(f"> 警告：{warning['message']}")
    if data["warnings"]:
        lines.append("")
    for dimension in data["group_by"]:
        lines.extend(
            [
                f"## {data['dimension_labels'][dimension]}",
                "",
                "| 分组 | 样本 | 合格 | 胜率 | 平均净收益 | 平均超额 | 状态 |",
                "|---|---:|---:|---:|---:|---:|---|",
            ]
        )
        for group in data["groups"].get(dimension, []):
            lines.append(
                f"| {group['bucket']} | {group['n']} | {group['eligible_n']} | {_pct(group['win_rate'])} | "
                f"{_pct(group['avg_net_return'])} | {_pct(group['avg_excess_return'])} | "
                f"{group['sample_status_label']} |"
            )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
