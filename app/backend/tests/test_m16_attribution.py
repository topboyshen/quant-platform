"""M16 performance attribution: matured outcomes by eligibility, sector and signal type."""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy.orm import Session, sessionmaker

from qp.models.chain import ChainAttempt, ChainDecision, ChainEligibility, ChainOutcome
from qp.models.market import TradingDay
from qp.models.signals import EodRun, TargetDecision
from qp.signals import attribution, chain

DAY = dt.date(2027, 4, 1)
CST = dt.timezone(dt.timedelta(hours=8))


@pytest.fixture
def conn(engine):
    """Roll back the synthetic calendar and decisions even when helpers commit."""
    with engine.connect() as connection:
        transaction = connection.begin()
        yield connection
        transaction.rollback()


def _row(
    *,
    code: str = "510300",
    trade_date: dt.date = DAY,
    entry_date: dt.date | None = None,
    exit_date: dt.date | None = None,
    verdict: str = "eligible",
    reason_code: str = "eligible",
    sector: str = "宽基",
    origin: str = "native",
    signal_state: str = "triggered",
    risk_state: str = "allowed",
    result_state: str = "matured",
    execution_state: str = "filled",
    net_return: float | None = 0.01,
    excess_return: float | None = 0.005,
    benchmark_return: float | None = 0.002,
    signal_types: list[str] | None = None,
    signal_state_source: str = "chain",
    risk_state_source: str = "chain",
) -> dict:
    return {
        "code": code,
        "trade_date": trade_date,
        "entry_date": entry_date,
        "exit_date": exit_date,
        "verdict": verdict,
        "reason_code": reason_code,
        "sector": sector,
        "origin": origin,
        "signal_state": signal_state,
        "risk_state": risk_state,
        "result_state": result_state,
        "execution_state": execution_state,
        "net_return": net_return,
        "excess_return": excess_return,
        "benchmark_return": benchmark_return,
        "signal_types": signal_types or ["unknown"],
        "signal_state_source": signal_state_source,
        "risk_state_source": risk_state_source,
    }


def _calendar(engine, start: dt.date, days: int = 40) -> None:
    with Session(engine) as session:
        for i in range(days):
            session.merge(TradingDay(origin="qp", date=start + dt.timedelta(days=i), is_open=True, source="test"))
        session.commit()


def _decision(
    code: str,
    state: str,
    *,
    trigger: int,
    risk: str = "allowed",
    sector: str = "测试",
    raw_signals: list[dict] | None = None,
) -> dict:
    return {
        "code": code,
        "name": code,
        "sector": sector,
        "data_status": "ok",
        "decision_state": state,
        "risk_action": risk,
        "risk_level": "ok",
        "reason_code": "r",
        "reference_close": 1.0,
        "raw_trigger_count": trigger,
        "raw_signals": raw_signals or [],
        "validation_split": "live_oos",
    }


def _seed(engine, monkeypatch, day: dt.date = DAY) -> dict:
    monkeypatch.setenv("QP_RECORD_CHAIN", "1")
    _calendar(engine, day)
    decisions = [
        _decision(
            "510300",
            "allowed",
            trigger=1,
            sector="宽基",
            raw_signals=[{"signal_type": "weekly_macd_golden_cross"}],
        ),
        _decision("510500", "no_trigger", trigger=0, sector="宽基"),
        _decision("159915", "blocked", trigger=1, risk="blocked", sector="成长"),
    ]
    with Session(engine) as session:
        run = EodRun(
            decision_date=day,
            attempt_no=1,
            status="success",
            decision_outcome="emitted",
            target_count=3,
            evaluated_count=3,
            failed_count=0,
            signal_count=1,
            allowed_signal_count=1,
            blocked_signal_count=1,
            reason_codes=[],
        )
        run.started_at = dt.datetime.combine(day, dt.time(15, 30), tzinfo=CST)
        run.finished_at = run.started_at + dt.timedelta(minutes=3)
        session.add(run)
        session.commit()
        run_id = run.run_id
        for row in decisions:
            session.add(
                TargetDecision(
                    run_id=run_id,
                    decision_date=day,
                    code=row["code"],
                    name=row["name"],
                    sector=row["sector"],
                    data_status=row["data_status"],
                    decision_state=row["decision_state"],
                    risk_action=row["risk_action"],
                    risk_level=row["risk_level"],
                    reason_code=row["reason_code"],
                    reference_close=row["reference_close"],
                    raw_trigger_count=row["raw_trigger_count"],
                    raw_signals=row["raw_signals"],
                    validation_split=row["validation_split"],
                )
            )
        session.commit()
        run = session.get(EodRun, run_id)
        out = chain.register_run(session, run=run, decisions=decisions, run_status="success", source="timer")
        assert out["enabled"] is True and out["outcomes"] == 5
        uid = chain.decision_uid_for(session, day, "510300")
        assert uid is not None
        expected = chain.expected_maturity(session, uid, 20)
        assert expected is not None
        assert chain.append_outcome_revision(
            session,
            decision_uid=uid,
            horizon=20,
            row={
                "fill_status": "filled",
                "entry_date": day + dt.timedelta(days=1),
                "exit_date": expected,
                "entry_price": 1.0,
                "exit_price": 1.05,
                "benchmark_return": 0.02,
                "gross_return": 0.05,
                "net_return": 0.04,
                "excess_return": 0.02,
                "fill_reason": "next_session_open",
            },
            expected=expected,
            as_of=expected,
        )
        session.commit()
        return {"run_id": run_id, "batch_key": out["batch_key"], "universe_version": out["universe_version"]}


def test_stats_include_only_matured_filled_rows():
    rows = [
        _row(net_return=0.10),
        _row(result_state="pending_maturity", execution_state="unverified", net_return=None),
        _row(result_state="invalid", execution_state="unfilled", net_return=None),
        _row(result_state="matured", execution_state="filled", net_return=-0.02, excess_return=-0.01),
    ]
    data = attribution.build_report(rows, horizon=20, group_by=["eligibility"], as_of=DAY)
    assert data["overall"]["n"] == 2
    assert data["overall"]["win_rate"] == pytest.approx(0.5)
    assert data["overall"]["avg_net_return"] == pytest.approx(0.04)
    assert data["sample"]["matured_filled"] == 2
    assert data["sample"]["eligible_matured"] == 2


def test_group_by_sector_and_signal_type_marks_overlap():
    rows = [
        _row(sector="宽基", signal_types=["weekly_macd_golden_cross"]),
        _row(sector="宽基", signal_types=["weekly_macd_golden_cross", "volume_breakout_ma60"]),
        _row(sector="成长", signal_types=["volume_breakout_ma60"]),
    ]
    data = attribution.build_report(rows, horizon=20, group_by=["sector", "signal_type"], as_of=DAY)
    sectors = {item["bucket"]: item for item in data["groups"]["sector"]}
    assert sectors["宽基"]["n"] == 2
    assert sectors["成长"]["n"] == 1
    signals = {item["bucket"]: item for item in data["groups"]["signal_type"]}
    assert signals["weekly_macd_golden_cross"]["n"] == 2
    assert signals["volume_breakout_ma60"]["n"] == 2
    assert data["overlap"]["signal_type"] is True


@pytest.mark.parametrize("count", [1, 29, 30])
def test_observed_groups_report_losses_without_any_sample_grade(count):
    report = attribution.build_report([_row(net_return=-0.01) for _ in range(count)], horizon=20, as_of=DAY)
    assert "threshold" not in report
    assert report["overall"]["sample_status"] == "observed"
    assert report["overall"]["avg_net_return"] == pytest.approx(-0.01)
    assert report["overall"]["win_rate"] == 0
    assert report["significance"]["overall"]["min_samples"] == 30
    assert report["significance"]["overall"]["min_clusters"] == 5
    assert "样本达标" not in attribution.markdown(report)


def test_baseline_remains_separate_from_observed_returns():
    baseline = attribution.build_report(
        [_row(verdict="excluded", reason_code="no_trigger", net_return=0.01) for _ in range(5)],
        horizon=20,
        as_of=DAY,
    )
    assert baseline["overall"]["sample_status"] == "baseline_only"


def test_return_roles_are_split_into_separate_blocks():
    rows = [
        _row(code="510300", net_return=0.01),
        _row(
            code="510500",
            verdict="excluded",
            reason_code="no_trigger",
            signal_state="not_triggered",
            net_return=-0.02,
        ),
        _row(
            code="159915",
            verdict="excluded",
            reason_code="risk_blocked",
            signal_state="triggered",
            risk_state="blocked",
            net_return=-0.03,
        ),
        _row(
            code="512000",
            verdict="excluded",
            reason_code="other",
            signal_state="triggered",
            risk_state="allowed",
            net_return=0.0,
        ),
    ]
    data = attribution.build_report(rows, horizon=20, as_of=DAY)
    assert data["overall"]["n"] == 4
    assert data["baseline"]["n"] == 1
    assert data["counterfactual"]["n"] == 1
    assert data["executable"]["n"] == 1
    assert data["unclassified"]["n"] == 1
    assert data["sample"]["baseline_matured"] == 1
    assert data["sample"]["counterfactual_matured"] == 1
    assert data["sample"]["executable_matured"] == 1
    assert data["sample"]["unclassified_matured"] == 1


def test_stale_outcome_data_is_warned():
    as_of = DAY + dt.timedelta(days=40)
    rows = [
        _row(
            trade_date=DAY,
            entry_date=DAY + dt.timedelta(days=1),
            exit_date=DAY + dt.timedelta(days=20),
        ),
        _row(
            trade_date=as_of - dt.timedelta(days=1),
            result_state=None,
            net_return=None,
            excess_return=None,
            benchmark_return=None,
        ),
    ]
    data = attribution.build_report(rows, horizon=20, group_by=["eligibility"], as_of=as_of)
    assert data["freshness"]["status"] == "stale"
    assert data["freshness"]["data_through"] == (DAY + dt.timedelta(days=20)).isoformat()
    assert data["freshness"]["stale_days"] == 20
    assert data["freshness"]["latest_decision_date"] == (as_of - dt.timedelta(days=1)).isoformat()
    assert data["freshness"]["latest_entry_date"] == (DAY + dt.timedelta(days=1)).isoformat()
    assert data["freshness"]["decisions_after_last_outcome"] == 1
    assert "outcome_stale" in {warning["code"] for warning in data["warnings"]}


@pytest.mark.parametrize(
    ("df", "expected"),
    [
        (0, None),
        (1, 12.706),
        (30, 2.042),
        (31, 2.042),
        (39, 2.042),
        (40, 2.021),
        (41, 2.021),
        (59, 2.021),
        (60, 2.000),
        (61, 2.000),
        (119, 2.000),
        (120, 1.980),
        (121, 1.960),
    ],
)
def test_t_critical_uses_conservative_table_row(df, expected):
    assert attribution._t_critical(df) == expected


def test_report_warns_when_32_entry_day_interval_crosses_zero():
    rows = []
    for offset, value in enumerate([0.001] * 31 + [0.032]):
        entry = dt.date(2027, 1, 4) + dt.timedelta(days=offset)
        rows.append(
            _row(
                trade_date=entry - dt.timedelta(days=1),
                entry_date=entry,
                exit_date=entry + dt.timedelta(days=20),
                net_return=value,
                excess_return=value,
                benchmark_return=0.0,
                signal_types=["trend"],
            )
        )

    report = attribution.build_report(rows, horizon=20, as_of=dt.date(2027, 2, 25))
    for name in ("executable", "eligible"):
        block = report["significance"][name]
        assert block["clusters"] == 32
        for metric in ("net", "excess"):
            interval = block[metric]
            assert interval["ci_low"] == pytest.approx(-9.4375e-06)
            assert interval["ci_high"] == pytest.approx(0.0039469375)
            assert interval["crosses_zero"] is True
        assert "crosses_zero" not in block
        assert block["net_crosses_zero"] is True
        assert block["excess_crosses_zero"] is True
    assert [warning["code"] for warning in report["warnings"]] == [
        "executable_ci_crosses_zero",
        "executable_net_ci_crosses_zero",
        "eligible_ci_crosses_zero",
        "eligible_net_ci_crosses_zero",
    ]


def test_significance_uses_entry_date_clusters():
    days = [dt.date(2026, 11, 2), dt.date(2026, 11, 3), dt.date(2026, 11, 4)]
    values = [(0.01, 0.01), (0.03, 0.03), (-0.01, -0.01), (0.01, 0.01), (0.02, 0.02), (0.02, 0.02)]
    rows = [
        _row(entry_date=days[index // 2], net_return=net, excess_return=excess)
        for index, (net, excess) in enumerate(values)
    ]
    data = attribution.build_report(rows, horizon=20, as_of=DAY)
    significance = data["significance"]["overall"]
    assert significance["n"] == 6
    assert significance["clusters"] == 3
    assert significance["insufficient"] is True
    excess = significance["excess"]
    assert excess["ci_low"] is not None and excess["ci_high"] is not None
    assert excess["ci_low"] < excess["avg"] < excess["ci_high"]
    assert excess["crosses_zero"] is True


def test_significance_needs_more_than_one_cluster():
    rows = [_row(entry_date=DAY, net_return=0.01, excess_return=0.01) for _ in range(5)]
    data = attribution.build_report(rows, horizon=20, as_of=DAY)
    significance = data["significance"]["overall"]
    assert significance["clusters"] == 1
    assert significance["net"]["ci_low"] is None
    assert significance["excess"]["ci_low"] is None
    assert significance["insufficient"] is True


def test_fresh_outcome_data_has_no_stale_warning():
    as_of = DAY + dt.timedelta(days=5)
    rows = [
        _row(
            trade_date=DAY,
            entry_date=DAY + dt.timedelta(days=1),
            exit_date=DAY + dt.timedelta(days=4),
        )
    ]
    data = attribution.build_report(rows, horizon=20, group_by=["eligibility"], as_of=as_of)
    assert data["freshness"]["status"] == "fresh"
    assert data["freshness"]["data_through"] == (DAY + dt.timedelta(days=4)).isoformat()
    assert data["freshness"]["stale_days"] == 1
    assert "outcome_stale" not in {warning["code"] for warning in data["warnings"]}


def test_unknown_signal_type_is_reported_not_inferred():
    data = attribution.build_report([_row(signal_types=["unknown"])], horizon=20, as_of=DAY)
    assert data["sample"]["signal_type_unknown"] == 1
    assert data["sample"]["signal_type_known"] == 0
    assert {warning["code"] for warning in data["warnings"]} >= {"signal_type_detail_missing"}


def test_legacy_state_fallback_is_counted_and_warned():
    data = attribution.build_report(
        [
            _row(
                origin="migrated_v1",
                signal_state_source="legacy_target_decision",
                risk_state_source="legacy_target_decision",
            )
        ],
        horizon=20,
        as_of=DAY,
    )
    assert data["sample"]["state_fallback_legacy"] == 1
    assert data["sample"]["signal_state_legacy"] == 1
    assert "state_fallback_legacy" in {warning["code"] for warning in data["warnings"]}


def test_invalid_horizon_and_group_by_are_rejected():
    with pytest.raises(ValueError):
        attribution.build_report([], horizon=2)
    with pytest.raises(ValueError):
        attribution.build_report([], horizon=20, group_by=["unknown_dimension"])


def test_markdown_renders_group_table():
    data = attribution.build_report([_row(sector="宽基")], horizon=20, group_by=["sector"], as_of=DAY)
    rendered = attribution.markdown(data)
    assert "信号链绩效归因（20 日）" in rendered
    assert "| 宽基 | 1 |" in rendered


def test_attribution_cli_is_registered():
    from qp.cli import main

    with pytest.raises(SystemExit) as out:
        main(["chain", "attribution", "--help"])
    assert out.value.code == 0


def test_report_uses_latest_revision_and_chain_joins(conn, monkeypatch):
    _seed(conn, monkeypatch)
    with Session(conn) as session:
        data = attribution.report(session, horizon=20, start=DAY, end=DAY)
    sample = data["sample"]
    assert (sample["decisions"], sample["triggered"], sample["matured_filled"]) == (3, 2, 1)
    assert (sample["eligible_matured"], sample["native_matured"], sample["legacy_matured"]) == (1, 1, 0)
    assert (sample["signal_type_known"], sample["signal_type_unknown"]) == (1, 0)
    assert sample["state_fallback_legacy"] == 0
    assert data["overall"]["n"] == 1
    assert data["overall"]["avg_net_return"] == pytest.approx(0.04)
    assert data["eligible"]["avg_net_return"] == pytest.approx(0.04)
    sectors = {item["bucket"]: item for item in data["groups"]["sector"]}
    assert sectors["宽基"]["n"] == 1
    assert data["groups"]["signal_type"][0]["bucket"] == "weekly_macd_golden_cross"
    assert data["eligible"]["sample_status"] == "observed"

    with Session(conn) as session:
        uid = chain.decision_uid_for(session, DAY, "510300")
        expected = chain.expected_maturity(session, uid, 20)
        assert chain.append_outcome_revision(
            session,
            decision_uid=uid,
            horizon=20,
            row={
                "fill_status": "filled",
                "entry_date": DAY + dt.timedelta(days=1),
                "exit_date": expected,
                "entry_price": 1.0,
                "exit_price": 1.09,
                "benchmark_return": 0.02,
                "gross_return": 0.09,
                "net_return": 0.09,
                "excess_return": 0.07,
                "fill_reason": "next_session_open",
            },
            expected=expected,
            as_of=expected,
        )
        session.commit()
    with Session(conn) as session:
        updated = attribution.report(session, horizon=20, start=DAY, end=DAY)
    assert updated["overall"]["n"] == 1
    assert updated["overall"]["avg_net_return"] == pytest.approx(0.09)


def _add_legacy(engine, seed: dict, day: dt.date) -> None:
    now = dt.datetime.combine(day, dt.time(16, 0), tzinfo=CST)
    uid = "qd_" + "a" * 32
    attempt_id = "att_" + "b" * 32
    with Session(engine) as session:
        session.add(
            ChainDecision(
                decision_uid=uid,
                trade_date=day,
                code="512000",
                name="券商ETF",
                batch_key=seed["batch_key"],
                rule_version=chain.RULE_VERSION,
                universe_version=seed["universe_version"],
                origin="migrated_v1",
                attribution_status="confirmed",
                input_evidence_ref="test",
                input_evidence_sha256="0" * 64,
                imported_at=now,
            )
        )
        session.flush()
        session.add(
            ChainAttempt(
                attempt_id=attempt_id,
                decision_uid=uid,
                run_id=seed["run_id"],
                started_at=now,
                completed_at=now,
                engine_version=chain.ENGINE_VERSION,
            )
        )
        session.flush()
        session.add(
            ChainEligibility(
                eligibility_id="el_" + "c" * 32,
                decision_uid=uid,
                policy_version=chain.ELIGIBILITY_POLICY,
                verdict="excluded",
                reason_code="run_incomplete",
                reason_detail={"run_id": seed["run_id"]},
                evidence_refs=[],
                rule_version=chain.RULE_VERSION,
                universe_version=seed["universe_version"],
                evaluated_at=now,
                evaluation_seq=1,
            )
        )
        session.add(
            ChainOutcome(
                outcome_uid="oc_" + "d" * 32,
                decision_uid=uid,
                source_attempt_id=None,
                horizon_sessions=20,
                revision=1,
                execution_state="filled",
                result_state="matured",
                net_return=0.03,
                excess_return=0.01,
                benchmark_return=0.02,
                source_kind="migrated_v1",
            )
        )
        session.add(
            TargetDecision(
                run_id=seed["run_id"],
                decision_date=day,
                code="512000",
                name="券商ETF",
                sector="行业",
                data_status="ok",
                decision_state="allowed",
                risk_action="allowed",
                risk_level="ok",
                reason_code="signal_allowed",
                reference_close=1.0,
                raw_trigger_count=1,
                raw_signals=[{"signal_type": "volume_breakout_ma60"}],
                validation_split="live_oos",
            )
        )
        session.commit()


def test_legacy_rows_fall_back_to_target_decision_state(conn, monkeypatch):
    seed = _seed(conn, monkeypatch, DAY + dt.timedelta(days=2))
    day = DAY + dt.timedelta(days=2)
    _add_legacy(conn, seed, day)
    with Session(conn) as session:
        data = attribution.report(session, horizon=20, start=day, end=day)
    assert data["sample"]["matured_filled"] == 2
    assert data["sample"]["state_fallback_legacy"] == 1
    assert data["sample"]["signal_state_legacy"] == 1
    assert {item["bucket"] for item in data["groups"]["signal_type"]} == {
        "weekly_macd_golden_cross",
        "volume_breakout_ma60",
    }
    assert "state_fallback_legacy" in {warning["code"] for warning in data["warnings"]}


def test_attribution_api_is_read_only_view(conn, client, monkeypatch):
    from qp.api import main

    # A rejected request rolls back its own savepoint, leaving fixture rows visible.
    factory = sessionmaker(bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint")
    monkeypatch.setattr(main, "session_factory", lambda: factory)
    api_day = DAY + dt.timedelta(days=1)
    _seed(conn, monkeypatch, api_day)
    import uuid

    from qp.auth.sessions import create_service_token

    with Session(conn) as session:
        token = create_service_token(session, f"m16-attribution-{uuid.uuid4().hex[:8]}", ["signals:read"])
        session.commit()
    response = client.get(
        "/api/signals/chain/attribution",
        params={"horizon": 20, "start": api_day.isoformat(), "end": api_day.isoformat()},
        headers={"authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["horizon"] == 20
    assert body["sample"]["matured_filled"] == 1
    assert body["groups"]["eligibility"][0]["bucket"] == "eligible"

    bad = client.get(
        "/api/signals/chain/attribution?group_by=not_a_dimension",
        headers={"authorization": f"Bearer {token}"},
    )
    assert bad.status_code == 400


def test_live_evaluation_and_closed_baseline_have_independent_clocks():
    today = DAY + dt.timedelta(days=50)
    historical = _row(origin="migrated_v1", signal_state="not_triggered", reason_code="no_trigger", exit_date=DAY)
    pending = _row(
        trade_date=today - dt.timedelta(days=3),
        result_state="pending_maturity",
        execution_state="pending",
        net_return=None,
    ) | {"last_evaluation": today, "first_pending": today + dt.timedelta(days=1)}
    data = attribution.build_report([historical, pending], as_of=today)
    clock = data["freshness"]
    assert clock["latest_allowed_evaluation_date"] == today.isoformat()
    assert clock["latest_matured_exit_date"] == DAY.isoformat()
    assert clock["latest_evaluation_date"] is None
    assert clock["baseline_collection"] == "stopped"
    assert clock["stale_days"] == 0 and clock["status"] == "fresh"
    assert data["sample"]["native_matured"] == 0 and data["baseline"]["n"] == 1
    assert "outcome_stale" not in {w["code"] for w in data["warnings"]}
    text = attribution.markdown(data)
    assert f"最新评估日 {today}" in text and f"T+20 成熟样本截止日 {DAY}" in text and "基线不再采集" in text


@pytest.mark.parametrize(
    "mask",
    [
        {"origin": "migrated_v1"},
        {"batch_source": "manual"},
        {"risk_state": "blocked"},
        {"signal_state": "not_triggered"},
        {"decision_state": "no_trigger"},
        {"verdict": "excluded"},
        {"last_evaluation": DAY + dt.timedelta(days=40)},
    ],
)
def test_false_freshness_cannot_hide_overdue_allowed_decisions(mask):
    today = DAY + dt.timedelta(days=30)
    overdue = _row(result_state="pending_maturity", execution_state="pending", net_return=None) | {
        "last_evaluation": DAY,
        "first_pending": DAY + dt.timedelta(days=5),
    }
    other = _row(exit_date=today) | {"last_evaluation": today} | mask
    data = attribution.build_report([overdue, other], as_of=today)
    assert data["freshness"]["status"] == "stale"
    assert data["freshness"]["latest_allowed_evaluation_date"] == DAY.isoformat()
    assert "outcome_stale" in {w["code"] for w in data["warnings"]}


def test_no_new_work_does_not_make_closed_or_unexpired_samples_stale():
    today = DAY + dt.timedelta(days=40)
    legacy = _row(origin="migrated_v1", exit_date=DAY)
    waiting = _row(result_state="pending_maturity", execution_state="pending", net_return=None) | {
        "last_evaluation": DAY,
        "first_pending": today + dt.timedelta(days=1),
    }
    for rows, status in [([legacy], "empty"), ([legacy, waiting], "idle")]:
        result = attribution.build_report(rows, as_of=today, horizon=5)
        assert result["freshness"]["status"] == status
        assert "outcome_stale" not in {w["code"] for w in result["warnings"]}
        assert f"T+5 成熟样本截止日 {DAY}" in attribution.freshness_text(result["freshness"])
