#!/usr/bin/env python3
"""Deterministic test-only seed and oracle for cross-end Playwright acceptance.

This module writes synthetic fixture rows into a test database and emits the
expected per-event API/UI oracle JSON. It is never imported by production code
and must only run against an isolated test/smoke database.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import delete, update  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from qp.auth.sessions import create_service_token  # noqa: E402
from qp.models.core import ServiceToken  # noqa: E402
from qp.models.market import TradingDay  # noqa: E402
from qp.models.ops import JobRun  # noqa: E402
from qp.models.research import EtfScore, EtfScoreRun  # noqa: E402
from qp.models.signals import (  # noqa: E402
    DecisionOutcome,
    EodRun,
    RuleShadowOutcome,
    RuleShadowSignal,
    TargetDecision,
)

FIXTURE_FORMAT = "qp-e2e-acceptance-fixture"
FIXTURE_SCHEMA_VERSION = "1.0"

SCOPE_NAME = "qp-e2e-research-only"
RUN_IDS = (880001, 880002)
DECISION_IDS = (880101, 880102, 880103, 880104, 880105, 880106)
OUTCOME_IDS = (880201, 880202, 880203, 880204, 880205, 880206, 880207, 880208)
RULE_SIGNAL_IDS = (880301, 880302)
RULE_OUTCOME_IDS = (880401, 880402, 880403, 880404)

UTC = dt.UTC
RUN_ROWS = (
    {
        "run_id": 880001,
        "decision_date": dt.date(2025, 5, 6),
        "attempt_no": 1,
        "status": "success",
        "decision_outcome": "emitted",
        "target_count": 40,
        "evaluated_count": 40,
        "failed_count": 0,
        "signal_count": 3,
        "allowed_signal_count": 1,
        "blocked_signal_count": 2,
        "started_at": dt.datetime(2025, 5, 6, 7, 0, tzinfo=UTC),
        "finished_at": dt.datetime(2025, 5, 6, 7, 1, tzinfo=UTC),
    },
    {
        "run_id": 880002,
        "decision_date": dt.date(2025, 5, 7),
        "attempt_no": 1,
        "status": "partial",
        "decision_outcome": "blocked",
        "target_count": 40,
        "evaluated_count": 38,
        "failed_count": 2,
        "signal_count": 1,
        "allowed_signal_count": 0,
        "blocked_signal_count": 1,
        "started_at": dt.datetime(2025, 5, 7, 7, 0, tzinfo=UTC),
        "finished_at": dt.datetime(2025, 5, 7, 7, 1, tzinfo=UTC),
    },
)
DECISION_ROWS = (
    {
        "id": 880101,
        "run_id": 880001,
        "decision_date": dt.date(2025, 5, 6),
        "code": "510300",
        "name": "沪深300ETF",
        "sector": "宽基",
        "data_status": "ok",
        "decision_state": "allowed",
        "risk_action": "allowed",
        "risk_level": "ok",
        "reason_code": "trigger",
        "reference_close": Decimal("4.1234"),
        "raw_trigger_count": 1,
    },
    {
        "id": 880102,
        "run_id": 880001,
        "decision_date": dt.date(2025, 5, 6),
        "code": "159915",
        "name": "创业板ETF",
        "sector": "成长",
        "data_status": "ok",
        "decision_state": "blocked",
        "risk_action": "blocked",
        "risk_level": "critical",
        "reason_code": "risk_block",
        "reference_close": Decimal("2.5000"),
        "raw_trigger_count": 2,
    },
    {
        "id": 880103,
        "run_id": 880001,
        "decision_date": dt.date(2025, 5, 6),
        "code": "512000",
        "name": "券商ETF",
        "sector": "非银",
        "data_status": "failed",
        "decision_state": "data_failed",
        "risk_action": "not_applicable",
        "risk_level": None,
        "reason_code": "data_missing",
        "reference_close": None,
        "raw_trigger_count": 0,
    },
    {
        "id": 880104,
        "run_id": 880002,
        "decision_date": dt.date(2025, 5, 7),
        "code": "510500",
        "name": "中证500ETF",
        "sector": "宽基",
        "data_status": "ok",
        "decision_state": "blocked",
        "risk_action": "blocked",
        "risk_level": "warning",
        "reason_code": "risk_warning",
        "reference_close": Decimal("3.2500"),
        "raw_trigger_count": 1,
    },
    {
        "id": 880105,
        "run_id": 880002,
        "decision_date": dt.date(2025, 5, 7),
        "code": "510300",
        "name": "沪深300ETF",
        "sector": "宽基",
        "data_status": "ok",
        "decision_state": "allowed",
        "risk_action": "allowed",
        "risk_level": None,
        "reason_code": "trigger",
        "reference_close": Decimal("4.2000"),
        "raw_trigger_count": 0,
    },
    {
        "id": 880106,
        "run_id": 880002,
        "decision_date": dt.date(2025, 5, 7),
        "code": "512100",
        "name": "中证1000ETF",
        "sector": "宽基",
        "data_status": "ok",
        "decision_state": "no_trigger",
        "risk_action": "not_applicable",
        "risk_level": None,
        "reason_code": "no_trigger",
        "reference_close": Decimal("2.1000"),
        "raw_trigger_count": 0,
    },
)
OUTCOME_ROWS = (
    {
        "id": 880201,
        "decision_id": 880101,
        "horizon_sessions": 1,
        "entry_date": dt.date(2025, 5, 7),
        "exit_date": dt.date(2025, 5, 8),
        "entry_price": Decimal("1.5000"),
        "exit_price": Decimal("1.5200"),
        "net_return": Decimal("0.012345"),
        "benchmark_return": Decimal("0.005"),
        "excess_return": Decimal("0.007345"),
        "fill_status": "filled",
        "details": {"entry_open": "1.5", "entry_fill": "1.5015"},
    },
    {
        "id": 880202,
        "decision_id": 880101,
        "horizon_sessions": 3,
        "entry_date": dt.date(2025, 5, 7),
        "exit_date": dt.date(2025, 5, 12),
        "entry_price": Decimal("1.5000"),
        "exit_price": Decimal("1.4800"),
        "net_return": Decimal("-0.015"),
        "benchmark_return": Decimal("0.01"),
        "excess_return": Decimal("-0.025"),
        "fill_status": "filled",
        "details": {"entry_open": "1.5", "entry_fill": "1.5015"},
    },
    {
        "id": 880203,
        "decision_id": 880102,
        "horizon_sessions": 5,
        "entry_date": dt.date(2025, 5, 8),
        "exit_date": dt.date(2025, 5, 15),
        "entry_price": Decimal("2.5000"),
        "exit_price": Decimal("2.4400"),
        "net_return": Decimal("-0.025"),
        "benchmark_return": Decimal("0.01"),
        "excess_return": Decimal("-0.035"),
        "fill_status": "filled",
        "details": {"entry_open": "2.5", "entry_fill": "2.5025"},
    },
    {
        "id": 880204,
        "decision_id": 880103,
        "horizon_sessions": 1,
        "entry_date": None,
        "exit_date": None,
        "entry_price": None,
        "exit_price": None,
        "net_return": None,
        "benchmark_return": None,
        "excess_return": None,
        "fill_status": "unfilled",
        "details": {},
    },
    {
        "id": 880205,
        "decision_id": 880104,
        "horizon_sessions": 1,
        "entry_date": dt.date(2025, 5, 8),
        "exit_date": dt.date(2025, 5, 9),
        "entry_price": Decimal("1.0000"),
        "exit_price": Decimal("1.0150"),
        "net_return": Decimal("0.015"),
        "benchmark_return": Decimal("0.005"),
        "excess_return": Decimal("0.010"),
        "fill_status": "filled",
        "details": {"entry_open": "1.0", "entry_fill": "1.0005"},
    },
    {
        "id": 880206,
        "decision_id": 880104,
        "horizon_sessions": 3,
        "entry_date": dt.date(2025, 5, 8),
        "exit_date": dt.date(2025, 5, 13),
        "entry_price": Decimal("1.1000"),
        "exit_price": Decimal("1.1280"),
        "net_return": Decimal("0.025"),
        "benchmark_return": Decimal("0.01"),
        "excess_return": Decimal("0.015"),
        "fill_status": "filled",
        "details": {"entry_open": "1.1", "entry_fill": "1.1005"},
    },
    {
        "id": 880207,
        "decision_id": 880105,
        "horizon_sessions": 3,
        "entry_date": None,
        "exit_date": None,
        "entry_price": None,
        "exit_price": None,
        "net_return": None,
        "benchmark_return": None,
        "excess_return": None,
        "fill_status": "unfilled",
        "details": {},
    },
    {
        "id": 880208,
        "decision_id": 880106,
        "horizon_sessions": 3,
        "entry_date": dt.date(2025, 5, 8),
        "exit_date": dt.date(2025, 5, 13),
        "entry_price": Decimal("1.0000"),
        "exit_price": Decimal("1.0040"),
        "net_return": Decimal("0.004"),
        "benchmark_return": Decimal("0.002"),
        "excess_return": Decimal("0.002"),
        "fill_status": "filled",
        "details": {"entry_open": "1.0", "entry_fill": "1.001"},
    },
)
RULE_SIGNAL_ROWS = (
    {
        "id": 880301,
        "rule_version": "qp-swing.v2",
        "signal_type": "volume_breakout_ma60_2x",
        "decision_date": dt.date(2025, 5, 6),
        "code": "510300",
        "name": "沪深300ETF",
        "sector": "宽基",
        "reference_close": Decimal("4.1234"),
        "volume_ratio": Decimal("2.5000"),
        "risk_level": "warning",
        "detail": {
            "close": 4.1234,
            "ma60": 4.0,
            "volume_ratio": 2.5,
            "rule": "qp-swing.v2",
            "volume_threshold": 2.0,
            "risk_level": "warning",
        },
    },
    {
        "id": 880302,
        "rule_version": "qp-swing.v2",
        "signal_type": "volume_breakout_ma60_2x",
        "decision_date": dt.date(2025, 5, 7),
        "code": "159915",
        "name": "创业板ETF",
        "sector": "成长",
        "reference_close": Decimal("2.5000"),
        "volume_ratio": Decimal("3.2500"),
        "risk_level": "critical",
        "detail": {
            "close": 2.5,
            "ma60": 2.4,
            "volume_ratio": 3.25,
            "rule": "qp-swing.v2",
            "volume_threshold": 2.0,
            "risk_level": "critical",
        },
    },
)
RULE_OUTCOME_ROWS = (
    {
        "id": 880401,
        "signal_id": 880301,
        "horizon_sessions": 1,
        "net_return": Decimal("0.0123"),
        "benchmark_return": Decimal("0.006"),
        "excess_return": Decimal("0.006"),
        "fill_status": "filled",
        "details": {},
    },
    {
        "id": 880402,
        "signal_id": 880301,
        "horizon_sessions": 3,
        "net_return": Decimal("-0.0234"),
        "benchmark_return": Decimal("0.006"),
        "excess_return": Decimal("-0.03"),
        "fill_status": "filled",
        "details": {},
    },
    {
        "id": 880403,
        "signal_id": 880301,
        "horizon_sessions": 5,
        "net_return": None,
        "benchmark_return": None,
        "excess_return": None,
        "fill_status": "unfilled",
        "details": {},
    },
    {
        "id": 880404,
        "signal_id": 880302,
        "horizon_sessions": 1,
        "net_return": Decimal("0.005"),
        "benchmark_return": Decimal("0.007"),
        "excess_return": Decimal("-0.002"),
        "fill_status": "filled",
        "details": {},
    },
)


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.2f}%"


def _basis_display(basis: Mapping[str, Any]) -> str:
    fields = {"entry_date": "入场日", "entry_open": "入场开盘价", "entry_fill": "含滑点入场价"}
    if basis["status"] == "conflict":
        parts = ["入场依据冲突"]
        for conflict in basis["conflicts"]:
            values = conflict["values_by_horizon"]
            rendered = " · ".join(
                f"{horizon}日 {'缺失' if values[horizon] is None else values[horizon]}"
                for horizon in sorted(values, key=int)
            )
            parts.append(f"{fields[conflict['field']]} {rendered}")
        return " ".join(parts)
    horizons = [f"{h}日" for h in basis["horizons"]]
    verdict = "一致" if basis["status"] == "consistent" else "依据不足"
    return f"{verdict} · 已成交持有期 {'、'.join(horizons)}" if horizons else "依据不足 · 暂无已成交持有期"


def _risk_label(level: str | None) -> str:
    labels = {
        "ok": "正常",
        "warning": "预警",
        "critical": "严重",
        "growth_blocked": "成长受限",
        "unavailable": "不可用",
    }
    return "—" if not level else labels.get(level, level)


def _rule_horizon_cell(outcomes: Mapping[str, Mapping[str, Any]], horizon: int) -> str:
    value = outcomes.get(str(horizon))
    if not value:
        return "待到期"
    if value["fill_status"] != "filled":
        return "未成交"
    role = value.get("return_role")
    text = _pct(value.get("net_return"))
    if not role or role == "unknown":
        return f"无依据 {text}"
    if role == "executable":
        return f"获准未校验 {text}"
    return f"反事实 {text}"


def _outcomes_oracle() -> list[dict[str, Any]]:
    decisions = {row["id"]: row for row in DECISION_ROWS}
    groups: dict[int, list[dict[str, Any]]] = {}
    for row in OUTCOME_ROWS:
        groups.setdefault(row["decision_id"], []).append(row)
    basis_by_decision: dict[int, dict[str, Any]] = {}
    for decision_id, rows in groups.items():
        filled = sorted((r for r in rows if r["fill_status"] == "filled"), key=lambda r: r["horizon_sessions"])
        horizons = [r["horizon_sessions"] for r in filled]
        conflicts: list[dict[str, Any]] = []
        complete = len(horizons) >= 2
        values_by_field: dict[str, dict[int, Any]] = {
            "entry_date": {},
            "entry_open": {},
            "entry_fill": {},
        }
        for row in filled:
            h = row["horizon_sessions"]
            details = row["details"]
            values_by_field["entry_date"][h] = row["entry_date"].isoformat() if row["entry_date"] else None
            for field in ("entry_open", "entry_fill"):
                raw = details.get(field)
                if raw is None:
                    complete = False
                    values_by_field[field][h] = None
                else:
                    values_by_field[field][h] = str(Decimal(str(raw)))
        for field, values in values_by_field.items():
            known = {value for value in values.values() if value is not None}
            if len(known) > 1:
                conflicts.append(
                    {
                        "field": field,
                        "values_by_horizon": {str(h): values[h] for h in sorted(values)},
                    }
                )
        basis_by_decision[decision_id] = {
            "status": "conflict" if conflicts else "consistent" if complete else "insufficient",
            "horizons": horizons,
            "conflicts": conflicts,
        }
    role_labels = {
        "executable": "可执行",
        "counterfactual_ungated": "未过闸反事实",
        "research_counterfactual": "非信号研究",
        "unknown": "无依据",
    }
    events: list[dict[str, Any]] = []
    for row in sorted(OUTCOME_ROWS, key=lambda item: item["id"], reverse=True):
        decision = decisions[row["decision_id"]]
        state, action = decision["decision_state"], decision["risk_action"]
        if state == "blocked" or action == "blocked":
            role = "counterfactual_ungated"
        elif state in {"no_trigger", "data_failed"}:
            role = "research_counterfactual"
        elif state == "allowed" and action == "allowed":
            role = "executable"
        else:
            role = "unknown"
        approved = role == "executable"
        net = float(row["net_return"]) if row["net_return"] is not None else None
        benchmark = float(row["benchmark_return"]) if row["benchmark_return"] is not None else None
        excess = float(row["excess_return"]) if row["excess_return"] is not None else None
        executable = net if approved and row["fill_status"] == "filled" and net is not None else None
        basis = basis_by_decision[row["decision_id"]]
        api_expected = {
            "id": row["id"],
            "decision_id": row["decision_id"],
            "code": decision["code"],
            "name": decision["name"],
            "decision_date": decision["decision_date"].isoformat(),
            "horizon_sessions": row["horizon_sessions"],
            "entry_date": row["entry_date"].isoformat() if row["entry_date"] else None,
            "exit_date": row["exit_date"].isoformat() if row["exit_date"] else None,
            "return_role": role,
            "return_role_label": role_labels[role],
            "executable": approved,
            "approval_status": "approved" if approved else "not_approved",
            "executable_net_return": executable,
            "fill_validation": "incomplete",
            "fill_confirmed": False,
            "confirmed_net_return": None,
            "net_return": net,
            "benchmark_return": benchmark,
            "excess_return": excess,
            "fill_status": row["fill_status"],
            "entry_basis": basis,
            "explanation": {
                "source": "decision_outcome",
                "computed": row["fill_status"] == "filled",
                "fill_status": row["fill_status"],
                "return_role": role,
                "reason_class": "computed" if row["fill_status"] == "filled" else "unfilled",
            },
        }
        ui_cells = [
            decision["code"],
            decision["name"],
            decision["decision_date"].isoformat(),
            str(row["horizon_sessions"]),
            role_labels[role],
            _pct(net),
            _pct(executable) if approved else "—",
            "未校验",
            _pct(benchmark),
            _pct(excess),
            row["fill_status"],
            _basis_display(basis),
        ]
        events.append({"key": str(row["id"]), "api": api_expected, "ui_cells": ui_cells})
    return events


def _runs_oracle() -> dict[str, Any]:
    decision_by_run: dict[int, list[dict[str, Any]]] = {}
    for decision in DECISION_ROWS:
        decision_by_run.setdefault(decision["run_id"], []).append(decision)
    events: list[dict[str, Any]] = []
    for run in sorted(RUN_ROWS, key=lambda item: (item["decision_date"], item["attempt_no"]), reverse=True):
        api_expected = {
            "run_id": run["run_id"],
            "decision_date": run["decision_date"].isoformat(),
            "attempt_no": run["attempt_no"],
            "status": run["status"],
            "outcome": run["decision_outcome"],
            "target_count": run["target_count"],
            "evaluated_count": run["evaluated_count"],
            "failed_count": run["failed_count"],
            "signal_count": run["signal_count"],
            "allowed": run["allowed_signal_count"],
            "blocked": run["blocked_signal_count"],
            "started_at": run["started_at"].astimezone(UTC).isoformat(),
            "finished_at": run["finished_at"].astimezone(UTC).isoformat(),
        }
        ui_cells = [
            str(run["run_id"]),
            run["decision_date"].isoformat(),
            str(run["attempt_no"]),
            run["status"],
            run["decision_outcome"] or "—",
            str(run["signal_count"]),
            str(run["allowed_signal_count"]),
            str(run["blocked_signal_count"]),
        ]
        details = []
        for decision in sorted(decision_by_run[run["run_id"]], key=lambda item: item["id"]):
            foot_fields = {
                "id": decision["id"],
                "code": decision["code"],
                "name": decision["name"],
                "sector": decision["sector"],
                "data_status": decision["data_status"],
                "decision_state": decision["decision_state"],
                "risk_action": decision["risk_action"],
                "risk_level": decision["risk_level"],
                "reason_code": decision["reason_code"],
                "reference_close": (
                    float(decision["reference_close"]) if decision["reference_close"] is not None else None
                ),
                "raw_trigger_count": decision["raw_trigger_count"],
            }
            details.append(
                {
                    "key": decision["code"],
                    "api": foot_fields,
                    "ui_cells": [
                        decision["code"],
                        decision["name"],
                        decision["decision_state"],
                        decision["risk_action"],
                        decision["reason_code"],
                    ],
                }
            )
        events.append({"key": str(run["run_id"]), "api": api_expected, "ui_cells": ui_cells, "decisions": details})
    return events


def _rule_shadow_oracle() -> dict[str, Any]:
    outcomes_by_signal: dict[int, dict[str, dict[str, Any]]] = {}
    for row in RULE_OUTCOME_ROWS:
        outcomes_by_signal.setdefault(row["signal_id"], {})[str(row["horizon_sessions"])] = {
            "fill_status": row["fill_status"],
            "net_return": float(row["net_return"]) if row["net_return"] is not None else None,
            "excess_return": float(row["excess_return"]) if row["excess_return"] is not None else None,
            "return_role": "counterfactual_ungated",
            "return_role_label": "未过闸反事实",
            "approval_status": "not_approved",
            "executable_net_return": None,
        }
    events: list[dict[str, Any]] = []
    for signal in sorted(RULE_SIGNAL_ROWS, key=lambda item: (item["decision_date"], item["code"]), reverse=True):
        outcomes = outcomes_by_signal.get(signal["id"], {})
        api_outcomes = {}
        for horizon, value in outcomes.items():
            api_outcomes[horizon] = {
                "fill_status": value["fill_status"],
                "net_return": value["net_return"],
                "excess_return": value["excess_return"],
                "return_role": value["return_role"],
                "return_role_label": value["return_role_label"],
                "approval_status": value["approval_status"],
                "executable_net_return": value["executable_net_return"],
                "explanation": {
                    "source": "rule_shadow_outcome",
                    "computed": value["fill_status"] == "filled",
                    "fill_status": value["fill_status"],
                    "return_role": "counterfactual_ungated",
                    "reason_class": "computed" if value["fill_status"] == "filled" else "unfilled",
                },
            }
        api_expected = {
            "id": signal["id"],
            "decision_date": signal["decision_date"].isoformat(),
            "code": signal["code"],
            "name": signal["name"],
            "sector": signal["sector"],
            "rule_version": signal["rule_version"],
            "signal_type": signal["signal_type"],
            "reference_close": (float(signal["reference_close"]) if signal["reference_close"] is not None else None),
            "risk_level": signal["risk_level"],
            "volume_ratio": float(signal["volume_ratio"]) if signal["volume_ratio"] is not None else None,
            "outcomes": api_outcomes,
        }
        ui_cells = [
            signal["decision_date"].isoformat(),
            signal["code"],
            signal["name"],
            signal["sector"],
            _risk_label(signal["risk_level"]),
            "—" if signal["volume_ratio"] is None else f"{float(signal['volume_ratio']):.2f}",
            *[_rule_horizon_cell(outcomes, horizon) for horizon in (1, 3, 5, 10, 20)],
        ]
        events.append({"key": str(signal["id"]), "api": api_expected, "ui_cells": ui_cells})
    return {
        "path": "/signals/rule-shadow",
        "api_path": "/api/signals/rule-shadow?limit=200",
        "key_field": "id",
        "request_path": "/signals/rule-shadow?limit=200",
        "headers": ["日期", "代码", "名称", "板块", "风控", "量比", "1日", "3日", "5日", "10日", "20日"],
        "summary": {
            "rule_version": "qp-swing.v2",
            "samples": len(RULE_SIGNAL_ROWS),
            "outcomes": len(RULE_OUTCOME_ROWS),
            "last_sample_date": max(row["decision_date"] for row in RULE_SIGNAL_ROWS).isoformat(),
            "return_role": "counterfactual_ungated",
            "executable": False,
        },
        "summary_text": f"共 {len(RULE_SIGNAL_ROWS)} 条 · 结果 {len(RULE_OUTCOME_ROWS)} 条 · 最后样本 2025-05-07",
        "events": events,
    }


def build_fixture() -> dict[str, Any]:
    return {
        "format": FIXTURE_FORMAT,
        "schema_version": FIXTURE_SCHEMA_VERSION,
        "pages": {
            "runs": {
                "path": "/signals",
                "api_path": "/api/signals/runs?limit=100",
                "request_path": "/signals",
                "key_field": "run_id",
                "headers": ["ID", "交易日", "次", "状态", "结论", "信号", "放行", "拦截"],
                "detail_headers": ["代码", "名称", "状态", "风控", "原因"],
                "events": _runs_oracle(),
            },
            "outcomes": {
                "path": "/signals/outcomes",
                "api_path": "/api/signals/outcomes?limit=200&offset=0",
                "request_path": "/signals/outcomes?limit=200&offset=0",
                "key_field": "id",
                "headers": [
                    "代码",
                    "名称",
                    "决策日",
                    "持有",
                    "收益角色",
                    "记录净收益",
                    "获准记录收益",
                    "确认成交收益",
                    "基准",
                    "超额",
                    "成交",
                    "已成交持有期的入场依据",
                ],
                "events": _outcomes_oracle(),
            },
            "rule_shadow": _rule_shadow_oracle(),
        },
    }


_ISOLATED_DB_NAME = re.compile(r"^(?:qptest_[a-z0-9_]+|qp_smoke|qp_e2e(?:_[a-z0-9_]+)?|qp_test(?:[_-][a-z0-9_]+)?)$")
_LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "::1"}


def assert_isolated_test_database(bind: Any) -> None:
    """Refuse fixture writes outside an explicitly named local test/smoke/e2e DB."""

    engine = getattr(bind, "engine", bind)
    url = engine.url
    database_name = str(url.database or "")
    if not _ISOLATED_DB_NAME.fullmatch(database_name.lower()):
        raise RuntimeError(
            "refusing cross-end acceptance fixture outside an isolated test/smoke/e2e database: "
            f"database={database_name!r}"
        )
    host = str(url.host or "")
    query_host = str(url.query.get("host") or "")
    if host not in _LOCAL_HOSTS:
        raise RuntimeError(f"refusing fixture on non-local database host: {host!r}")
    if query_host and not (query_host.startswith("/") or query_host in _LOCAL_HOSTS):
        raise RuntimeError(f"refusing fixture on non-local database socket/host: {query_host!r}")


def cleanup_e2e_fixture(session: Session) -> None:
    assert_isolated_test_database(session.get_bind())
    session.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.source == "qp-e2e-overview"))
    session.execute(delete(ServiceToken).where(ServiceToken.name == SCOPE_NAME))
    session.execute(delete(JobRun).where(JobRun.id.in_([880500, 880501, 880502])))
    session.execute(delete(JobRun).where(JobRun.job_name == "ops.e2e_noise", JobRun.id.between(881000, 881500)))
    session.execute(delete(EtfScoreRun).where(EtfScoreRun.id.in_([880605, 880620])))
    session.execute(delete(RuleShadowOutcome).where(RuleShadowOutcome.id.in_(RULE_OUTCOME_IDS)))
    session.execute(delete(RuleShadowSignal).where(RuleShadowSignal.id.in_(RULE_SIGNAL_IDS)))
    session.execute(delete(DecisionOutcome).where(DecisionOutcome.id.in_(OUTCOME_IDS)))
    session.execute(delete(TargetDecision).where(TargetDecision.id.in_(DECISION_IDS)))
    session.execute(delete(EodRun).where(EodRun.run_id.in_(RUN_IDS)))
    session.commit()


def seed_e2e_fixture(session: Session) -> None:
    assert_isolated_test_database(session.get_bind())
    cleanup_e2e_fixture(session)
    # Pin the overview's last open day without replacing an existing calendar.
    day = RUN_ROWS[-1]["decision_date"]
    if session.get(TradingDay, ("qp", day)) is None:
        session.add(TradingDay(origin="qp", date=day, source="qp-e2e-overview", is_open=True))
    start = dt.datetime(2025, 5, 7, 10, 10, tzinfo=UTC)
    before, after = start - dt.timedelta(minutes=1), start + dt.timedelta(minutes=1)
    session.add(
        JobRun(
            id=880500,
            job_name="market.health",
            started_at=before,
            finished_at=before,
            trigger="timer",
            status="failed",
            result={},
        )
    )
    session.add_all(
        JobRun(
            id=881000 + i,
            job_name="ops.e2e_noise",
            started_at=after,
            finished_at=after,
            trigger="timer",
            status="succeeded",
            result={},
        )
        for i in range(501)
    )
    for number, name, result in (
        (880501, "market.health", {"checks": {"e2e_coverage": "ok"}}),
        (880502, "research.compare", {"business_overall": "PASS", "notification_overall": "FAIL"}),
    ):
        session.add(
            JobRun(
                id=number,
                job_name=name,
                started_at=start,
                finished_at=start,
                trigger="timer",
                status="succeeded",
                result=result,
            )
        )
    for horizon in (5, 20):
        run_id = 880600 + horizon
        session.add(
            EtfScoreRun(
                id=run_id,
                model_version=f"e2e-model-{horizon}d",
                model_sha256="a" * 64,
                label_horizon=horizon,
                data_cutoff=day - dt.timedelta(days=int(horizon == 5)),
            )
        )
        session.flush()
        session.add(
            EtfScore(run_id=run_id, code="510300", name=f"e2e-row-{horizon}d", eligible=True, rank=1, score=0.02)
        )
    session.add_all([EodRun(**row) for row in RUN_ROWS])
    session.flush()
    session.add_all([TargetDecision(**row) for row in DECISION_ROWS])
    session.flush()
    session.add_all([DecisionOutcome(**row) for row in OUTCOME_ROWS])
    session.add_all([RuleShadowSignal(**row) for row in RULE_SIGNAL_ROWS])
    session.flush()
    session.add_all([RuleShadowOutcome(**row) for row in RULE_OUTCOME_ROWS])
    session.commit()


def write_fixture(path: Path, *, scoped_token: str | None = None) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fixture = build_fixture()
    if scoped_token:
        fixture["research_token"] = scoped_token
        path.touch(mode=0o600)
        path.chmod(0o600)
    payload = (json.dumps(fixture, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    path.write_bytes(payload)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed test-only cross-end acceptance fixture")
    parser.add_argument("--seed", action="store_true")
    parser.add_argument("--cleanup", action="store_true")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    if not args.seed and not args.cleanup:
        parser.error("--seed or --cleanup is required")
    from qp.db import get_engine

    engine = get_engine()
    try:
        assert_isolated_test_database(engine)
    except RuntimeError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    scoped_token = None
    with Session(engine) as session:
        if args.seed:
            seed_e2e_fixture(session)
            if args.out:
                scoped_token = create_service_token(session, SCOPE_NAME, ["research:read"])
                session.flush()
                session.execute(
                    update(ServiceToken)
                    .where(ServiceToken.name == SCOPE_NAME)
                    .values(expires_at=dt.datetime.now(UTC) + dt.timedelta(minutes=30))
                )
                session.commit()
        elif args.cleanup:
            cleanup_e2e_fixture(session)
    if args.out is not None:
        write_fixture(args.out, scoped_token=scoped_token)
    print(json.dumps({"ok": True, "seeded": args.seed, "out": str(args.out) if args.out else None}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
