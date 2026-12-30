"""Offline checks only. No scheduler or account is accessed."""

import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch

source = Path(__file__).resolve().parents[1] / "src" / "policy.py"
spec = importlib.util.spec_from_file_location("legacy_candidate_policy", source)
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)


class FrozenPolicyTest(unittest.TestCase):
    def test_frozen_counts(self):
        chain = policy.assert_frozen_state()["old_forecast_chain"]
        self.assertEqual(chain["frozen_forecast_count"], 120)
        self.assertEqual(chain["frozen_outcome_count"], 90)
        self.assertEqual(chain["frozen_pending_review_count"], 90)
        self.assertEqual(chain["tombstone_metric_cohort_count"], 60)
        self.assertIs(chain["no_revision_no_settlement_no_evaluation"], True)

    def test_generation_and_execution_are_blocked(self):
        for gate in (policy.require_generation_allowed, policy.require_execution_allowed):
            with self.subTest(gate=gate.__name__), self.assertRaises(PermissionError):
                gate("offline check")

    def test_missing_and_non_boolean_flags_are_never_permission(self):
        for doc in ({}, {"candidate_generation_enabled": "false", "execution_enabled": 1}):
            with patch.object(policy, "_load", return_value=doc):
                with self.assertRaises(PermissionError):
                    policy.require_generation_allowed()
                with self.assertRaises(PermissionError):
                    policy.require_execution_allowed()

    def test_changed_decision_is_detected(self):
        frozen = policy.assert_frozen_state()
        for key, changed in (
            ("execution_enabled", True),
            ("candidate_generation_enabled", True),
            ("active_capital_fraction", 0.1),
            ("active_capital_fraction", False),
            ("reactivation_requires_human_approved_edge_thesis", False),
            ("old_forecast_chain", {"frozen": False}),
        ):
            with self.subTest(key=key), patch.object(policy, "_load", return_value={**frozen, key: changed}):
                with self.assertRaises(PermissionError):
                    policy.assert_frozen_state()


if __name__ == "__main__":
    unittest.main()
