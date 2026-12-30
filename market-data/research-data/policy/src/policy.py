"""Read-only guard for the frozen legacy candidate engine."""

import json
from pathlib import Path

_POLICY = Path(__file__).resolve().parents[1] / "edge-policy.json"


def _load():
    with _POLICY.open(encoding="utf-8") as stream:
        return json.load(stream)


def require_generation_allowed(reason=""):
    if _load().get("candidate_generation_enabled") is not True:
        raise PermissionError(f"Candidate generation is disabled. {reason}")


def require_execution_allowed(reason=""):
    if _load().get("execution_enabled") is not True:
        raise PermissionError(f"Execution is disabled. {reason}")


def assert_frozen_state():
    """Validate the checked-in decision, including when Python runs with -O."""
    policy = _load()
    if (
        policy["system_mode"] != "EDGE_DISCOVERY"
        or type(policy["active_capital_fraction"]) not in (int, float)
        or policy["active_capital_fraction"] != 0
        or policy["candidate_generation_enabled"] is not False
        or policy["random_rule_search_enabled"] is not False
        or policy["historical_parameter_search_enabled"] is not False
        or policy["execution_enabled"] is not False
        or policy["reactivation_requires_human_approved_edge_thesis"] is not True
        or policy["old_forecast_chain"]["frozen"] is not True
        or policy["candidate_schema_in_production_db"] is not False
    ):
        raise PermissionError("Legacy candidate policy does not match the freeze")
    return policy
