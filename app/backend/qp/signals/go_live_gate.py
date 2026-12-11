"""Formal, read-only go-live gate for the swing signal strategy.

Only verified timer attempts and eligible decisions may supply a live event.
The shared chain reader resolves corrections at the requested cutoff.
Daily repetitions of one weekly signal are collapsed to one event keyed by
``(code, signal_type, signal detail.data_date)``; the earliest allowed decision
for the event supplies its T+20 outcome. Passing the gate does not enable live
trading by itself; it is evidence for a separate, manual execution decision.
"""

from __future__ import annotations

import datetime as dt
import math
import statistics
from collections import defaultdict
from collections.abc import Mapping
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from qp.models.chain import ChainAttempt, ChainBatch, ChainDecision
from qp.models.ops import JobRun
from qp.models.signals import EodRun, RiskSnapshot
from qp.signals.acceptance import formal_evaluation
from qp.signals.chain_base import CST, natural_batch_key
from qp.signals.chain_read import day_end, decision_rows, unverified_native_fill

EventKey = tuple[str, str, str]
MACRO_FIELDS = frozenset({"vix", "us_10y", "crude_oil"})
HORIZON = 20
MIN_MATURED_T20_EVENTS = 30
MIN_T20_AVG_EXCESS = 0.0
MIN_T20_MEDIAN_EXCESS = 0.0
MIN_T20_WIN_RATE = 0.5
MAX_OUTCOME_STALE_DAYS = 14


def _check(check_id: str, status: str, detail: str, **metrics: Any) -> dict[str, Any]:
    return {"id": check_id, "status": status, "detail": detail, "metrics": metrics}


def _event_keys(row: Mapping[str, Any]) -> set[EventKey]:
    """Collapse daily decisions to unique signal events."""
    keys: set[EventKey] = set()
    raw = row["raw_signals"]
    if not isinstance(raw, list) or len(raw) != row["raw_trigger_count"]:
        return set()
    for signal in raw:
        if not isinstance(signal, dict):
            return set()
        signal_type = signal.get("signal_type")
        detail = signal.get("detail")
        stamp = (detail.get("data_date") if isinstance(detail, dict) else None) or signal.get("data_date")
        if not isinstance(stamp, str):
            return set()
        try:
            data_date = dt.date.fromisoformat(stamp)
        except ValueError:
            return set()
        if not isinstance(signal_type, str) or not signal_type.strip() or data_date > row["trade_date"]:
            return set()
        keys.add((row["code"], signal_type.strip(), data_date.isoformat()))
    return keys


def _stats(event_rows: Mapping[EventKey, dict[str, Any]]) -> dict[str, Any]:
    values = list(event_rows.values())
    net = [float(item["net_return"]) for item in values]
    excess = [float(item["excess_return"]) for item in values]
    entries = [item["entry_date"] for item in values if item["entry_date"] is not None]
    latest_exit = max((item["exit_date"] for item in values), default=None)
    latest_collection = max((item["collected_at"] for item in values), default=None)
    return {
        "latest_exit_date": latest_exit.isoformat() if latest_exit else None,
        "latest_collected_at": latest_collection.astimezone(CST).isoformat() if latest_collection else None,
        "matured_t20_events": len(values),
        "avg_net_return": statistics.mean(net) if net else None,
        "median_net_return": statistics.median(net) if net else None,
        "avg_excess_return": statistics.mean(excess) if excess else None,
        "median_excess_return": statistics.median(excess) if excess else None,
        "win_rate": (sum(1 for value in net if value > 0) / len(net)) if net else None,
        "latest_entry_date": max(entries).isoformat() if entries else None,
    }


def _eligible(row: Mapping[str, Any]) -> bool:
    return (
        row["batch_key"] == natural_batch_key(row["trade_date"])
        and row["run_status"] == "success"
        and row["failed_count"] == 0
        and row["decision_state"] == "allowed"
        and row["raw_trigger_count"] > 0
        and row["signal_state"] == "triggered"
        and row["risk_state"] == "allowed"
        and row["verdict"] == "eligible"
        and row["eligibility_run_id"] == str(row["run_id"])
    )


def _outcome_status(row: Mapping[str, Any]) -> str:
    # Check validity *after* revision selection. A withdrawn fill must never
    # reappear via the legacy outcome table or a search for earlier fills.
    if row["result_state"] in ("invalid", "expired_uncollected"):
        return str(row["result_state"])
    if row["result_state"] in (None, "pending_maturity"):
        return "pending"
    entry, exit_day = row["entry_date"], row["exit_date"]
    if (
        not unverified_native_fill(row)
        and row["source_kind"] == "native"
        and row["result_state"] == "matured"
        and row["execution_state"] == "filled"
        and entry
        and exit_day
        and row["evaluation_as_of"]
        and row["trade_date"] < entry
        and (exit_day - entry).days >= HORIZON - 1
        and exit_day <= row["evaluation_as_of"]
        and all(row[key] is not None and math.isfinite(row[key]) for key in ("net_return", "excess_return"))
    ):
        return "matured"
    return "unverified"


def _complete_runs(rows: list[dict[str, Any]]) -> set[int]:
    """Verify coverage using the frozen universe and the actual per-attempt decisions."""
    by_run: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_run[row["run_id"]].append(row)
    complete = set()
    for run_id, batch in by_run.items():
        first = batch[0]
        if (
            first["batch_key"] == natural_batch_key(first["trade_date"])
            and first["expected_target_count"] == first["target_count"] == first["evaluated_count"] == len(batch)
            and all(row["universe_version"] == first["batch_universe"] and row["data_status"] == "ok" for row in batch)
        ):
            complete.add(run_id)
    return complete


def _sample(rows: list[dict[str, Any]], today: dt.date, complete: set[int]) -> dict[str, Any]:
    live = [row for row in rows if row["run_id"] in complete and _eligible(row)]
    # Rows are ordered by decision date and id. Keep the earliest usable fill
    # per event. If there is none, surface outstanding collection before a
    # terminal unfilled result from another repetition of the same signal.
    rank = {"matured": 0, "unverified": 1, "expired_uncollected": 2, "pending": 3, "invalid": 4}
    events: dict[EventKey, tuple[str, dict[str, Any]]] = {}
    for row in live:
        status = _outcome_status(row)
        keys = _event_keys(row)
        if not keys:
            # Preserve the gap in G4 without inventing a usable event.
            events[row["code"], "unverified", row["attempt_id"]] = ("unverified", row)
        for key in keys:
            if key not in events or rank[status] < rank[events[key][0]]:
                events[key] = (status, row)
    filled = {key: row for key, (state, row) in events.items() if state == "matured"}
    due = overdue = unknown_date = unresolved = 0
    evidence = []
    for key, (state, row) in sorted(events.items()):
        expected = row["expected_maturity_date"] or row["exit_date"]
        if expected is None:
            unknown_date += 1
            # A fresh decision cannot yet have seen 20 sessions. Once that
            # is possible, a missing calendar must not hide stalled collection.
            if state == "pending" and (today - row["trade_date"]).days >= HORIZON:
                unresolved += 1
        elif expected <= today:
            due += 1
        if state == "expired_uncollected" or (state == "pending" and expected and expected < today):
            overdue += 1
        evidence.append(
            {
                "event": list(key),
                "state": state,
                "decision_uid": row["decision_uid"],
                "run_id": row["run_id"],
                "attempt_id": row["attempt_id"],
                "outcome_uid": row["outcome_uid"],
                "revision": row["revision"],
                "expected_maturity_date": expected.isoformat() if expected else None,
            }
        )
    latest = max((row["trade_date"] for row in live), default=None)
    return {
        "live_allowed_decisions": len(live),
        "live_allowed_events": len(events),
        "latest_allowed_date": latest.isoformat() if latest else None,
        "pending_events": sum(state in ("pending", "expired_uncollected") for state, _ in events.values()),
        "invalid_events": sum(state == "invalid" for state, _ in events.values()),
        "unverified_events": sum(state == "unverified" for state, _ in events.values()),
        "due_events": due,
        "overdue_events": overdue,
        "unknown_maturity_events": unknown_date,
        "unresolved_maturity_events": unresolved,
        "event_evidence": evidence,
        **_stats(filled),
    }


def _latest_run(session: Session, today: dt.date, cutoff: dt.datetime) -> EodRun | None:
    # Never let an untracked run silently fall back to an older healthy one.
    source = (
        select(ChainBatch.source)
        .select_from(ChainAttempt)
        .join(ChainDecision, ChainDecision.decision_uid == ChainAttempt.decision_uid)
        .join(ChainBatch, ChainBatch.batch_key == ChainDecision.batch_key)
        .where(
            ChainAttempt.run_id == EodRun.run_id,
            ChainDecision.trade_date == EodRun.decision_date,
            ChainDecision.origin == "native",
            ChainDecision.created_at < cutoff,
            ChainAttempt.created_at < cutoff,
            ChainAttempt.completed_at < cutoff,
            ChainBatch.created_at < cutoff,
        )
        .correlate(EodRun)
    )
    result = session.scalar(
        select(EodRun)
        .where(
            EodRun.legacy_run_id.is_(None),
            func.coalesce(EodRun.details["batch_source"].astext, "timer") == "timer",
            EodRun.decision_date <= today,
            EodRun.started_at < cutoff,
            ~source.where(ChainBatch.source == "manual").exists(),
        )
        .order_by(EodRun.decision_date.desc(), EodRun.attempt_no.desc(), EodRun.run_id.desc())
        .limit(1)
    )
    if not result or result.finished_at is None or result.finished_at >= cutoff:
        # A later completion must not reveal a final status in yesterday's report.
        return None
    return result


def _missing_macro(snapshot: RiskSnapshot | None, cutoff: dt.datetime) -> list[str]:
    if snapshot is None:
        return sorted(MACRO_FIELDS)
    missing = set(snapshot.missing_fields or [])
    for field in MACRO_FIELDS:
        value = snapshot.values.get(field)
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
            missing.add(field)
            continue
        # Current producers use Unix seconds. Older snapshots have only
        # decision_at and the EOD completion time as visibility evidence.
        for times in (snapshot.available_at, snapshot.observed_at):
            if field not in times:
                continue
            try:
                stamp = float(times[field])
                if not (
                    math.isfinite(stamp) and stamp <= snapshot.decision_at.timestamp() and stamp < cutoff.timestamp()
                ):
                    missing.add(field)
            except (TypeError, ValueError):
                missing.add(field)
    return sorted(missing)


def _accepted(run: EodRun | None, acceptance: JobRun | None) -> bool:
    """The scheduled acceptance must attest to the exact attempt selected for G1."""
    if run is None or acceptance is None or acceptance.status != "succeeded":
        return False
    result = acceptance.result
    if (
        not isinstance(result, dict)
        or not formal_evaluation(acceptance, run.decision_date)
        or result.get("formal_evaluation") is not True
        or result.get("evaluation_run_id") != acceptance.id
        or result.get("verdict") != "PASS"
        or result.get("ok") is not True
        or result.get("date") != run.decision_date.isoformat()
        or result.get("run_quality") not in ("natural", "retry_recovered")
        or not isinstance(result.get("checks"), list)
    ):
        return False
    # Historical jobs may have had their result replaced by a later re-evaluation.
    try:
        generated = dt.datetime.fromisoformat(result["generated_at"])
        if not (
            acceptance.finished_at
            and run.finished_at
            and run.finished_at <= generated <= acceptance.finished_at
            and acceptance.started_at <= generated
        ):
            return False
        if result["run_quality"] == "retry_recovered":
            delivery = result["delivery"]
            delivered = dt.datetime.fromisoformat(delivery["last_ok_at"])
            if not (
                delivery["recovery"] == "retry"
                and delivery["execution_source"] in ("scheduled", "scheduled_retry")
                and delivery["send_execution_source"] == "scheduled"
                and type(delivery["message_id"]) is int
                and delivery["message_id"] > 0
                and delivered.astimezone(CST).date() == run.decision_date
                and delivered <= acceptance.started_at
            ):
                return False
    except (KeyError, ValueError, TypeError):
        return False
    evidence = [item for item in result["checks"] if isinstance(item, dict) and item.get("id") == "A1_run"]
    return (
        len(evidence) == 1
        and evidence[0].get("status") == "PASS"
        and isinstance(evidence[0].get("metrics"), dict)
        and evidence[0]["metrics"].get("run_id") == run.run_id
    )


def evaluate(session: Session, *, as_of: dt.date | None = None) -> dict[str, Any]:
    """Evaluate completed evidence through the requested Shanghai date."""
    today = as_of or dt.datetime.now(CST).date()
    cutoff = day_end(today)
    checks: list[dict[str, Any]] = []
    rows = decision_rows(session, horizon=HORIZON, as_of=today, natural_only=True)
    complete = _complete_runs(rows)
    live_run = _latest_run(session, today, cutoff)
    verified = live_run is not None and live_run.run_id in complete
    if live_run is None:
        checks.append(_check("G1_eod_healthy", "FAIL", "截至复盘日没有可确认已完成的最新自然 EOD"))
    else:
        ok = verified and live_run.status == "success" and int(live_run.failed_count or 0) == 0
        checks.append(
            _check(
                "G1_eod_healthy",
                "PASS" if ok else "FAIL",
                f"最新 live EOD {live_run.decision_date} attempt {live_run.attempt_no}: "
                f"status={live_run.status}, failed={live_run.failed_count}, 自然批次已核实={verified}",
                verified=verified,
                decision_date=live_run.decision_date.isoformat(),
                run_status=live_run.status,
                failed_count=int(live_run.failed_count or 0),
            )
        )

    acceptance = session.scalars(
        select(JobRun)
        .where(
            JobRun.job_name == "signals.acceptance",
            JobRun.trigger == "timer",
            JobRun.started_at < cutoff,
        )
        .order_by(JobRun.started_at.desc(), JobRun.id.desc())
        .limit(1)
    ).first()
    if acceptance and (acceptance.finished_at is None or acceptance.finished_at >= cutoff):
        acceptance = None
    acceptance_ok = verified and _accepted(live_run, acceptance)
    checks.append(
        _check(
            "G2_acceptance",
            "PASS" if acceptance_ok else "FAIL",
            "定时验收已确认同一自然 EOD 尝试"
            if acceptance_ok
            else f"定时验收未能确认同一自然 EOD 尝试，作业状态 {getattr(acceptance, 'status', 'missing')}",
            run_id=getattr(acceptance, "id", None),
            acceptance_status=getattr(acceptance, "status", None),
        )
    )

    snapshot = (
        session.scalars(
            select(RiskSnapshot).where(
                RiskSnapshot.run_id == live_run.run_id,
                RiskSnapshot.decision_at < cutoff,
            )
        ).first()
        if live_run is not None and verified
        else None
    )
    macro_missing = _missing_macro(snapshot, cutoff)
    macro_ok = snapshot is not None and not (MACRO_FIELDS <= set(macro_missing))
    checks.append(
        _check(
            "G3_macro_data",
            "PASS" if macro_ok else "FAIL",
            "最新自然批次有可用宏观字段" if macro_ok else f"最新风控快照缺失: {','.join(macro_missing)}",
            level=getattr(snapshot, "level", None),
            missing_fields=macro_missing,
        )
    )

    stats = _sample(rows, today, complete)
    latest_exit = stats["latest_exit_date"]
    stale_days = (today - dt.date.fromisoformat(latest_exit)).days if latest_exit else None
    freshness_ok = (
        stale_days is not None
        and 0 <= stale_days <= MAX_OUTCOME_STALE_DAYS
        and not stats["overdue_events"]
        and not stats["unverified_events"]
        and not stats["unresolved_maturity_events"]
    )
    freshness_detail = (
        f"最近 T+20 退出 {latest_exit or '—'}（阈值 {MAX_OUTCOME_STALE_DAYS} 天），"
        f"已到期 {stats['due_events']}，逾期未采集 {stats['overdue_events']}，"
        f"未核实 {stats['unverified_events']}，到期日未知 {stats['unknown_maturity_events']}"
        f"（其中可能已到期 {stats['unresolved_maturity_events']}）"
    )
    checks.append(
        _check(
            "G4_outcome_freshness",
            "PASS" if freshness_ok else "FAIL",
            freshness_detail,
            stale_days=stale_days,
            latest_entry_date=stats["latest_entry_date"],
            latest_exit_date=latest_exit,
            latest_collected_at=stats["latest_collected_at"],
            due_events=stats["due_events"],
            overdue_events=stats["overdue_events"],
            unverified_events=stats["unverified_events"],
            unknown_maturity_events=stats["unknown_maturity_events"],
            unresolved_maturity_events=stats["unresolved_maturity_events"],
        )
    )

    checks.append(
        _check(
            "G5_matured_t20_events",
            "PASS" if stats["matured_t20_events"] >= MIN_MATURED_T20_EVENTS else "FAIL",
            f"成熟 T+20 唯一事件 {stats['matured_t20_events']} / 阈值 {MIN_MATURED_T20_EVENTS}",
            actual=stats["matured_t20_events"],
            required=MIN_MATURED_T20_EVENTS,
        )
    )

    for check_id, label, actual, required in (
        ("G6_t20_avg_excess", "T+20 平均超额", stats["avg_excess_return"], MIN_T20_AVG_EXCESS),
        ("G7_t20_median_excess", "T+20 中位超额", stats["median_excess_return"], MIN_T20_MEDIAN_EXCESS),
        ("G8_t20_win_rate", "T+20 胜率", stats["win_rate"], MIN_T20_WIN_RATE),
    ):
        ok = (
            actual is not None and actual > required
            if check_id != "G8_t20_win_rate"
            else (actual is not None and actual >= required)
        )
        checks.append(
            _check(
                check_id,
                "PASS" if ok else "FAIL",
                f"{label} {actual if actual is not None else '—'} / 阈值 {required}",
                actual=actual,
                required=required,
            )
        )

    blocking = [check["id"] for check in checks if check["status"] != "PASS"]
    return {
        "verdict": "PASS" if not blocking else "FAIL",
        "as_of": today.isoformat(),
        "horizon": HORIZON,
        "thresholds": {
            "min_matured_t20_events": MIN_MATURED_T20_EVENTS,
            "min_t20_avg_excess": MIN_T20_AVG_EXCESS,
            "min_t20_median_excess": MIN_T20_MEDIAN_EXCESS,
            "min_t20_win_rate": MIN_T20_WIN_RATE,
            "max_outcome_stale_days": MAX_OUTCOME_STALE_DAYS,
        },
        "definitions": {
            "scope": "仅已核实自然批次的成功尝试，须有资格、触发且获准",
            "event": "同一 (code, signal_type, detail.data_date) 的多次日度决策合并为一个事件；取该事件最早一笔已成交的 T+20 结果",
            "outcome": "截至上海当日结束的最新可见 T+20 修订，须绑定同一尝试、已成交、已成熟、净收益及超额非空",
            "pass": "所有检查 PASS 才为 PASS；PASS 不等于自动开启实盘",
        },
        "sample": stats,
        "checks": checks,
        "blocking": blocking,
    }


def _pct(value: Any) -> str:
    return "—" if value is None else f"{float(value) * 100:.2f}%"


def markdown(data: Mapping[str, Any]) -> str:
    """Operator-facing rendering of the gate result."""
    sample = data["sample"]
    lines = [
        f"# 信号策略上线门禁（{data['horizon']} 日）",
        "",
        f"- 截至：{data['as_of']}",
        f"- 结论：**{data['verdict']}**",
        f"- 样本：live allowed 决策 {sample['live_allowed_decisions']}，"
        f"唯一事件 {sample['live_allowed_events']}，成熟 T+20 {sample['matured_t20_events']}，"
        f"待采集 {sample['pending_events']}，无效 {sample['invalid_events']}，未核实 {sample['unverified_events']}",
        f"- 绩效：平均净收益 {_pct(sample['avg_net_return'])}，"
        f"中位净收益 {_pct(sample['median_net_return'])}，"
        f"平均超额 {_pct(sample['avg_excess_return'])}，"
        f"中位超额 {_pct(sample['median_excess_return'])}，"
        f"胜率 {_pct(sample['win_rate'])}",
        f"- 最近 allowed：{sample['latest_allowed_date'] or '—'}；最近 T+20 入场：{sample['latest_entry_date'] or '—'}",
        f"- 最近有效退出 {sample['latest_exit_date'] or '—'}，最近采集 {sample['latest_collected_at'] or '—'}",
        "",
        "| 检查 | 状态 | 说明 |",
        "|---|---|---|",
    ]
    for check in data["checks"]:
        lines.append(f"| {check['id']} | {check['status']} | {check['detail']} |")
    lines.extend(["", "只读门禁；PASS 不等于自动开启实盘。"])
    return "\n".join(lines) + "\n"
