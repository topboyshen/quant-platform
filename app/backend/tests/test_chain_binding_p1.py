"""A result belongs to the originating EOD attempt, including during reconciliation."""

import datetime as dt

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_m4_eod import FakeFetcher, macro_ok, result, risk, weekly_cross_bars

from qp.market.kline import DailyBar
from qp.models.chain import ChainAttempt, ChainDecision, ChainOutcome
from qp.models.market import TradingDay
from qp.signals import chain_import
from qp.signals.eod import run_eod
from qp.signals.outcomes import evaluate_pending, reconcile_recorded
from qp.signals.universe import Target

CODE = "512890"
BARS = weekly_cross_bars(offset_days=5 * 364 + 63)
DAY = BARS[-1].date
SESSIONS = [DAY + dt.timedelta(days=i) for i in range(1, 29) if (DAY + dt.timedelta(days=i)).weekday() < 5]


@pytest.fixture
def session(engine, monkeypatch):
    monkeypatch.setenv("QP_RECORD_CHAIN", "1")
    with Session(engine) as session:
        for day in [DAY, *SESSIONS]:
            session.merge(TradingDay(origin="qp", date=day, is_open=True, source="test"))
        session.flush()
        yield session


def _bar(price):
    return DailyBar(DAY, price, price, price, price, 100)


def _run(session, source, price):
    out = run_eod(
        session,
        decision_date=DAY,
        fetcher=FakeFetcher({CODE: result([*BARS[:-1], _bar(price)])}),
        macro_slice=macro_ok(DAY),
        risk_state=risk(),
        targets=[Target(CODE, "test", "test")],
        batch_source=source,
    )
    assert out["status"] == "success"
    return out["run_id"]


def _collect(session, price, *, reconcile=False, dry_run=False):
    prices = [_bar(price), *(DailyBar(d, 12.5, 13, 12.5, 12.9, 1000) for d in SESSIONS)]
    benchmark = [DailyBar(d, 1, 1, 1, 1, 1000) for d in SESSIONS]
    fn = reconcile_recorded if reconcile else evaluate_pending
    summary = fn(
        session,
        decision_date=DAY,
        as_of=SESSIONS[-1],
        fetcher=FakeFetcher({CODE: result(prices), "510300": result(benchmark)}),
        **({"dry_run": dry_run} if reconcile else {}),
    )
    assert summary["failed"] == 0
    return summary


def _latest(session, run_id, origin="native"):
    attempt = session.scalars(
        select(ChainAttempt)
        .join(ChainDecision)
        .where(ChainAttempt.run_id == run_id, ChainDecision.code == CODE, ChainDecision.origin == origin)
    ).one()
    row = session.scalar(
        select(ChainOutcome)
        .where(ChainOutcome.decision_uid == attempt.decision_uid, ChainOutcome.horizon_sessions == 20)
        .order_by(ChainOutcome.revision.desc())
    )
    return row.revision, row.result_state, row.source_attempt_id == attempt.attempt_id


def test_pending_does_not_replace_timer_return_with_manual_conflict(session):
    timer = _run(session, "timer", 12.5)
    assert _collect(session, 12.5)["inserted"] == 5
    manual = _run(session, "manual", 12.6)
    assert _collect(session, 12.5)["inserted"] == 5
    assert _latest(session, timer) == (2, "matured", True)
    assert _latest(session, manual) == (2, "invalid", True)
    assert _collect(session, 12.5)["inserted"] == 0


def test_reconcile_corrects_only_the_matching_manual_batch(session):
    manual = _run(session, "manual", 12.6)
    assert _collect(session, 12.6)["inserted"] == 5
    timer = _run(session, "timer", 12.5)
    assert _collect(session, 12.5)["inserted"] == 5
    assert _collect(session, 12.5, reconcile=True)["revised"] == 5
    assert _latest(session, manual) == (3, "invalid", True)
    assert _latest(session, timer) == (2, "matured", True)
    assert _collect(session, 12.5, reconcile=True)["revised"] == 0


def test_missing_attempt_never_falls_back_to_same_code_and_date(session, monkeypatch):
    timer = _run(session, "timer", 12.5)
    _collect(session, 12.5)
    with monkeypatch.context() as patch:
        patch.setenv("QP_RECORD_CHAIN", "0")
        _run(session, "manual", 12.6)
    assert _collect(session, 12.5)["inserted"] == 5
    assert _collect(session, 12.5, reconcile=True)["revised"] == 0
    assert _latest(session, timer) == (2, "matured", True)


def test_imported_attempt_is_bound_even_with_a_later_timer_batch(session, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setenv("QP_RECORD_CHAIN", "0")
        legacy = _run(session, "manual", 12.6)
        assert _collect(session, 12.6)["inserted"] == 5
    chain_import.import_history(session, since=DAY, apply=True)
    timer = _run(session, "timer", 12.5)
    _collect(session, 12.5)
    _collect(session, 12.5, reconcile=True)
    assert _latest(session, legacy, origin="migrated_v1") == (2, "invalid", True)
    assert _latest(session, timer) == (2, "matured", True)


def test_same_batch_retry_publishes_only_canonical_attempt_once(session):
    _run(session, "timer", 12.6)
    retry = _run(session, "timer", 12.5)
    assert _latest(session, retry) == (2, "pending_maturity", True)
    assert _collect(session, 12.5)["inserted"] == 10
    assert _latest(session, retry) == (3, "matured", True)
    assert _collect(session, 12.5, reconcile=True)["revised"] == 0
    assert _latest(session, retry) == (3, "matured", True)


def test_import_before_maturity_can_publish_first_result(session, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setenv("QP_RECORD_CHAIN", "0")
        legacy = _run(session, "manual", 12.5)
    chain_import.import_history(session, since=DAY, apply=True)
    assert _collect(session, 12.5)["inserted"] == 5
    assert _latest(session, legacy, origin="migrated_v1") == (1, "matured", True)
    assert _collect(session, 12.5, reconcile=True)["revised"] == 0


def test_import_of_native_decision_does_not_redirect_native_corrections(session):
    timer = _run(session, "timer", 12.5)
    _collect(session, 12.5)
    chain_import.import_history(session, since=DAY, apply=True)
    assert _collect(session, 12.6, reconcile=True)["revised"] == 5
    assert _latest(session, timer) == (3, "invalid", True)
    assert _latest(session, timer, origin="migrated_v1") == (1, "matured", False)


def test_missing_forward_calendar_at_eod_is_filled_at_collection(session):
    from sqlalchemy import delete

    session.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.date > DAY))
    _run(session, "timer", 12.5)
    session.add_all(TradingDay(origin="qp", date=day, is_open=True, source="test") for day in SESSIONS)
    _collect(session, 12.5)
    expected = session.scalar(
        select(ChainOutcome.expected_maturity_date)
        .join(ChainDecision)
        .where(ChainDecision.trade_date == DAY, ChainOutcome.horizon_sessions == 20, ChainOutcome.revision == 2)
    )
    assert expected == SESSIONS[-1]


def test_recomputing_unattributed_native_revision_rebinds_it_once(session):
    from qp.signals import chain

    timer = _run(session, "timer", 12.5)
    _collect(session, 12.5)
    previous = (
        session.execute(
            select(ChainOutcome.__table__)
            .join(ChainDecision)
            .where(ChainDecision.trade_date == DAY, ChainOutcome.horizon_sessions == 20, ChainOutcome.revision == 2)
        )
        .mappings()
        .one()
    )
    values = dict(previous)
    values.update(
        outcome_uid=chain._uid("oc_", {"decision_uid": previous["decision_uid"], "horizon": 20, "revision": 3}),
        revision=3,
        source_attempt_id=None,
    )
    session.add(ChainOutcome(**values))
    session.flush()
    assert _collect(session, 12.5, reconcile=True)["revised"] == 1
    assert _latest(session, timer) == (4, "matured", True)
    assert _collect(session, 12.5, reconcile=True)["revised"] == 0


def test_ambiguous_native_attempts_are_quarantined(session):
    from qp.models.signals import EodRun, TargetDecision
    from qp.signals import chain

    run_id = _run(session, "timer", 12.5)
    decision = session.execute(select(TargetDecision.__table__).where(TargetDecision.run_id == run_id)).mappings().one()
    chain.register_run(
        session, run=session.get(EodRun, run_id), decisions=[dict(decision)], run_status="success", source="manual"
    )
    assert _collect(session, 12.5)["chain_unavailable"] == 5
    assert _collect(session, 12.5, reconcile=True)["unavailable"] == 5
    revisions = session.scalars(
        select(ChainOutcome.revision)
        .join(ChainDecision)
        .where(ChainDecision.trade_date == DAY, ChainOutcome.horizon_sessions == 20)
    ).all()
    assert revisions == [1, 1]


def test_retry_has_its_own_pending_and_expires_exactly_once(session):
    from qp.signals import chain

    _run(session, "timer", 12.6)
    retry = _run(session, "timer", 12.5)
    as_of = SESSIONS[-1] + dt.timedelta(days=1)
    chain.reconcile_expired(session, as_of=as_of)
    assert _latest(session, retry) == (3, "expired_uncollected", True)
    assert chain.reconcile_expired(session, as_of=as_of) == 0
    assert _latest(session, retry) == (3, "expired_uncollected", True)


def test_partial_rerun_cannot_inherit_successful_eligibility(session, monkeypatch):
    from qp.models.signals import EodRun, TargetDecision
    from qp.signals import chain

    first = _run(session, "timer", 12.6)
    with monkeypatch.context() as patch:
        patch.setenv("QP_RECORD_CHAIN", "0")
        partial = _run(session, "timer", 12.5)
    run = session.get(EodRun, partial)
    run.status = "partial"
    run.started_at = run.finished_at = dt.datetime.combine(DAY, dt.time(15, 45), tzinfo=chain.CST)
    decision = (
        session.execute(select(TargetDecision.__table__).where(TargetDecision.run_id == partial)).mappings().one()
    )
    out = chain.register_run(session, run=run, decisions=[dict(decision)], run_status="partial")
    assert out["eligible"] == 0
    assert _latest(session, first) == (1, "pending_maturity", True)


def test_reconcile_repairs_pre_fix_retry_without_a_pending_revision(session, monkeypatch):
    from qp.signals import chain_writer

    first = _run(session, "timer", 12.6)
    with monkeypatch.context() as patch:
        # Recreate a pre-fix chain. The old writer only created pending rows
        # for the first run, while collection still persisted both decisions.
        patch.setattr(chain_writer, "_materialise_outcomes", lambda *_args, **_kwargs: 0)
        retry = _run(session, "timer", 12.5)
        patch.setenv("QP_RECORD_CHAIN", "0")
        assert _collect(session, 12.5)["inserted"] == 10
    assert _collect(session, 12.5, reconcile=True, dry_run=True)["would_revise"] == 5
    assert _latest(session, first) == (1, "pending_maturity", True)
    assert _collect(session, 12.5, reconcile=True)["revised"] == 5
    assert _latest(session, retry) == (2, "matured", True)
    assert _collect(session, 12.5, reconcile=True)["revised"] == 0


def test_reconciliation_of_imported_timer_restores_only_latest_verified_fill(session, monkeypatch):
    from qp.signals import chain, watchdog

    as_of = max(SESSIONS[-1], dt.datetime.now(chain.CST).date()) + dt.timedelta(days=1)
    with monkeypatch.context() as patch:
        patch.setenv("QP_RECORD_CHAIN", "0")
        timer = _run(session, "timer", 12.5)
        assert _collect(session, 12.5)["inserted"] == 5
    original = watchdog.outcome_summary(session, as_of=as_of)
    assert original["sample_size"] == 1
    chain_import.import_history(session, since=DAY, apply=True)
    assert watchdog.outcome_summary(session, as_of=as_of) == original
    assert _collect(session, 12.6, reconcile=True)["revised"] == 5
    assert watchdog.outcome_summary(session, as_of=as_of)["sample_size"] == 0
    assert _collect(session, 12.5, reconcile=True)["revised"] == 5
    assert _latest(session, timer, origin="migrated_v1") == (3, "matured", True)
    assert watchdog.outcome_summary(session, as_of=as_of) == original
