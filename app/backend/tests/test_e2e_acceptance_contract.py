"""Backend contract and isolation checks for the cross-end Playwright fixture."""

from __future__ import annotations

import datetime as dt
import json
import sys
import uuid
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parent))

import e2e_fixture as fixture_mod  # noqa: E402

from qp.auth.sessions import token_hash  # noqa: E402
from qp.models.core import ServiceToken  # noqa: E402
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


def _cleanup_all(engine) -> None:
    with Session(engine) as session:
        for model in (RuleShadowOutcome, RuleShadowSignal, DecisionOutcome, TargetDecision, EodRun):
            session.execute(delete(model))
        session.commit()


def _parse_instant(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def _assert_subset(actual, expected, path="root"):
    if isinstance(expected, Mapping):
        assert isinstance(actual, Mapping), f"{path}: expected mapping, got {type(actual).__name__}"
        for key, expected_value in expected.items():
            assert key in actual, f"{path}.{key}: missing from actual"
            if key in {"started_at", "finished_at"} and expected_value is not None:
                assert isinstance(actual[key], str), f"{path}.{key}: timestamp must be string"
                assert _parse_instant(actual[key]) == _parse_instant(expected_value), (
                    f"{path}.{key}: expected {expected_value!r}, got {actual[key]!r}"
                )
                continue
            _assert_subset(actual[key], expected_value, f"{path}.{key}")
        return
    if isinstance(expected, list):
        assert isinstance(actual, list) and len(actual) == len(expected), f"{path}: list mismatch"
        for index, (actual_item, expected_item) in enumerate(zip(actual, expected, strict=True)):
            _assert_subset(actual_item, expected_item, f"{path}[{index}]")
        return
    if expected is None:
        assert actual is None, f"{path}: expected None, got {actual!r}"
    elif isinstance(expected, bool):
        assert isinstance(actual, bool) and actual == expected, f"{path}: expected {expected!r}, got {actual!r}"
    elif isinstance(expected, (int, float)):
        assert isinstance(actual, (int, float)) and not isinstance(actual, bool), (
            f"{path}: expected number, got {type(actual).__name__}"
        )
        assert type(actual) is type(expected), (
            f"{path}: expected {type(expected).__name__}, got {type(actual).__name__}"
        )
        assert actual == expected, f"{path}: expected {expected!r}, got {actual!r}"
    elif isinstance(expected, str):
        assert isinstance(actual, str) and actual == expected, f"{path}: expected {expected!r}, got {actual!r}"
    else:
        assert actual == expected, f"{path}: expected {expected!r}, got {actual!r}"


def test_fixture_guard_requires_named_local_test_database():
    def bind(url: str):
        return SimpleNamespace(engine=SimpleNamespace(url=make_url(url)))

    for allowed in (
        "postgresql+psycopg://postgres@/qptest_abc123?host=/tmp/pg",
        "postgresql+psycopg://postgres@/qp_smoke?host=/tmp/pg",
        "postgresql+psycopg://postgres@/qp_e2e_local?host=/tmp/pg",
        "postgresql+psycopg://postgres@127.0.0.1/qptest_x",
    ):
        fixture_mod.assert_isolated_test_database(bind(allowed))
    for rejected in (
        "postgresql+psycopg://postgres@/qp_latest?host=/tmp/pg",
        "postgresql+psycopg://postgres@/qp_prod_contest?host=/tmp/pg",
        "postgresql+psycopg://postgres@/qp?host=/tmp/pg",
        "postgresql+psycopg://postgres@prod.example.com/qptest_x",
        "postgresql+psycopg://postgres@/qptest_x?host=10.0.0.5",
    ):
        with pytest.raises(RuntimeError):
            fixture_mod.assert_isolated_test_database(bind(rejected))


def test_fixture_seed_api_and_oracle_contract(engine, client, tmp_path):
    fixture = fixture_mod.build_fixture()
    assert fixture["format"] == fixture_mod.FIXTURE_FORMAT
    assert fixture["schema_version"] == fixture_mod.FIXTURE_SCHEMA_VERSION
    assert len(fixture["pages"]["runs"]["events"]) == 2
    assert sum(len(event["decisions"]) for event in fixture["pages"]["runs"]["events"]) == 6
    assert len(fixture["pages"]["outcomes"]["events"]) == 8
    assert len(fixture["pages"]["rule_shadow"]["events"]) == 2
    out = fixture_mod.write_fixture(tmp_path / "fixture.json")
    assert out.is_file()
    assert json.loads(out.read_text(encoding="utf-8")) == fixture

    token = _token(engine)
    try:
        _cleanup_all(engine)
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

        headers = {"authorization": f"Bearer {token}"}
        pages = fixture["pages"]

        runs_response = client.get(pages["runs"]["api_path"], headers=headers)
        assert runs_response.status_code == 200
        runs_payload = runs_response.json()
        fixture_run_keys = [event["key"] for event in pages["runs"]["events"]]
        assert runs_payload["total"] == len(fixture_run_keys)
        assert [str(row["run_id"]) for row in runs_payload["rows"]] == fixture_run_keys
        actual_runs = {str(row["run_id"]): row for row in runs_payload["rows"]}
        for event in pages["runs"]["events"]:
            _assert_subset(actual_runs[event["key"]], event["api"], f"runs.{event['key']}")
            detail = client.get(f"/api/signals/runs/{event['key']}", headers=headers)
            assert detail.status_code == 200
            detail_payload = detail.json()
            _assert_subset(detail_payload["run"], event["api"], f"runs.{event['key']}.run")
            assert [row["code"] for row in detail_payload["decisions"]] == [
                decision["key"] for decision in event["decisions"]
            ]
            actual_decisions = {row["code"]: row for row in detail_payload["decisions"]}
            for decision in event["decisions"]:
                _assert_subset(actual_decisions[decision["key"]], decision["api"], f"decision.{decision['key']}")

        outcomes_response = client.get(pages["outcomes"]["api_path"], headers=headers)
        assert outcomes_response.status_code == 200
        outcomes_payload = outcomes_response.json()
        fixture_outcome_keys = [event["key"] for event in pages["outcomes"]["events"]]
        assert outcomes_payload["total"] == len(fixture_outcome_keys)
        assert [str(row["id"]) for row in outcomes_payload["rows"]] == fixture_outcome_keys
        actual_outcomes = {str(row["id"]): row for row in outcomes_payload["rows"]}
        for event in pages["outcomes"]["events"]:
            _assert_subset(actual_outcomes[event["key"]], event["api"], f"outcomes.{event['key']}")
            assert len(event["ui_cells"]) == len(pages["outcomes"]["headers"])

        rule_page = pages["rule_shadow"]
        rule_response = client.get(rule_page["api_path"], headers=headers)
        assert rule_response.status_code == 200
        rule_payload = rule_response.json()
        fixture_rule_keys = [event["key"] for event in rule_page["events"]]
        assert rule_payload["total"] == len(fixture_rule_keys)
        assert [str(row["id"]) for row in rule_payload["rows"]] == fixture_rule_keys
        actual_rules = {str(row["id"]): row for row in rule_payload["rows"]}
        _assert_subset(rule_payload["summary"], rule_page["summary"], "rule_shadow.summary")
        for event in rule_page["events"]:
            _assert_subset(actual_rules[event["key"]], event["api"], f"rule_shadow.{event['key']}")
            assert len(event["ui_cells"]) == len(rule_page["headers"])
    finally:
        with Session(engine) as session:
            session.execute(delete(ServiceToken).where(ServiceToken.token_sha256 == token_hash(token)))
            session.commit()
        with Session(engine) as session:
            fixture_mod.cleanup_e2e_fixture(session)
        _cleanup_all(engine)
