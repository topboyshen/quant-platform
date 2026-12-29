"""Historical impact scans only read disposable PostgreSQL fixtures."""

import json
import subprocess
import sys
import tempfile

import pgserver
import pytest
from alembic import command
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session
from test_signal_data_quality import DAY, ENTRY, ONE, _batch

from qp import db, review_impact
from qp.cli import _alembic_cfg
from qp.models.chain import ChainAttempt, ChainOutcome
from qp.models.market import TradingDay
from qp.models.notify import Outbox
from qp.models.research import EtfScore, EtfScoreRun
from qp.models.signals import (
    DecisionOutcome,
    RotationShadowDay,
    RuleShadowOutcome,
    RuleShadowSignal,
    ShadowOutcome,
    ShadowSignal,
    TargetDecision,
)


@pytest.fixture(scope="module")
def impact_db():
    with tempfile.TemporaryDirectory() as tmp, pgserver.get_server(tmp, "delete"):
        engine = create_engine(f"postgresql+psycopg://postgres@/postgres?host={tmp}")
        try:
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(db, "get_engine", lambda: engine)
                command.upgrade(_alembic_cfg(), "head")
            yield engine
        finally:
            engine.dispose()


def test_old_combined_and_corrected_standalone(impact_db):
    with Session(impact_db) as session:
        scores = {}
        for horizon, eligible in ((5, 8), (20, 40)):
            run = EtfScoreRun(
                model_version=f"test-{horizon}", model_sha256="0" * 64, label_horizon=horizon, data_cutoff=DAY
            )
            session.add(run)
            session.flush()
            scores[str(horizon)] = dict(run_id=run.id, data_cutoff=str(DAY), eligible=eligible, total=40)
            session.add_all(EtfScore(run_id=run.id, code=str(i), eligible=i < eligible) for i in range(40))
        for i, value in enumerate((100, 98, 99)):
            day = DAY + (i - 2) * ONE
            session.add(TradingDay(origin="qp", date=day, is_open=True, source="test"))
            session.add(
                RotationShadowDay(
                    rule_version="qp-rotation.v1",
                    trade_date=day,
                    session_index=i,
                    nav=value,
                    benchmark_nav=value,
                    ew_nav=value,
                    cash=0,
                    invested=value,
                )
            )
        returns = dict.fromkeys(("nav_return", "benchmark_return", "ew_return"), -0.01)
        rotation = dict(rule_version="qp-rotation.v1", trade_date=str(DAY), **returns)
        legacy = dict(
            trade_date=str(DAY),
            scores=scores,
            rotation=rotation,
            data_quality={"note": "5d/20d 均为当日快照，40/40 可评分"},
        )
        corrected = dict(
            trade_date=str(DAY),
            scores=scores,
            rotation={**rotation, **{"daily_" + key: 99 / 98 - 1 for key in returns}},
        )
        for key, value, mode in (
            (f"daily-combined:{DAY}", json.dumps(dict(trade_date=str(DAY), etf_shadow=legacy)), "live"),
            (f"etf-shadow:{DAY}", json.dumps(corrected), "live"),
            (f"etf-shadow:{ENTRY}", "private missing body", "live"),
            (f"daily-combined:{ENTRY}", "private shadow body", "shadow"),
        ):
            session.add(
                Outbox(
                    channel="telegram",
                    recipient="private-recipient",
                    status="sent",
                    mode=mode,
                    dedup_key=key,
                    body=value,
                )
            )
        session.commit()
    command = [sys.executable, "-m", "qp.review_impact", "--start", str(DAY), "--end", str(ENTRY)]
    result = subprocess.check_output(command, text=True, env={"QP_REVIEW_DATABASE_URL": str(impact_db.url)})
    assert "private" not in result and "postgres" not in result and "body" not in result
    reports = json.loads(result)["live_sent_reports"]
    assert (reports["total"], reports["checked"], reports["affected"], reports["unverifiable"]) == (3, 2, 1, 1)
    assert reports["reasons"] == {"invalid_payload_or_key": 1}
    for key in returns:
        assert reports["issues"][key + "_legacy_cumulative_only"] == reports["issues"][key + "_opposite_direction"] == 1
    assert reports["issues"]["score_5_coverage_mismatch"] == 1
    assert reports["records"][0]["score_5"]["eligible"] == 8
    assert reports["records"][0]["previous_date"] == str(DAY - ONE)


def test_entry_conflicts_and_superseded_chain_rows(impact_db, monkeypatch):
    monkeypatch.setenv("QP_RECORD_CHAIN", "1")
    url = str(impact_db.url)
    monkeypatch.setenv("QP_REVIEW_DATABASE_URL", url)
    buy = dict(horizon_sessions=3, entry_date=ENTRY, entry_price=1, fill_status="filled")
    rejected = dict(
        horizon_sessions=1, entry_date=ENTRY, fill_status="unfilled", fill_reason="limit_up_no_executable_liquidity"
    )
    with Session(impact_db) as session:
        run = _batch(session)
        decision = session.scalar(select(TargetDecision).where(TargetDecision.run_id == run.run_id))
        attempt = session.scalar(select(ChainAttempt).where(ChainAttempt.run_id == run.run_id))
        shadow = ShadowSignal(decision_date=DAY, source_decision_id=decision.id, code="A", raw_trigger_count=1)
        rule = RuleShadowSignal(decision_date=DAY, rule_version="test", code="B", signal_type="test")
        pending = RuleShadowSignal(decision_date=DAY, rule_version="test", code="C", signal_type="test")
        session.add_all([shadow, rule, pending])
        session.flush()
        for record in (buy, rejected):
            session.add(DecisionOutcome(decision_id=decision.id, **record))
            session.add(ShadowOutcome(shadow_id=shadow.id, **record))
            session.add(RuleShadowOutcome(signal_id=rule.id, **record))
        session.add(RuleShadowOutcome(signal_id=pending.id, **buy))
        common = dict(
            decision_uid=attempt.decision_uid,
            source_attempt_id=attempt.attempt_id,
            source_kind="native",
            entry_date=ENTRY,
        )
        entered = dict(**common, execution_state="filled", result_state="matured", entry_fill=1)
        session.add(ChainOutcome(**entered, outcome_uid="bought", horizon_sessions=3, revision=2))
        session.add(
            ChainOutcome(
                **common,
                outcome_uid="rejected",
                horizon_sessions=1,
                revision=2,
                execution_state="unfilled",
                result_state="invalid",
                invalid_reason=rejected["fill_reason"],
            )
        )
        session.commit()
    report = review_impact.scan(url, DAY, DAY)
    for key in ("formal", "shadow", "rule_shadow", "current_chain"):
        assert report[key]["checked"] == report[key]["affected"] == 1
        assert report[key]["records"][0]["issues"] == ["entry_conflict"]
        assert report[key]["records"][0]["horizons"] == [1, 3]
    assert report["rule_shadow"]["reasons"] == {"single_horizon": 1}
    with Session(impact_db) as session:
        session.add(ChainOutcome(**entered, outcome_uid="corrected", horizon_sessions=1, revision=3))
        session.commit()
    corrected = review_impact.scan(url, DAY, DAY)
    assert corrected["current_chain"]["checked"] == 1
    assert corrected["current_chain"]["affected"] == 0
    assert corrected["formal"] == report["formal"]


def test_read_only_snapshot_and_explicit_cli(impact_db, monkeypatch, capsys):
    monkeypatch.delenv("QP_REVIEW_DATABASE_URL", raising=False)
    monkeypatch.setenv("QP_DATABASE_URL", "never-use-the-default")
    args = ["--date", str(DAY)]
    with pytest.raises(SystemExit):
        review_impact.main(args)
    with pytest.raises(SystemExit):
        review_impact.main(["--start", str(ENTRY), "--end", str(DAY)])
    monkeypatch.setenv("QP_REVIEW_DATABASE_URL", "unsupported://private-token@bad/db")
    assert review_impact.main(args) == 1
    assert "private-token" not in capsys.readouterr().err
    monkeypatch.setenv("QP_REVIEW_DATABASE_URL", str(impact_db.url))

    def prove(session, start, end):
        assert start == end == DAY
        assert session.scalar(text("SHOW transaction_read_only")) == "on"
        assert session.scalar(text("SHOW transaction_isolation")) == "repeatable read"
        return {"ok": True}

    monkeypatch.setattr(review_impact, "_scan", prove)
    assert review_impact.main(args) == 0
    assert json.loads(capsys.readouterr().out) == {"ok": True}
