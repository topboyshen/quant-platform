"""Backend contract for the deterministic cross-end Playwright acceptance fixture."""

from __future__ import annotations

import sys
import uuid
from collections.abc import Mapping
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parent))

import e2e_fixture as fixture_mod  # noqa: E402

from qp.models.signals import (  # noqa: E402
    DecisionOutcome,
    EodRun,
    RuleShadowOutcome,
    RuleShadowSignal,
    TargetDecision,
)


def _token(engine) -> str:
    from qp.auth.sessions import create_service_token

    with Session(engine) as session:
        token = create_service_token(session, f"e2e-acceptance-{uuid.uuid4().hex[:8]}", ["signals:read"])
        session.commit()
    return token


def _assert_subset(actual, expected, path="root"):
    if isinstance(expected, Mapping):
        assert isinstance(actual, Mapping), f"{path}: expected mapping, got {type(actual).__name__}"
        for key, expected_value in expected.items():
            assert key in actual, f"{path}.{key}: missing from actual"
            _assert_subset(actual[key], expected_value, f"{path}.{key}")
        return
    if isinstance(expected, list):
        assert isinstance(actual, list) and len(actual) == len(expected), f"{path}: list mismatch"
        for index, (actual_item, expected_item) in enumerate(zip(actual, expected, strict=True)):
            _assert_subset(actual_item, expected_item, f"{path}[{index}]")
        return
    assert actual == expected, f"{path}: expected {expected!r}, got {actual!r}"


def test_fixture_seed_api_and_oracle_contract(engine, client, tmp_path):
    fixture = fixture_mod.build_fixture()
    assert fixture["format"] == fixture_mod.FIXTURE_FORMAT
    assert fixture["schema_version"] == fixture_mod.FIXTURE_SCHEMA_VERSION
    out = fixture_mod.write_fixture(tmp_path / "fixture.json")
    assert out.is_file()
    assert "exactly" not in out.read_text(encoding="utf-8")

    fixture_mod.cleanup_e2e_fixture(Session(engine))
    try:
        with Session(engine) as session:
            fixture_mod.seed_e2e_fixture(session)
        # Re-seeding must be idempotent rather than duplicate-key failing.
        with Session(engine) as session:
            fixture_mod.seed_e2e_fixture(session)

        with Session(engine) as session:
            runs = list(session.scalars(select(EodRun).where(EodRun.run_id.in_(fixture_mod.RUN_IDS))))
            decisions = list(
                session.scalars(select(TargetDecision).where(TargetDecision.id.in_(fixture_mod.DECISION_IDS)))
            )
            outcomes = list(
                session.scalars(select(DecisionOutcome).where(DecisionOutcome.id.in_(fixture_mod.OUTCOME_IDS)))
            )
            rule_signals = list(
                session.scalars(select(RuleShadowSignal).where(RuleShadowSignal.id.in_(fixture_mod.RULE_SIGNAL_IDS)))
            )
            rule_outcomes = list(
                session.scalars(select(RuleShadowOutcome).where(RuleShadowOutcome.id.in_(fixture_mod.RULE_OUTCOME_IDS)))
            )
        assert len(runs) == len(fixture_mod.RUN_ROWS)
        assert len(decisions) == len(fixture_mod.DECISION_ROWS)
        assert len(outcomes) == len(fixture_mod.OUTCOME_ROWS)
        assert len(rule_signals) == len(fixture_mod.RULE_SIGNAL_ROWS)
        assert len(rule_outcomes) == len(fixture_mod.RULE_OUTCOME_ROWS)

        headers = {"authorization": f"Bearer {_token(engine)}"}
        pages = fixture["pages"]

        runs_response = client.get(pages["runs"]["api_path"], headers=headers)
        assert runs_response.status_code == 200
        runs_payload = runs_response.json()
        fixture_run_keys = [event["key"] for event in pages["runs"]["events"]]
        actual_runs = {str(row["run_id"]): row for row in runs_payload["rows"]}
        assert [key for key in actual_runs if key in fixture_run_keys] == fixture_run_keys
        for event in pages["runs"]["events"]:
            _assert_subset(actual_runs[event["key"]], event["api"], f"runs.{event['key']}")
            detail = client.get(f"/api/signals/runs/{event['key']}", headers=headers)
            assert detail.status_code == 200
            detail_payload = detail.json()
            _assert_subset(detail_payload["run"], event["api"], f"runs.{event['key']}.run")
            actual_decisions = {row["code"]: row for row in detail_payload["decisions"]}
            assert [decision["key"] for decision in event["decisions"]] == [
                row["code"]
                for row in detail_payload["decisions"]
                if row["code"] in {item["key"] for item in event["decisions"]}
            ]
            for decision in event["decisions"]:
                _assert_subset(actual_decisions[decision["key"]], decision["api"], f"decision.{decision['key']}")

        outcomes_response = client.get(pages["outcomes"]["api_path"], headers=headers)
        assert outcomes_response.status_code == 200
        outcomes_payload = outcomes_response.json()
        fixture_outcome_keys = [event["key"] for event in pages["outcomes"]["events"]]
        actual_outcomes = {str(row["id"]): row for row in outcomes_payload["rows"]}
        assert [key for key in actual_outcomes if key in fixture_outcome_keys] == fixture_outcome_keys
        for event in pages["outcomes"]["events"]:
            _assert_subset(actual_outcomes[event["key"]], event["api"], f"outcomes.{event['key']}")
            assert len(event["ui_cells"]) == len(pages["outcomes"]["headers"])

        rule_page = pages["rule_shadow"]
        rule_response = client.get(rule_page["api_path"], headers=headers)
        assert rule_response.status_code == 200
        rule_payload = rule_response.json()
        fixture_rule_keys = [event["key"] for event in rule_page["events"]]
        actual_rules = {str(row["id"]): row for row in rule_payload["rows"]}
        assert [key for key in actual_rules if key in fixture_rule_keys] == fixture_rule_keys
        _assert_subset(rule_payload["summary"], rule_page["summary"], "rule_shadow.summary")
        for event in rule_page["events"]:
            _assert_subset(actual_rules[event["key"]], event["api"], f"rule_shadow.{event['key']}")
            assert len(event["ui_cells"]) == len(rule_page["headers"])
    finally:
        with Session(engine) as session:
            fixture_mod.cleanup_e2e_fixture(session)
