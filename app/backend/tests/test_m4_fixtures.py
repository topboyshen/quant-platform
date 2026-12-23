"""Replay historical EOD risk decisions using only the inputs needed by the gate."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from qp.signals.eod import Signal, TargetEvaluation, apply_risk_gate, target_decisions
from qp.signals.universe import TARGETS

CASES = Path(__file__).parent / "fixtures/m4/eod_risk_cases.json"


def test_historical_eod_risk_decisions():
    days = json.loads(CASES.read_text(encoding="utf-8"))
    assert len(days) == 10
    by_code = {target.code: target for target in TARGETS}
    states = Counter()
    for day, sample in days.items():
        level = sample["risk_level"]
        evaluations = []
        cases = {}
        for case in sample["cases"]:
            for code in case["codes"]:
                assert code not in cases, (day, code)
                cases[code] = case
                target = by_code[code]
                signals = [
                    Signal(code, target.name, row["signal_type"], row["period"], "", {}, 0.0) for row in case["signals"]
                ]
                evaluations.append(TargetEvaluation(target, case["data_status"] == "ok", signals=signals))

        blocked = apply_risk_gate(evaluations, level)
        replay = target_decisions(evaluations, blocked, level)
        assert len(replay) == len(cases)
        assert {row["code"] for row in replay} == set(cases)
        for row in replay:
            code = row["code"]
            case = cases[code]
            assert row["risk_level"] == level and row["data_status"] == case["data_status"], (day, code)
            for field, expected in case["expected"].items():
                assert row[field] == expected, (day, code, field)
            actual_signals = [{"signal_type": s["signal_type"], "period": s["period"]} for s in row["raw_signals"]]
            assert actual_signals == case["signals"], (day, code)
            states[row["decision_state"]] += 1

    assert states == {"allowed": 3, "blocked": 8, "data_failed": 38, "no_trigger": 261}
