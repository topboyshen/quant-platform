"""M10 record chain: schema, identity, dual-write and the outcome queue."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from qp.market.kline import DailyBar, KlineResult
from qp.models.chain import (
    ChainAttempt,
    ChainBatch,
    ChainDecision,
    ChainEligibility,
    ChainEvidenceLink,
    ChainImportRegister,
    ChainOutcome,
    ChainPolicy,
    ChainState,
)
from qp.models.market import TradingDay
from qp.models.signals import DecisionOutcome, EodRun, TargetDecision, TrendSignal
from qp.signals import chain, chain_import
from qp.signals.outcomes import OutcomeSettings, evaluate_pending, reconcile_recorded
from qp.signals.return_convention import RETURN_CONVENTION_VERSION

TABLES = {
    "chain_policy",
    "chain_universe",
    "chain_universe_member",
    "chain_batch",
    "chain_decision",
    "chain_attempt",
    "chain_state",
    "chain_outcome",
    "chain_eligibility",
    "chain_snapshot",
    "chain_snapshot_supersede",
    "chain_snapshot_item",
    "chain_evidence_link",
    "chain_import_register",
}
VIEWS = {
    "chain_decision_canonical_attempt",
    "chain_decision_current_state",
    "chain_decision_current_outcome",
    "chain_decision_current_eligibility",
}
DAY = dt.date(2026, 11, 10)
CST = dt.timezone(dt.timedelta(hours=8))
SNAPSHOT_AT = dt.datetime.combine(DAY, dt.time(15, 55), tzinfo=CST)


def _names(engine, kind: str) -> set[str]:
    with engine.connect() as conn:
        return {
            r[0]
            for r in conn.execute(
                text(
                    "select table_name from information_schema.tables "
                    f"where table_schema='signals' and table_type='{kind}' and table_name like 'chain_%'"
                )
            )
        }


def test_chain_tables_and_views_exist(engine):
    assert _names(engine, "BASE TABLE") == TABLES
    assert _names(engine, "VIEW") == VIEWS


def test_chain_rows_are_append_only(engine):
    now = dt.datetime.now(dt.UTC)
    with engine.connect() as conn:
        trans = conn.begin()
        conn.execute(
            text(
                "insert into signals.chain_evidence_link "
                "(link_id, owner_kind, owner_id, sidecar_kind, sidecar_path, db_state, sidecar_state,"
                " checked_at, created_at) values "
                "(:id, 'decision', 'qd_probe', 'outcome_input', '/tmp/probe', 'present', 'pending',"
                " :now, :now)"
            ),
            {"id": "ev_" + "0" * 32, "now": now},
        )
        with pytest.raises(DBAPIError):
            conn.execute(text("update signals.chain_evidence_link set db_state='missing'"))
        trans.rollback()


def _calendar(engine, start: dt.date, days: int = 40) -> None:
    with Session(engine) as session:
        for i in range(days):
            day = start + dt.timedelta(days=i)
            session.merge(TradingDay(origin="qp", date=day, is_open=True, source="test"))
        session.commit()


def _run(
    engine,
    *,
    attempt_no: int = 1,
    status: str = "success",
    started: dt.datetime | None = None,
    clean: bool = True,
    finished: bool = True,
) -> int:
    with Session(engine) as session:
        if clean:
            session.execute(EodRun.__table__.delete().where(EodRun.decision_date == DAY))
        run = EodRun(
            decision_date=DAY,
            attempt_no=attempt_no,
            status=status,
            decision_outcome="emitted",
            target_count=3,
            evaluated_count=3,
            failed_count=0,
            signal_count=1,
            allowed_signal_count=1,
            blocked_signal_count=1,
            reason_codes=[],
        )
        run.started_at = started or dt.datetime.combine(DAY, dt.time(15, 30), tzinfo=CST)
        if finished:
            run.finished_at = run.started_at + dt.timedelta(minutes=3)
        session.add(run)
        session.commit()
        return run.run_id


def _row(
    code: str, state: str, *, data: str = "ok", trigger: int = 0, risk: str = "allowed", split: str = "live_oos"
) -> dict:
    return {
        "code": code,
        "name": code,
        "sector": "test",
        "data_status": data,
        "decision_state": state,
        "risk_action": risk,
        "risk_level": "ok",
        "reason_code": "r",
        "reference_close": 1.0,
        "raw_trigger_count": trigger,
        "raw_signals": [],
        "validation_split": split,
    }


def _decisions() -> list[dict]:
    return [
        _row("510300", "allowed", trigger=1),
        _row("510500", "no_trigger"),
        _row("159915", "blocked", trigger=1, risk="blocked"),
    ]


def _insert_targets(engine, run_id: int, *, close_override: dict[str, float] | None = None) -> None:
    with Session(engine) as session:
        session.execute(TargetDecision.__table__.delete().where(TargetDecision.decision_date == DAY))
        for row in _decisions():
            session.add(
                TargetDecision(
                    run_id=run_id,
                    decision_date=DAY,
                    code=row["code"],
                    name=row["name"],
                    sector=row["sector"],
                    data_status=row["data_status"],
                    decision_state=row["decision_state"],
                    risk_action=row["risk_action"],
                    risk_level=row["risk_level"],
                    reason_code=row["reason_code"],
                    reference_close=(close_override or {}).get(row["code"], row["reference_close"]),
                    raw_trigger_count=row["raw_trigger_count"],
                    raw_signals=row["raw_signals"],
                    validation_split=row["validation_split"],
                )
            )
        session.commit()


def _cleanup(engine) -> None:
    with Session(engine) as session:
        from qp.models.chain import (
            ChainBatch,
            ChainPolicy,
            ChainSnapshot,
            ChainSnapshotItem,
            ChainUniverse,
            ChainUniverseMember,
        )

        for model in (
            ChainEvidenceLink,
            ChainSnapshotItem,
            ChainSnapshot,
            ChainImportRegister,
            ChainOutcome,
            ChainState,
            ChainEligibility,
            ChainAttempt,
            ChainDecision,
            ChainBatch,
            ChainUniverseMember,
            ChainUniverse,
            ChainPolicy,
        ):
            session.execute(text(f"ALTER TABLE signals.{model.__tablename__} DISABLE TRIGGER USER"))
            session.execute(model.__table__.delete())
            session.execute(text(f"ALTER TABLE signals.{model.__tablename__} ENABLE TRIGGER USER"))
        session.commit()


@pytest.fixture()
def chain_on(monkeypatch):
    monkeypatch.setenv("QP_RECORD_CHAIN", "1")
    return True


def test_register_run_materialises_only_allowed(engine, chain_on):
    _cleanup(engine)
    _calendar(engine, DAY)
    run_id = _run(engine)
    try:
        with Session(engine) as session:
            run = session.get(EodRun, run_id)
            out = chain.register_run(session, run=run, decisions=_decisions(), run_status="success", source="timer")
            session.commit()
        assert out["enabled"] and out["decisions"] == 3 and out["attempts"] == 3
        assert out["states"] == 9 and out["eligible"] == 1 and out["outcomes"] == 5
        with Session(engine) as session:
            assert session.scalar(select(func.count()).select_from(ChainDecision)) == 3
            verdicts = dict(session.execute(select(ChainEligibility.decision_uid, ChainEligibility.reason_code)).all())
            assert sorted(verdicts.values()) == ["eligible", "no_trigger", "risk_blocked"]
            allowed_uid = session.scalar(
                select(ChainEligibility.decision_uid).where(ChainEligibility.reason_code == "eligible")
            )
            outcomes = list(
                session.scalars(
                    select(ChainOutcome)
                    .where(ChainOutcome.decision_uid == allowed_uid)
                    .order_by(ChainOutcome.horizon_sessions)
                )
            )
            assert [o.horizon_sessions for o in outcomes] == [1, 3, 5, 10, 20]
            assert all(o.result_state == "pending_maturity" and o.execution_state == "unverified" for o in outcomes)
            assert all(o.expected_maturity_date > DAY for o in outcomes)
            assert session.scalar(select(func.count()).select_from(ChainOutcome)) == 5
    finally:
        _cleanup(engine)


def test_reconcile_recorded_requires_the_record_chain(engine):
    with Session(engine) as session:
        out = reconcile_recorded(session, as_of=DAY)
    assert out["skipped"] == "record_chain_disabled" and out["revised"] == 0


class _BarSource:
    def __init__(self, bars: list[DailyBar]) -> None:
        self.bars = bars

    def get(self, code: str) -> KlineResult:
        return KlineResult(bars=list(self.bars), source="test")


def test_reconcile_recorded_appends_a_calendar_correction(engine, chain_on):
    """A shifted legacy row is corrected by an append-only chain revision, not an update."""
    _cleanup(engine)
    _calendar(engine, DAY, 40)
    run_id = _run(engine)
    _insert_targets(engine, run_id)
    decision_id: int | None = None
    try:
        with Session(engine) as session:
            chain.register_run(session, run=session.get(EodRun, run_id), decisions=_decisions(), run_status="success")
            session.commit()
        with Session(engine) as session:
            decision = session.scalar(
                select(TargetDecision).where(TargetDecision.decision_date == DAY, TargetDecision.code == "510300")
            )
            decision_id = decision.id
            uid = session.scalar(
                select(ChainDecision.decision_uid).where(
                    ChainDecision.trade_date == DAY, ChainDecision.code == "510300"
                )
            )
            session.add(
                DecisionOutcome(
                    decision_id=decision_id,
                    horizon_sessions=3,
                    entry_date=DAY + dt.timedelta(days=2),
                    exit_date=DAY + dt.timedelta(days=4),
                    entry_price=1.0,
                    exit_price=1.0,
                    gross_return=0.0,
                    net_return=0.0,
                    benchmark_return=0.0,
                    excess_return=0.0,
                    fill_status="filled",
                    fill_reason="next_session_open",
                    return_convention=RETURN_CONVENTION_VERSION,
                    details={"return_convention": RETURN_CONVENTION_VERSION},
                )
            )
            session.commit()
        bars = [DailyBar(DAY, open=1.0, high=1.0, low=1.0, close=1.0, volume=1.0)]
        bars.extend(
            DailyBar(DAY + dt.timedelta(days=i), open=1.0, high=1.5, low=0.5, close=1.0 + i * 0.01, volume=1.0)
            for i in range(1, 25)
        )
        fetcher = _BarSource(bars)
        with Session(engine) as session:
            preview = reconcile_recorded(
                session, as_of=DAY + dt.timedelta(days=25), fetcher=fetcher, decision_date=DAY, dry_run=True
            )
            session.commit()
            preview_revisions = session.scalar(
                select(func.count())
                .select_from(ChainOutcome)
                .where(ChainOutcome.decision_uid == uid, ChainOutcome.horizon_sessions == 3)
            )
        assert preview["dry_run"] is True and preview["would_revise"] == 1 and preview["revised"] == 0
        assert preview_revisions == 1
        with Session(engine) as session:
            first = reconcile_recorded(session, as_of=DAY + dt.timedelta(days=25), fetcher=fetcher, decision_date=DAY)
            session.commit()
        assert first["ok"] is True and first["affected"] >= 1 and first["revised"] == 1
        with Session(engine) as session:
            revisions = list(
                session.scalars(
                    select(ChainOutcome)
                    .where(ChainOutcome.decision_uid == uid, ChainOutcome.horizon_sessions == 3)
                    .order_by(ChainOutcome.revision)
                )
            )
            stored = session.scalar(
                select(DecisionOutcome).where(
                    DecisionOutcome.decision_id == decision_id, DecisionOutcome.horizon_sessions == 3
                )
            )
        assert [row.revision for row in revisions] == [1, 2]
        latest = revisions[-1]
        assert (latest.entry_date, latest.exit_date) == (DAY + dt.timedelta(days=1), DAY + dt.timedelta(days=3))
        assert latest.execution_state == "filled"
        assert stored.entry_date == DAY + dt.timedelta(days=2)
        with Session(engine) as session:
            second = reconcile_recorded(session, as_of=DAY + dt.timedelta(days=25), fetcher=fetcher, decision_date=DAY)
            session.commit()
            count = session.scalar(
                select(func.count())
                .select_from(ChainOutcome)
                .where(ChainOutcome.decision_uid == uid, ChainOutcome.horizon_sessions == 3)
            )
        assert second["revised"] == 0 and count == 2
    finally:
        if decision_id is not None:
            with Session(engine) as session:
                session.execute(DecisionOutcome.__table__.delete().where(DecisionOutcome.decision_id == decision_id))
                session.commit()
        _cleanup(engine)


def test_reconcile_recorded_requires_matching_decision_close_to_clear_price_basis_conflict(engine, chain_on):
    _cleanup(engine)
    maturity = DAY + dt.timedelta(days=1)
    _calendar(engine, DAY, 2)
    run_id = _run(engine)
    _insert_targets(engine, run_id)
    settings = OutcomeSettings(benchmark_code="benchmark")
    matching_day = DailyBar(DAY, open=1.0, high=1.03, low=0.99, close=1.00004, volume=1.0)
    conflicting_day = DailyBar(DAY, open=1.0, high=1.12, low=0.99, close=1.10, volume=1.0)
    invalid_day = DailyBar(DAY, open=1.0, high=0.99, low=0.98, close=1.0, volume=1.0)
    maturity_bar = DailyBar(maturity, open=1.0, high=1.04, low=0.99, close=1.02, volume=1.0)

    class Prices:
        def __init__(self) -> None:
            self.symbol_bars = [matching_day, maturity_bar]

        def get(self, code: str) -> KlineResult:
            return KlineResult(bars=self.symbol_bars if code == "510300" else [maturity_bar], source="test")

    prices = Prices()
    inputs = dict(as_of=maturity, decision_date=DAY, fetcher=prices, settings=settings)
    try:
        with Session(engine) as session:
            chain.register_run(session, run=session.get(EodRun, run_id), decisions=_decisions(), run_status="success")
            assert evaluate_pending(session, **inputs)["inserted"] == 1
            uid = chain.decision_uid_for(session, DAY, "510300")
            history = (
                select(ChainOutcome)
                .where(ChainOutcome.decision_uid == uid, ChainOutcome.horizon_sessions == 1)
                .order_by(ChainOutcome.revision)
            )
            original = session.scalars(history).all()[-1]
            assert original.execution_state == "filled"

            prices.symbol_bars = [conflicting_day, maturity_bar]
            assert reconcile_recorded(session, **inputs)["revised"] == 1
            conflict = session.scalars(history).all()[-1]
            assert conflict.revision == original.revision + 1
            assert (conflict.fill_reason, conflict.net_return) == ("price_basis_conflict", None)

            for bars in ([maturity_bar], [invalid_day, maturity_bar], [conflicting_day], []):
                prices.symbol_bars = bars
                preview = reconcile_recorded(session, **inputs, dry_run=True)
                applied = reconcile_recorded(session, **inputs)
                latest = session.scalars(history).all()[-1]
                assert (
                    preview["would_revise"],
                    applied["revised"],
                    latest.revision,
                    latest.fill_reason,
                ) == (0, 0, conflict.revision, "price_basis_conflict")
                assert preview["ok"] and applied["ok"]
                assert preview["waiting_data"] == applied["waiting_data"] == 1
                assert latest.net_return is None

            prices.symbol_bars = [matching_day, maturity_bar]
            assert reconcile_recorded(session, **inputs, dry_run=True)["would_revise"] == 1
            assert reconcile_recorded(session, **inputs)["revised"] == 1
            assert reconcile_recorded(session, **inputs)["revised"] == 0
            revisions = session.scalars(history).all()
            assert [row.revision for row in revisions[-3:]] == list(range(original.revision, original.revision + 3))
            assert [row.fill_reason for row in revisions[-3:]] == [
                "next_session_open",
                "price_basis_conflict",
                "next_session_open",
            ]
            assert revisions[-1].execution_state == "filled" and revisions[-1].net_return is not None
    finally:
        with Session(engine) as session:
            session.execute(EodRun.__table__.delete().where(EodRun.run_id == run_id))
            session.commit()
        _cleanup(engine)


def test_reference_and_series_basis_reach_first_settlement_and_reconciliation(engine, chain_on):
    _cleanup(engine)
    maturity = DAY + dt.timedelta(days=1)
    _calendar(engine, DAY, 2)
    run_id = _run(engine)
    _insert_targets(engine, run_id)
    settings = OutcomeSettings(benchmark_code="benchmark")
    decision_bar = DailyBar(DAY, open=1.0, high=1.03, low=0.99, close=1.0, volume=1.0)
    maturity_bar = DailyBar(maturity, open=1.0, high=1.04, low=0.99, close=1.02, volume=1.0)

    class Prices:
        price_basis: str | None = "raw"

        def get(self, code: str) -> KlineResult:
            if code == "510300":
                return KlineResult(
                    bars=[decision_bar, maturity_bar], source="tencent_kline", price_basis=self.price_basis
                )
            return KlineResult(bars=[maturity_bar], source="test")

    prices = Prices()
    inputs = dict(as_of=maturity, decision_date=DAY, fetcher=prices, settings=settings)
    try:
        with Session(engine) as session:
            decision = session.scalar(
                select(TargetDecision).where(TargetDecision.run_id == run_id, TargetDecision.code == "510300")
            )
            assert decision is not None
            decision.reference_price_basis = "qfq"
            chain.register_run(session, run=session.get(EodRun, run_id), decisions=_decisions(), run_status="success")

            assert evaluate_pending(session, **inputs)["inserted"] == 1
            outcome = session.scalar(select(DecisionOutcome).where(DecisionOutcome.decision_id == decision.id))
            assert outcome is not None
            assert (outcome.fill_reason, outcome.fill_status, outcome.net_return) == (
                "price_basis_conflict",
                "uncertain",
                None,
            )
            assert outcome.details["conflict_kinds"] == ["explicit_price_basis_mismatch"]
            assert outcome.details["decision_price_basis"] == "qfq"
            assert outcome.details["series_price_basis"] == "raw"

            uid = chain.decision_uid_for(session, DAY, "510300")
            history = (
                select(ChainOutcome)
                .where(ChainOutcome.decision_uid == uid, ChainOutcome.horizon_sessions == 1)
                .order_by(ChainOutcome.revision)
            )
            conflict = session.scalars(history).all()[-1]
            assert conflict.fill_reason == "price_basis_conflict"
            prices.price_basis = None
            preview = reconcile_recorded(session, **inputs, dry_run=True)
            assert (preview["ok"], preview["waiting_data"], preview["would_revise"]) == (True, 1, 0)
            applied = reconcile_recorded(session, **inputs)
            assert (applied["ok"], applied["waiting_data"], applied["revised"]) == (True, 1, 0)
            assert session.scalars(history).all()[-1].revision == conflict.revision

            prices.price_basis = "qfq"
            assert reconcile_recorded(session, **inputs)["revised"] == 1
            assert reconcile_recorded(session, **inputs)["revised"] == 0
            restored = session.scalars(history).all()[-1]
            assert restored.revision == conflict.revision + 1
            assert restored.execution_state == "filled"

            prices.price_basis = "raw"
            preview = reconcile_recorded(session, **inputs, dry_run=True)
            assert preview["would_revise"] == 1
            recomputed = preview["affected_rows"][0]["recomputed"]
            assert recomputed["fill_reason"] == "price_basis_conflict"
            assert recomputed["decision_price_basis"] == "qfq"
            assert recomputed["series_price_basis"] == "raw"
            assert reconcile_recorded(session, **inputs)["revised"] == 1
            latest = session.scalars(history).all()[-1]
            assert (latest.revision, latest.fill_reason) == (restored.revision + 1, "price_basis_conflict")
    finally:
        with Session(engine) as session:
            session.execute(EodRun.__table__.delete().where(EodRun.run_id == run_id))
            session.commit()
        _cleanup(engine)


def test_migration_0021_marks_existing_append_only_chain_outcomes_legacy(engine, chain_on):
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    from qp.cli import _alembic_cfg
    from qp.signals.return_convention import LEGACY_RETURN_CONVENTION

    _cleanup(engine)
    _calendar(engine, DAY)
    run_id = _run(engine)
    try:
        with Session(engine) as session:
            out = chain.register_run(
                session,
                run=session.get(EodRun, run_id),
                decisions=_decisions(),
                run_status="success",
                source="timer",
            )
            session.commit()
        assert out["outcomes"] == 5
        with Session(engine) as session:
            before = [
                (o.outcome_uid, o.horizon_sessions, o.execution_state, o.result_state)
                for o in session.scalars(select(ChainOutcome).order_by(ChainOutcome.outcome_uid))
            ]
        assert len(before) == 5
        migration = ScriptDirectory.from_config(_alembic_cfg()).get_revision("0021").module
        with Session(engine) as session:
            with Operations.context(MigrationContext.configure(session.connection())):
                migration.downgrade()
                migration.upgrade()
            session.commit()
        with Session(engine) as session:
            rows = list(session.scalars(select(ChainOutcome).order_by(ChainOutcome.outcome_uid)))
            assert len(rows) == 5
            assert all(row.return_convention == LEGACY_RETURN_CONVENTION for row in rows)
            assert [(o.outcome_uid, o.horizon_sessions, o.execution_state, o.result_state) for o in rows] == before
    finally:
        _cleanup(engine)


def test_reconcile_skips_legacy_return_convention_without_explicit_opt_in(engine, chain_on):
    _cleanup(engine)
    _calendar(engine, DAY, 40)
    run_id = _run(engine)
    _insert_targets(engine, run_id)
    decision_id: int | None = None
    try:
        with Session(engine) as session:
            chain.register_run(session, run=session.get(EodRun, run_id), decisions=_decisions(), run_status="success")
            session.commit()
        with Session(engine) as session:
            decision = session.scalar(
                select(TargetDecision).where(TargetDecision.decision_date == DAY, TargetDecision.code == "510300")
            )
            decision_id = decision.id
            uid = session.scalar(
                select(ChainDecision.decision_uid).where(
                    ChainDecision.trade_date == DAY, ChainDecision.code == "510300"
                )
            )
            session.add(
                DecisionOutcome(
                    decision_id=decision_id,
                    horizon_sessions=3,
                    entry_date=DAY + dt.timedelta(days=2),
                    exit_date=DAY + dt.timedelta(days=4),
                    entry_price=1.0,
                    exit_price=1.0,
                    gross_return=0.0,
                    net_return=0.0,
                    benchmark_return=0.0,
                    excess_return=0.0,
                    fill_status="filled",
                    fill_reason="next_session_open",
                    details={},
                )
            )
            session.commit()
        bars = [DailyBar(DAY, open=1.0, high=1.0, low=1.0, close=1.0, volume=1.0)]
        bars.extend(
            DailyBar(DAY + dt.timedelta(days=i), open=1.0, high=1.5, low=0.5, close=1.0 + i * 0.01, volume=1.0)
            for i in range(1, 25)
        )
        fetcher = _BarSource(bars)
        with Session(engine) as session:
            before = session.scalar(
                select(func.count())
                .select_from(ChainOutcome)
                .where(ChainOutcome.decision_uid == uid, ChainOutcome.horizon_sessions == 3)
            )
            skipped = reconcile_recorded(
                session, as_of=DAY + dt.timedelta(days=25), fetcher=fetcher, decision_date=DAY, dry_run=True
            )
            assert (skipped["legacy_convention"], skipped["would_revise"], skipped["revised"]) == (1, 0, 0)
            applied = reconcile_recorded(session, as_of=DAY + dt.timedelta(days=25), fetcher=fetcher, decision_date=DAY)
            assert (applied["legacy_convention"], applied["affected"], applied["revised"]) == (1, 0, 0)
            after = session.scalar(
                select(func.count())
                .select_from(ChainOutcome)
                .where(ChainOutcome.decision_uid == uid, ChainOutcome.horizon_sessions == 3)
            )
            assert after == before
            migrated = reconcile_recorded(
                session,
                as_of=DAY + dt.timedelta(days=25),
                fetcher=fetcher,
                decision_date=DAY,
                recompute_legacy_returns=True,
            )
            assert migrated["revised"] == 1
            latest = session.scalars(
                select(ChainOutcome)
                .where(ChainOutcome.decision_uid == uid, ChainOutcome.horizon_sessions == 3)
                .order_by(ChainOutcome.revision)
            ).all()[-1]
            assert latest.return_convention == RETURN_CONVENTION_VERSION
            assert latest.entry_date == DAY + dt.timedelta(days=1)
    finally:
        if decision_id is not None:
            with Session(engine) as session:
                session.execute(DecisionOutcome.__table__.delete().where(DecisionOutcome.decision_id == decision_id))
                session.commit()
        _cleanup(engine)


@pytest.mark.parametrize(
    (
        "migrated",
        "benchmark_open",
        "initial_close",
        "stored_return",
        "stored_excess",
        "corrected_return",
        "corrected_excess",
    ),
    [
        pytest.param(False, 1.0, 1.01, "0.01000000", "0.01000000", "0.01500000", "0.00500000", id="native"),
        pytest.param(True, 1.0, 1.01000001, "0.01000001", "0.00999999", "0.01500000", "0.00500000", id="migrated_v1"),
        # The writer stores each return independently, including excess before rounding.
        pytest.param(
            False,
            1.024,
            1.130,
            "0.10345600",
            "-0.08345600",
            "0.01499136",
            "0.00500864",
            id="native-float-boundary",
        ),
        pytest.param(
            True,
            1.024,
            1.130,
            "0.10345600",
            "-0.08345600",
            "0.01499136",
            "0.00500864",
            id="migrated-float-boundary",
        ),
    ],
)
def test_benchmark_corrections_follow_the_published_revision(
    engine,
    chain_on,
    migrated,
    benchmark_open,
    initial_close,
    stored_return,
    stored_excess,
    corrected_return,
    corrected_excess,
):
    _cleanup(engine)
    _calendar(engine, DAY, 2)
    run_id = _run(engine)
    _insert_targets(engine, run_id)
    maturity = DAY + dt.timedelta(days=1)
    settings = OutcomeSettings(benchmark_code="benchmark", commission_rate=0, min_commission=0, slippage_rate=0)

    class Prices:
        benchmark_close = initial_close

        def get(self, code):
            close = self.benchmark_close if code == settings.benchmark_code else 1.02
            open_price = benchmark_open if code == settings.benchmark_code else 1.0
            bar = DailyBar(maturity, open=open_price, high=1.2, low=0.99, close=close, volume=1.0)
            return KlineResult(bars=[bar], source="test")

    prices = Prices()
    initial_benchmark = Decimal(stored_return)
    initial_excess = Decimal(stored_excess)
    corrected_close = benchmark_open * 1.015
    inputs = dict(as_of=maturity, decision_date=DAY, fetcher=prices, settings=settings)
    with Session(engine) as session:
        if not migrated:
            chain.register_run(session, run=session.get(EodRun, run_id), decisions=_decisions(), run_status="success")
        assert evaluate_pending(session, **inputs)["inserted"] == 1
        if migrated:
            missing = reconcile_recorded(session, **inputs, dry_run=True)
            assert (missing["unavailable"], missing["would_revise"]) == (1, 0)
            chain_import.import_history(session, apply=True, since=DAY)

        uid = chain.decision_uid_for(session, DAY, "510300")
        history = (
            select(ChainOutcome)
            .where(ChainOutcome.decision_uid == uid, ChainOutcome.horizon_sessions == 1)
            .order_by(ChainOutcome.revision)
        )
        original = session.scalars(history).all()[-1]
        assert original.source_kind == ("migrated_v1" if migrated else "native")
        legacy = (
            select(DecisionOutcome.__table__)
            .join(TargetDecision)
            .where(
                TargetDecision.run_id == run_id, TargetDecision.code == "510300", DecisionOutcome.horizon_sessions == 1
            )
        )
        initial_record = session.execute(legacy).one()
        assert original.benchmark_return == initial_record.benchmark_return == initial_benchmark
        assert original.excess_return == initial_record.excess_return == initial_excess
        for close, expected in (
            (initial_close, 0),
            (corrected_close, 1),
            (corrected_close, 0),
            (initial_close, 1),
            (initial_close, 0),
        ):
            prices.benchmark_close = close
            preview = reconcile_recorded(session, **inputs, dry_run=True)
            assert (preview["failed"], preview["would_revise"], preview["revised"]) == (0, expected, 0)
            result = reconcile_recorded(session, **inputs)
            assert (result["affected"], result["revised"], result["unchanged"]) == (expected, expected, 1 - expected)
            published = session.execute(
                text(
                    "SELECT benchmark_return, excess_return FROM signals.chain_decision_current_outcome "
                    "WHERE decision_uid = :uid AND horizon_sessions = 1"
                ),
                {"uid": uid},
            ).one()
            expected_values = (
                (Decimal(corrected_return), Decimal(corrected_excess))
                if close == corrected_close
                else (initial_benchmark, initial_excess)
            )
            assert published == expected_values

        records = [r for r in session.scalars(history) if r.execution_state == "filled"]
        assert [r.revision for r in records] == list(range(original.revision, original.revision + 3))
        assert [r.net_return for r in records] == [Decimal("0.02000000")] * 3
        assert [r.benchmark_return for r in records] == [
            initial_benchmark,
            Decimal(corrected_return),
            initial_benchmark,
        ]
        assert [r.excess_return for r in records] == [
            initial_excess,
            Decimal(corrected_excess),
            initial_excess,
        ]
        assert session.execute(legacy).one() == initial_record

        # One storage unit (1e-8) is visible, while a sub-unit round trip is idempotent.
        benchmark_shares = int(initial_record.details["benchmark_shares"])
        close_delta = float(Decimal("0.000000012") * Decimal(str(settings.notional)) / Decimal(benchmark_shares))
        prices.benchmark_close = initial_close + close_delta
        assert reconcile_recorded(session, **inputs)["revised"] == 1
        assert session.scalars(history).all()[-1].benchmark_return == initial_benchmark + Decimal("0.00000001")
        assert reconcile_recorded(session, **inputs)["revised"] == 0


def test_register_run_writes_verified_evidence_links(engine, chain_on):
    _cleanup(engine)
    _calendar(engine, DAY)
    run_id = _run(engine)
    _insert_targets(engine, run_id)
    try:
        with Session(engine) as session:
            out = chain.register_run(
                session, run=session.get(EodRun, run_id), decisions=_decisions(), run_status="success"
            )
            session.commit()
        assert out["evidence_links"] == 3
        with Session(engine) as session:
            links = list(session.scalars(select(ChainEvidenceLink)))
        assert len(links) == 3
        assert {link.db_state for link in links} == {"present"}
        assert {link.sidecar_state for link in links} == {"verified"}
        assert all(link.sidecar_kind == "db_row" for link in links)
        assert all(link.expected_sha256 == link.observed_sha256 for link in links)
        assert all(len(link.expected_sha256 or "") == 64 for link in links)
    finally:
        _cleanup(engine)


def test_evidence_link_flags_changed_source_row(engine, chain_on):
    _cleanup(engine)
    _calendar(engine, DAY)
    run_id = _run(engine)
    _insert_targets(engine, run_id, close_override={"510300": 9.9})
    try:
        with Session(engine) as session:
            chain.register_run(session, run=session.get(EodRun, run_id), decisions=_decisions(), run_status="success")
            session.commit()
        with Session(engine) as session:
            links = {link.detail["code"]: link for link in session.scalars(select(ChainEvidenceLink))}
        assert links["510300"].sidecar_state == "failed"
        assert links["510300"].observed_sha256 != links["510300"].expected_sha256
        assert links["510500"].sidecar_state == "verified"
    finally:
        _cleanup(engine)


def test_evidence_link_marks_missing_source_row(engine, chain_on):
    _cleanup(engine)
    _calendar(engine, DAY)
    run_id = _run(engine)  # deliberately no target_decision rows
    try:
        with Session(engine) as session:
            out = chain.register_run(
                session, run=session.get(EodRun, run_id), decisions=_decisions(), run_status="success"
            )
            session.commit()
        assert out["evidence_links"] == 3
        with Session(engine) as session:
            links = list(session.scalars(select(ChainEvidenceLink)))
        assert {link.db_state for link in links} == {"missing"}
        assert {link.sidecar_state for link in links} == {"pending"}
        assert all(link.observed_sha256 is None for link in links)
    finally:
        _cleanup(engine)


def test_register_run_concurrent_same_run_stays_idempotent(engine, chain_on):
    from concurrent.futures import ThreadPoolExecutor

    _cleanup(engine)
    _calendar(engine, DAY)
    run_id = _run(engine)
    _insert_targets(engine, run_id)

    def worker(_):
        with Session(engine) as session:
            out = chain.register_run(
                session, run=session.get(EodRun, run_id), decisions=_decisions(), run_status="success"
            )
            session.commit()
            return out

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(worker, range(4)))
        assert all(result["enabled"] for result in results)
        with Session(engine) as session:
            assert session.scalar(select(func.count()).select_from(ChainDecision)) == 3
            assert session.scalar(select(func.count()).select_from(ChainAttempt)) == 3
            assert session.scalar(select(func.count()).select_from(ChainEvidenceLink)) == 3
    finally:
        _cleanup(engine)


def test_retry_appends_attempts_not_decisions(engine, chain_on):
    _cleanup(engine)
    _calendar(engine, DAY)
    first = _run(engine, attempt_no=1, status="partial")
    second = _run(engine, attempt_no=2, clean=False)
    try:
        with Session(engine) as session:
            assert (
                chain.register_run(
                    session, run=session.get(EodRun, first), decisions=_decisions(), run_status="partial"
                )["attempts"]
                == 3
            )
            session.commit()
        with Session(engine) as session:
            out = chain.register_run(
                session, run=session.get(EodRun, second), decisions=_decisions(), run_status="success"
            )
            session.commit()
        assert out["attempts"] == 3
        with Session(engine) as session:
            assert session.scalar(select(func.count()).select_from(ChainDecision)) == 3
            assert session.scalar(select(func.count()).select_from(ChainAttempt)) == 6
            assert session.scalar(select(func.count()).select_from(ChainState)) == 18
            # first attempt was partial -> run_incomplete; retry success -> eligible
            uid = chain.decision_uid_for(session, DAY, "510300")
            seqs = session.execute(
                select(ChainEligibility.evaluation_seq, ChainEligibility.reason_code)
                .where(ChainEligibility.decision_uid == uid)
                .order_by(ChainEligibility.evaluation_seq)
            ).all()
            assert [seq for seq, _ in seqs] == [1, 2]
            assert [reason for _, reason in seqs] == ["run_incomplete", "eligible"]
    finally:
        _cleanup(engine)


def test_expired_reconciliation_appends_revision(engine, chain_on):
    _cleanup(engine)
    _calendar(engine, DAY)
    run_id = _run(engine)
    try:
        with Session(engine) as session:
            chain.register_run(session, run=session.get(EodRun, run_id), decisions=_decisions(), run_status="success")
            session.commit()
        with Session(engine) as session:
            appended = chain.reconcile_expired(session, as_of=DAY + dt.timedelta(days=60))
            session.commit()
        assert appended == 5
        with Session(engine) as session:
            rows = list(
                session.scalars(select(ChainOutcome).order_by(ChainOutcome.horizon_sessions, ChainOutcome.revision))
            )
            latest = [r for r in rows if r.revision == 2]
            assert len(latest) == 5
            assert all(r.execution_state == "expired" and r.result_state == "expired_uncollected" for r in latest)
            assert session.scalar(select(func.count()).select_from(ChainOutcome)) == 10
    finally:
        _cleanup(engine)


def test_due_queue_skips_decisions_without_due_horizons(engine):
    _cleanup(engine)
    _calendar(engine, DAY, days=10)
    with Session(engine) as session:
        session.execute(EodRun.__table__.delete().where(EodRun.decision_date == DAY))
        run = EodRun(
            decision_date=DAY,
            attempt_no=1,
            status="success",
            decision_outcome="emitted",
            target_count=2,
            evaluated_count=2,
            failed_count=0,
            signal_count=2,
            allowed_signal_count=2,
            blocked_signal_count=0,
            reason_codes=[],
        )
        session.add(run)
        session.flush()
        old = TargetDecision(
            run_id=run.run_id,
            decision_date=DAY,
            code="510300",
            data_status="ok",
            decision_state="allowed",
            risk_action="allowed",
            reason_code="r",
            raw_trigger_count=1,
            raw_signals=[],
            validation_split="live_oos",
        )
        new = TargetDecision(
            run_id=run.run_id,
            decision_date=DAY + dt.timedelta(days=3),
            code="510500",
            data_status="ok",
            decision_state="allowed",
            risk_action="allowed",
            reason_code="r",
            raw_trigger_count=1,
            raw_signals=[],
            validation_split="live_oos",
        )
        session.add_all([old, new])
        session.flush()
        session.add_all([DecisionOutcome(decision_id=old.id, horizon_sessions=h, fill_status="filled") for h in (1, 3)])
        session.commit()
        old_id, new_id = old.id, new.id
    try:
        from qp.signals.outcomes import _filter_due

        with Session(engine) as session:
            decisions = list(session.scalars(select(TargetDecision).where(TargetDecision.id.in_([old_id, new_id]))))
            due = _filter_due(session, decisions, DAY + dt.timedelta(days=4))
        assert [d.id for d in due] == [new_id]
        assert old_id not in {d.id for d in due}
    finally:
        with Session(engine) as session:
            session.execute(DecisionOutcome.__table__.delete())
            session.execute(TargetDecision.__table__.delete())
            session.execute(EodRun.__table__.delete())
            session.commit()


def _token(engine) -> str:
    from qp.auth.sessions import create_service_token

    with Session(engine) as session:
        token = create_service_token(session, f"m10-chain-{dt.datetime.now().timestamp()}", ["signals:read"])
        session.commit()
    return token


def _register_snapshot_run(session: Session, run_id: int, decisions: list[dict]) -> None:
    run = session.get(EodRun, run_id)
    chain.register_run(session, run=run, decisions=decisions, run_status="success", now=run.finished_at)


def test_snapshot_build_buckets_and_replay(engine, chain_on):
    _cleanup(engine)
    _calendar(engine, DAY)
    run_id = _run(engine)
    try:
        with Session(engine) as session:
            _register_snapshot_run(session, run_id, _decisions())
            session.commit()
        with Session(engine) as session:
            first = chain.build_snapshot(session, business_date=DAY, now=SNAPSHOT_AT)
            session.commit()
        assert first["ok"] and first["reused"] is False and first["status"] == "complete"
        body = first["body"]
        assert body["funnel"] == {"checked": 3, "triggered": 2, "risk_blocked": 1, "risk_allowed": 1, "admitted": 1}
        # sample only covers allowed signals; blocked/no-trigger are control groups
        assert body["sample"]["waiting_maturity"] == 1
        assert sum(body["sample"].values()) == 1
        assert sum(body["loss"].values()) == 0
        with Session(engine) as session:
            items = session.execute(
                text(
                    "select section, bucket, count(*) from signals.chain_snapshot_item "
                    "where snapshot_id=:id group by section, bucket"
                ),
                {"id": first["snapshot_id"]},
            ).all()
            counts = {(section, bucket): n for section, bucket, n in items}
            for bucket, value in body["funnel"].items():
                assert counts.get(("funnel", bucket), 0) == value, bucket
            for bucket, value in body["sample"].items():
                assert counts.get(("sample", bucket), 0) == value, bucket
        with Session(engine) as session:
            second = chain.build_snapshot(session, business_date=DAY, now=SNAPSHOT_AT)
            session.commit()
            assert second["reused"] is True and second["snapshot_id"] == first["snapshot_id"]
            assert (
                session.scalar(
                    select(func.count()).select_from(
                        __import__("qp.models.chain", fromlist=["ChainSnapshot"]).ChainSnapshot
                    )
                )
                == 1
            )
    finally:
        _cleanup(engine)


def test_chain_api_snapshot_decisions_detail(engine, client, chain_on):
    _cleanup(engine)
    _calendar(engine, DAY)
    run_id = _run(engine)
    try:
        with Session(engine) as session:
            _register_snapshot_run(session, run_id, _decisions())
            session.commit()
        with Session(engine) as session:
            snap = chain.build_snapshot(session, business_date=DAY, now=SNAPSHOT_AT)
            session.commit()
        headers = {"authorization": f"Bearer {_token(engine)}"}
        assert client.get("/api/signals/chain/snapshot").status_code == 401

        got = client.get("/api/signals/chain/snapshot", headers=headers)
        assert got.status_code == 200
        assert got.json()["snapshot_id"] == snap["snapshot_id"]
        assert got.json()["body"]["funnel"]["admitted"] == 1

        listing = client.get("/api/signals/chain/decisions", headers=headers, params={"date": DAY.isoformat()}).json()
        assert listing["total"] == 3
        blocked = client.get("/api/signals/chain/decisions", headers=headers, params={"state": "blocked"}).json()
        assert blocked["total"] == 1 and blocked["rows"][0]["code"] == "159915"
        eligible = client.get(
            "/api/signals/chain/decisions", headers=headers, params={"eligibility": "eligible"}
        ).json()
        assert eligible["total"] == 1 and eligible["rows"][0]["code"] == "510300"

        uid = eligible["rows"][0]["decision_uid"]
        detail = client.get(f"/api/signals/chain/decision/{uid}", headers=headers).json()
        assert len(detail["attempts"]) == 1
        assert {s["aspect"] for s in detail["states"]} == {"data", "signal", "risk"}
        assert [o["horizon_sessions"] for o in detail["outcomes"]] == [1, 3, 5, 10, 20]
        assert detail["eligibility"][0]["verdict"] == "eligible"
        assert len(detail["evidence"]) == 1
        assert detail["evidence"][0]["sidecar_kind"] == "db_row"
        assert detail["evidence"][0]["sidecar_path"].startswith("signals.target_decision:")
        assert detail["legacy_evidence"]["available"] is False
        assert detail["legacy_evidence"]["reason"] == "target_decision_missing"
        assert client.get("/api/signals/chain/decision/qd_missing", headers=headers).status_code == 404
    finally:
        _cleanup(engine)


def test_chain_decision_detail_expands_legacy_signals(engine, client, chain_on):
    _cleanup(engine)
    _calendar(engine, DAY)
    run_id = _run(engine)
    _insert_targets(engine, run_id)
    with Session(engine) as session:
        session.add(
            TrendSignal(
                decision_date=DAY,
                code="510300",
                name="510300",
                signal_type="macd_golden",
                period="W",
                data_date=DAY,
                title="MACD 金叉",
                detail={"sample": 1},
                confidence=0.8,
            )
        )
        session.commit()
    with Session(engine) as session:
        chain.register_run(session, run=session.get(EodRun, run_id), decisions=_decisions(), run_status="success")
        session.commit()
        uid = chain.decision_uid_for(session, DAY, "510300")
    token = _signals_token(engine)
    response = client.get(f"/api/signals/chain/decision/{uid}", headers={"authorization": f"Bearer {token}"})
    assert response.status_code == 200
    evidence = response.json()["legacy_evidence"]
    assert evidence["available"] is True and evidence["chain_native"] is False
    assert evidence["run_id"] == run_id and evidence["code"] == "510300"
    assert evidence["db_state"] == "present" and evidence["verified"] is True
    assert evidence["reference_close"] == 1.0
    assert [s["signal_type"] for s in evidence["signals"]] == ["macd_golden"]
    assert evidence["signals"][0]["confidence"] == 0.8
    assert evidence["signals"][0]["detail"] == {"sample": 1}


@pytest.mark.assets
def test_pool_page_has_record_chain_tab():
    from pathlib import Path

    views = Path(__file__).resolve().parents[2] / "frontend" / "src" / "views" / "signals"
    pool = (views / "EtfPool.vue").read_text(encoding="utf-8")
    panel = (views / "ChainPanel.vue").read_text(encoding="utf-8")
    assert 'tab="研究池"' in pool and 'tab="记录链"' in pool and "<ChainPanel" in pool
    for label in ("检查", "触发", "风控拦截", "风控放行", "进入样本"):
        assert label in panel, label
    for label in ("待成熟", "结果有效", "到期未采集", "历史排除", "成员无决策", "触发缺归属", "证据链接", "信号明细"):
        assert label in panel, label
    assert "验证进度" not in panel and "threshold_met" not in panel
    assert "legacy_evidence" in panel
    assert "/signals/chain/snapshot" in panel and "/signals/chain/decisions" in panel
    assert "/signals/chain/decision/" in panel


def test_history_import_dry_run_then_apply_is_idempotent(engine, chain_on):
    _cleanup(engine)
    _calendar(engine, DAY)
    _calendar(engine, DAY + dt.timedelta(days=30))
    run_id = _run(engine)
    partial_day = DAY + dt.timedelta(days=30)
    with Session(engine) as session:
        partial = EodRun(
            decision_date=partial_day,
            attempt_no=1,
            status="partial",
            decision_outcome="partial",
            target_count=1,
            evaluated_count=1,
            failed_count=0,
            signal_count=1,
            allowed_signal_count=1,
            blocked_signal_count=0,
            reason_codes=[],
        )
        partial.started_at = dt.datetime.combine(partial_day, dt.time(15, 30), tzinfo=CST)
        partial.finished_at = partial.started_at + dt.timedelta(minutes=3)
        session.add(partial)
        session.commit()
        partial_run = partial.run_id
    with Session(engine) as session:
        rows = []
        for code, state, trigger, risk in (
            ("510300", "allowed", 1, "allowed"),
            ("510500", "no_trigger", 0, "allowed"),
            ("159915", "blocked", 1, "blocked"),
        ):
            rows.append(
                TargetDecision(
                    run_id=run_id,
                    decision_date=DAY,
                    code=code,
                    data_status="ok",
                    decision_state=state,
                    risk_action=risk,
                    reason_code="r",
                    raw_trigger_count=trigger,
                    raw_signals=[],
                    validation_split="live_oos",
                )
            )
        rows.append(
            TargetDecision(
                run_id=partial_run,
                decision_date=partial_day,
                code="510300",
                data_status="ok",
                decision_state="allowed",
                risk_action="allowed",
                reason_code="r",
                raw_trigger_count=1,
                raw_signals=[],
                validation_split="live_oos",
            )
        )
        session.add_all(rows)
        session.flush()
        allowed = rows[0]
        for horizon in (1, 3):
            session.add(
                DecisionOutcome(
                    decision_id=allowed.id,
                    horizon_sessions=horizon,
                    entry_date=DAY + dt.timedelta(days=1),
                    exit_date=DAY + dt.timedelta(days=horizon),
                    entry_price=10.0,
                    exit_price=10.2,
                    gross_return=0.02,
                    net_return=0.019,
                    fill_status="filled",
                )
            )
        session.commit()
    try:
        with Session(engine) as session:
            dry = chain_import.import_history(session, apply=False)
            session.rollback()
        assert dry["source_decisions"] == 4 and dry["source_outcomes"] == 2
        assert dry["new_decisions"] == 4 and dry["new_outcomes"] == 2
        assert dry["eligibility"]["eligible"] == 1
        assert dry["eligibility"]["run_incomplete"] == 1
        with Session(engine) as session:
            assert session.scalar(select(func.count()).select_from(ChainDecision)) == 0

        with Session(engine) as session:
            first = chain_import.import_history(session, apply=True)
            session.commit()
        assert first["new_decisions"] == 4 and first["new_outcomes"] == 2
        assert first["new_attempts"] == 4
        assert all(item["ok"] for item in first["reconcile"])
        with Session(engine) as session:
            assert session.scalar(select(func.count()).select_from(ChainDecision)) == 4
            assert session.scalar(select(func.count()).select_from(ChainAttempt)) == 4
            assert session.scalar(select(func.count()).select_from(ChainOutcome)) == 2
            assert session.scalar(select(func.count()).select_from(ChainImportRegister)) == 6
            shas = list(session.scalars(select(ChainDecision.input_evidence_sha256)))
            assert len(shas) == 4 and all(sha and len(sha) == 64 for sha in shas)
            origins = set(session.scalars(select(ChainDecision.origin)))
            assert origins == {"migrated_v1"}
            kinds = set(session.scalars(select(ChainOutcome.source_kind)))
            assert kinds == {"migrated_v1"}
            uid = session.scalar(select(ChainDecision.decision_uid).where(ChainDecision.trade_date == partial_day))
            assert (
                session.scalar(select(ChainEligibility.reason_code).where(ChainEligibility.decision_uid == uid))
                == "run_incomplete"
            )

        with Session(engine) as session:
            again = chain_import.import_history(session, apply=True)
            session.commit()
        assert again["new_decisions"] == 0 and again["new_outcomes"] == 0
        assert again["new_attempts"] == 0
        with Session(engine) as session:
            rows = session.execute(
                select(ChainImportRegister.original_business_date, ChainImportRegister.decision_uid)
            ).all()
            assert rows and all(row[0] is not None for row in rows)
    finally:
        _cleanup(engine)
        with Session(engine) as session:
            session.execute(DecisionOutcome.__table__.delete())
            session.execute(TargetDecision.__table__.delete())
            session.execute(EodRun.__table__.delete().where(EodRun.decision_date.in_([DAY, partial_day])))
            session.commit()


def test_chain_compare_matches_legacy_counts(engine, chain_on):
    from qp.signals import chain_compare

    _cleanup(engine)
    _calendar(engine, DAY)
    run_id = _run(engine)
    try:
        with Session(engine) as session:
            session.get(EodRun, run_id)
            decisions = _decisions()
            for row in decisions:
                session.add(
                    TargetDecision(
                        run_id=run_id,
                        decision_date=DAY,
                        code=row["code"],
                        name=row["name"],
                        data_status=row["data_status"],
                        decision_state=row["decision_state"],
                        risk_action=row["risk_action"],
                        reason_code=row["reason_code"],
                        raw_trigger_count=row["raw_trigger_count"],
                        raw_signals=[],
                        validation_split=row["validation_split"],
                    )
                )
            session.commit()
        with Session(engine) as session:
            assert chain_compare.compare(session, DAY)["reason"] == "no_snapshot"
            _register_snapshot_run(session, run_id, _decisions())
            chain.build_snapshot(session, business_date=DAY, now=SNAPSHOT_AT)
            session.commit()
        with Session(engine) as session:
            out = chain_compare.compare(session, DAY)
        assert out["ok"] and out["diffs"] == []
        assert out["checks"][0] == {"item": "checked", "chain": 3, "legacy": 3, "match": True}
        assert out["legacy"]["triggered"] == 2 and out["legacy"]["risk_blocked"] == 1
    finally:
        _cleanup(engine)
        with Session(engine) as session:
            session.execute(DecisionOutcome.__table__.delete())
            session.execute(TargetDecision.__table__.delete())
            session.execute(EodRun.__table__.delete().where(EodRun.decision_date == DAY))
            session.commit()


def test_register_run_is_idempotent_across_sessions(engine, chain_on):
    _cleanup(engine)
    _calendar(engine, DAY)
    run_id = _run(engine)
    decisions = _decisions()
    for _ in range(2):
        with Session(engine) as session:
            chain.register_run(session, run=session.get(EodRun, run_id), decisions=decisions, run_status="success")
            session.commit()
    with Session(engine) as session:
        counts = (
            session.scalar(select(func.count()).select_from(ChainDecision)),
            session.scalar(select(func.count()).select_from(ChainAttempt)),
            session.scalar(select(func.count()).select_from(ChainState)),
            session.scalar(select(func.count()).select_from(ChainEligibility)),
            session.scalar(select(func.count()).select_from(ChainBatch)),
        )
    assert counts == (3, 3, 9, 3, 1)


def test_snapshot_flags_unknown_attribution(engine, chain_on):
    _cleanup(engine)
    _calendar(engine, DAY)
    run_id = _run(engine)
    decisions = _decisions() + [_row("588000", "allowed", trigger=1)]
    with Session(engine) as session:
        _register_snapshot_run(session, run_id, decisions)
        session.commit()
        batch = session.scalar(select(ChainBatch).where(ChainBatch.trade_date == DAY, ChainBatch.source == "timer"))
        uid = chain.decision_uid(DAY, "588000", batch.batch_key, chain.RULE_VERSION, batch.universe_version)
        session.execute(text("ALTER TABLE signals.chain_eligibility DISABLE TRIGGER USER"))
        session.execute(ChainEligibility.__table__.delete().where(ChainEligibility.decision_uid == uid))
        session.execute(text("ALTER TABLE signals.chain_eligibility ENABLE TRIGGER USER"))
        session.commit()
    with Session(engine) as session:
        out = chain.build_snapshot(session, business_date=DAY, now=SNAPSHOT_AT)
        session.commit()
    body = out["body"]
    assert body["funnel"]["triggered"] == 3
    assert body["funnel"]["risk_allowed"] == 2 and body["funnel"]["admitted"] == 1
    assert body["sample"]["attribution_pending"] == 1
    assert body["loss"]["signal_decisions_without_eligibility"] == 1


def test_snapshot_ignores_other_policy_versions(engine, chain_on):
    _cleanup(engine)
    _calendar(engine, DAY)
    run_id = _run(engine)
    now = SNAPSHOT_AT - dt.timedelta(minutes=10)
    with Session(engine) as session:
        _register_snapshot_run(session, run_id, _decisions())
        session.commit()
        batch = session.scalar(select(ChainBatch).where(ChainBatch.trade_date == DAY, ChainBatch.source == "timer"))
        uid = chain.decision_uid(DAY, "510300", batch.batch_key, chain.RULE_VERSION, batch.universe_version)
        session.add(
            ChainPolicy(
                policy_version="eligibility.v0",
                kind="eligibility",
                definition={},
                definition_sha256="0" * 64,
                effective_from=now,
                created_at=now,
            )
        )
        session.flush()
        session.add(
            ChainEligibility(
                eligibility_id="el_v0_probe",
                decision_uid=uid,
                policy_version="eligibility.v0",
                verdict="excluded",
                reason_code="probe",
                reason_detail={},
                evidence_refs=[],
                rule_version=chain.RULE_VERSION,
                universe_version=batch.universe_version,
                evaluated_at=now,
                evaluation_seq=99,
            )
        )
        session.commit()
    with Session(engine) as session:
        out = chain.build_snapshot(session, business_date=DAY, now=SNAPSHOT_AT)
        session.commit()
    body = out["body"]
    assert body["funnel"]["admitted"] == 1  # v1 still says eligible
    assert body["sample"]["waiting_maturity"] == 1  # the eligible decision waits for maturity
    assert body["sample"]["attribution_pending"] == 0
    # the sample only covers triggered+allowed decisions; no_trigger/blocked are not bucketed
    assert body["sample"]["other_excluded"] == 0


def test_universe_version_follows_trade_date(engine, chain_on):
    _cleanup(engine)
    _calendar(engine, DAY, 5)
    run_id = _run(engine)
    next_day = DAY + dt.timedelta(days=1)
    with Session(engine) as session:
        other = EodRun(
            decision_date=next_day,
            attempt_no=1,
            status="success",
            decision_outcome="emitted",
            target_count=3,
            evaluated_count=3,
            failed_count=0,
            signal_count=2,
            allowed_signal_count=1,
            blocked_signal_count=1,
            reason_codes=[],
        )
        other.started_at = dt.datetime.combine(next_day, dt.time(15, 30), tzinfo=CST)
        other.finished_at = other.started_at + dt.timedelta(minutes=3)
        session.add(other)
        session.commit()
        other_id = other.run_id
    with Session(engine) as session:
        chain.register_run(session, run=session.get(EodRun, run_id), decisions=_decisions(), run_status="success")
        chain.register_run(session, run=session.get(EodRun, other_id), decisions=_decisions(), run_status="success")
        session.commit()
    with Session(engine) as session:
        versions = dict(
            session.execute(
                select(ChainDecision.trade_date, ChainDecision.universe_version).where(ChainDecision.code == "510300")
            ).all()
        )
        uids = set(session.scalars(select(ChainDecision.decision_uid).where(ChainDecision.code == "510300")))
    assert versions[DAY] != versions[next_day]
    assert len(uids) == 2


def test_input_evidence_digest_matches_sql(engine, chain_on):
    _cleanup(engine)
    _calendar(engine, DAY)
    run_id = _run(engine)
    with Session(engine) as session:
        session.add(
            TargetDecision(
                run_id=run_id,
                decision_date=DAY,
                code="510300",
                name="沪深300ETF",
                sector="宽基",
                data_status="ok",
                decision_state="allowed",
                risk_action="allowed",
                risk_level="ok",
                reason_code="r",
                reference_close=1.0,
                raw_trigger_count=1,
                raw_signals=[],
                validation_split="live_oos",
            )
        )
        session.commit()
    with Session(engine) as session:
        chain.register_run(
            session,
            run=session.get(EodRun, run_id),
            decisions=[_row("510300", "allowed", trigger=1)],
            run_status="success",
        )
        session.commit()
    with Session(engine) as session:
        digest, sql_digest = session.execute(
            text("""
            SELECT d.input_evidence_sha256,
                   encode(sha256(convert_to(concat_ws('|',
                       td.run_id::text, td.decision_date::text, td.code, td.data_status,
                       td.raw_trigger_count::text, jsonb_array_length(td.raw_signals)::text,
                       coalesce(td.reference_close::text, '')), 'UTF8')), 'hex')
            FROM signals.chain_decision d
            JOIN signals.target_decision td
              ON td.run_id = substring(d.input_evidence_ref FROM 5)::bigint
             AND td.code = d.code
            WHERE d.code = '510300'
        """)
        ).first()
    assert digest and len(digest) == 64
    assert digest == sql_digest


def _signals_token(engine) -> str:
    from qp.auth.sessions import create_service_token

    with Session(engine) as session:
        token = create_service_token(session, f"m10-pool-{dt.datetime.now().timestamp()}", ["signals:read"])
        session.commit()
    return token


def test_etf_pool_switch_reads_chain_snapshot(engine, client, chain_on, monkeypatch):
    _cleanup(engine)
    _calendar(engine, DAY)
    run_id = _run(engine)
    with Session(engine) as session:
        _register_snapshot_run(session, run_id, _decisions())
        session.commit()
        assert chain.build_snapshot(session, business_date=DAY, now=SNAPSHOT_AT)["ok"]
        session.commit()
    token = _signals_token(engine)
    monkeypatch.setenv("QP_CHAIN_READS", "1")
    response = client.get(f"/api/signals/etf-pool?date={DAY}", headers={"authorization": f"Bearer {token}"})
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "chain"
    assert body["fallback"] is False and body["stale_or_fallback"] is False
    assert body["chain_snapshot_available"] is True
    assert body["snapshot"]["status"] == "complete"
    assert body["counts"] == {"allowed": 1, "blocked": 1, "no_trigger": 1}
    items = {item["code"]: item for item in body["items"]}
    assert items["510300"]["state"] == "allowed" and items["510300"]["signal_count"] == 1
    assert items["159915"]["state"] == "blocked" and items["159915"]["risk_action"] == "blocked"
    assert items["510500"]["state"] == "no_trigger"
    assert items["510300"]["reference_close"] is None
    assert items["510300"]["sector"] == "test"


def test_etf_pool_strict_mode_without_snapshot_is_empty(engine, client, chain_on, monkeypatch):
    _cleanup(engine)
    token = _signals_token(engine)
    monkeypatch.setenv("QP_CHAIN_READS", "1")
    monkeypatch.setenv("QP_CHAIN_READS_FALLBACK", "0")
    day = DAY + dt.timedelta(days=7)
    response = client.get(f"/api/signals/etf-pool?date={day}", headers={"authorization": f"Bearer {token}"})
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "chain" and body["snapshot"] is None and body["items"] == []
    assert body["stale_or_fallback"] is True and body["chain_snapshot_available"] is False


def test_etf_pool_falls_back_to_legacy_when_snapshot_missing(engine, client, chain_on, monkeypatch):
    _cleanup(engine)
    _calendar(engine, DAY)
    run_id = _run(engine)
    with Session(engine) as session:
        session.execute(TargetDecision.__table__.delete().where(TargetDecision.decision_date == DAY))
        for code, state, trigger, risk in (
            ("510300", "allowed", 1, "allowed"),
            ("510500", "no_trigger", 0, "allowed"),
            ("159915", "blocked", 1, "blocked"),
        ):
            session.add(
                TargetDecision(
                    run_id=run_id,
                    decision_date=DAY,
                    code=code,
                    name=code,
                    sector="宽基",
                    data_status="ok",
                    decision_state=state,
                    risk_action=risk,
                    risk_level="ok",
                    reason_code="r",
                    reference_close=1.0,
                    raw_trigger_count=trigger,
                    raw_signals=[],
                    validation_split="live_oos",
                )
            )
        session.commit()
    token = _signals_token(engine)
    monkeypatch.setenv("QP_CHAIN_READS", "1")
    monkeypatch.delenv("QP_CHAIN_READS_FALLBACK", raising=False)
    response = client.get(f"/api/signals/etf-pool?date={DAY}", headers={"authorization": f"Bearer {token}"})
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "legacy_fallback"
    assert body["fallback"] is True and body["stale_or_fallback"] is True
    assert body["chain_snapshot_available"] is False
    assert body["requested_date"] == DAY.isoformat()
    assert body["run"] is not None and len(body["items"]) == 40
    states = {item["code"]: item["state"] for item in body["items"]}
    assert states["510300"] == "allowed" and states["159915"] == "blocked"


def test_etf_pool_defaults_to_legacy_when_switch_is_off(engine, client, chain_on, monkeypatch):
    _cleanup(engine)
    _calendar(engine, DAY)
    run_id = _run(engine)
    with Session(engine) as session:
        for code, state, trigger, risk in (
            ("510300", "allowed", 1, "allowed"),
            ("510500", "no_trigger", 0, "allowed"),
            ("159915", "blocked", 1, "blocked"),
        ):
            session.add(
                TargetDecision(
                    run_id=run_id,
                    decision_date=DAY,
                    code=code,
                    name=code,
                    sector="宽基",
                    data_status="ok",
                    decision_state=state,
                    risk_action=risk,
                    risk_level="ok",
                    reason_code="r",
                    reference_close=1.0,
                    raw_trigger_count=trigger,
                    raw_signals=[],
                    validation_split="live_oos",
                )
            )
        session.commit()
    token = _signals_token(engine)
    monkeypatch.delenv("QP_CHAIN_READS", raising=False)
    response = client.get(f"/api/signals/etf-pool?date={DAY}", headers={"authorization": f"Bearer {token}"})
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "legacy"
    assert len(body["items"]) == 40
    states = {item["code"]: item["state"] for item in body["items"]}
    assert states["510300"] == "allowed" and states["159915"] == "blocked"


def test_concurrent_reconciliation_publishes_one_revision_with_its_attempt(engine, chain_on):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    _cleanup(engine)
    _calendar(engine, DAY)
    run_id = _run(engine)
    _insert_targets(engine, run_id)
    end = DAY + dt.timedelta(days=1)
    start = Barrier(2)

    def prices(close):
        return _BarSource([DailyBar(DAY, 1, 1, 1, 1, 1000), DailyBar(end, 1, 1.1, 1, close, 1000)])

    def worker(_):
        with Session(engine) as session:
            start.wait(timeout=10)
            out = reconcile_recorded(session, decision_date=DAY, as_of=end, fetcher=prices(1.05))
            session.commit()
            return out

    try:
        with Session(engine) as session:
            chain.register_run(session, run=session.get(EodRun, run_id), decisions=_decisions(), run_status="success")
            assert evaluate_pending(session, decision_date=DAY, as_of=end, fetcher=prices(1))["inserted"] == 1
            session.commit()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(worker, range(2)))
        assert all(r["ok"] for r in results)
        assert sorted(r["revised"] for r in results) == [0, 1]
        with Session(engine) as session:
            rows = session.execute(
                select(ChainOutcome.revision, ChainAttempt.run_id)
                .outerjoin(ChainAttempt, ChainAttempt.attempt_id == ChainOutcome.source_attempt_id)
                .where(ChainOutcome.horizon_sessions == 1)
                .order_by(ChainOutcome.revision)
            ).all()
            assert rows == [(1, run_id), (2, run_id), (3, run_id)]
    finally:
        _cleanup(engine)
        with Session(engine) as session:
            session.execute(
                DecisionOutcome.__table__.delete().where(
                    DecisionOutcome.decision_id.in_(select(TargetDecision.id).where(TargetDecision.run_id == run_id))
                )
            )
            session.commit()


def test_two_concurrent_snapshot_writers_reuse_the_same_artifact(engine, chain_on):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from sqlalchemy import event

    from qp.models.chain import ChainSnapshot

    _cleanup(engine)
    _calendar(engine, DAY)
    run_id = _run(engine)
    with Session(engine) as session:
        _register_snapshot_run(session, run_id, _decisions())
        session.commit()

    before_insert = Barrier(2)

    def synchronize(_conn, _cursor, statement, *_args):
        if statement.startswith("INSERT INTO signals.chain_snapshot ("):
            before_insert.wait(timeout=10)

    def generate(_):
        with Session(engine) as session:
            out = chain.build_snapshot(session, business_date=DAY, now=SNAPSHOT_AT)
            session.commit()
            return out

    event.listen(engine, "before_cursor_execute", synchronize)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(generate, range(2)))
        assert {out["reused"] for out in results} == {True, False}
        assert len({out["snapshot_id"] for out in results}) == 1
        with Session(engine) as session:
            assert session.scalar(select(func.count()).select_from(ChainSnapshot)) == 1
    finally:
        event.remove(engine, "before_cursor_execute", synchronize)
        _cleanup(engine)
