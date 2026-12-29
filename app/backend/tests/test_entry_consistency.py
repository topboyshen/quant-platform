"""One purchase across horizons, including republished quotes and concurrent writers."""

import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from test_signal_data_quality import DAY, ENTRY, EXIT, ONE, _at, _batch, _review, _revise
from test_signal_data_quality import db as db  # noqa: F401

from qp.jobs import signals as jobs
from qp.market.kline import DailyBar, KlineResult
from qp.models.chain import ChainOutcome
from qp.models.signals import DecisionOutcome, ShadowOutcome, TargetDecision
from qp.signals import acceptance, chain, chain_import, outcome_explain, shadow, watchdog
from qp.signals.chain_writer import current_outcome_entries
from qp.signals.entry_basis import entry_conflict
from qp.signals.outcomes import HORIZONS, evaluate_pending, reconcile_recorded

DAYS = [DAY + ONE * i for i in range(1, 29) if (DAY + ONE * i).weekday() < 5]


class Quotes:
    def __init__(self, sealed, *, barrier=None, missing=None):
        self.sealed = sealed
        self.barrier = barrier
        self.missing = missing

    def get(self, code):
        bars = [DailyBar(d, 1, 1, 1, 1, 1000) for d in [DAY, *DAYS]]
        if code != "510300":
            if self.barrier:
                self.barrier.wait(timeout=10)
            bars[1] = DailyBar(ENTRY, 1.1, 1.1, 1.1 if self.sealed else 1, 1.1, 1000)
        return KlineResult([b for b in bars if b.date != self.missing], "test", price_basis="raw")


def setup_decision(session, kind, monkeypatch):
    monkeypatch.setenv("QP_RECORD_CHAIN", "1" if kind == "chain" else "0")
    monkeypatch.setattr(shadow, "now_cst", lambda: _at(EXIT))
    run = _batch(session, source="timer" if kind == "chain" else "unchained")
    decision = session.scalars(select(TargetDecision).where(TargetDecision.run_id == run.run_id)).one()
    if kind == "shadow":
        decision.decision_state = decision.risk_action = "blocked"
        session.flush()
        assert shadow.record(session, decision_date=DAY)["inserted"] == 1
    return decision


def collect(session, kind, day, fetcher):
    if kind == "shadow":
        return shadow.collect(session, as_of=day, fetcher=fetcher)
    return evaluate_pending(session, decision_date=DAY, as_of=day, fetcher=fetcher)


def records(session, kind):
    model = ShadowOutcome if kind == "shadow" else DecisionOutcome
    return list(session.scalars(select(model).order_by(model.horizon_sessions)))


@pytest.mark.parametrize("kind", ["shadow", "raw", "chain"])
@pytest.mark.parametrize("first,second", [(False, False), (True, True), (True, False), (False, True)])
def test_same_open_republished_low(db, monkeypatch, kind, first, second):
    decision = setup_decision(db, kind, monkeypatch)
    assert collect(db, kind, ENTRY, Quotes(first))["inserted"] == 1
    retry = collect(db, kind, EXIT, Quotes(second))
    if first != second:
        assert not retry["ok"] and retry["inserted"] == 0
        assert [g["horizon"] for g in retry["data_gaps"]] == [3, 5, 10, 20]
        assert {g["reason"] for g in retry["data_gaps"]} == {"target_entry_conflict"}
        assert len(records(db, kind)) == 1
        if kind == "chain":
            uid = chain.outcome_binding(db, decision).decision_uid
            assert current_outcome_entries(db, uid)[20]["execution_state"] != "filled"
        retry = collect(db, kind, EXIT, Quotes(first))
    assert retry["ok"] and retry["inserted"] == 4
    assert collect(db, kind, EXIT, Quotes(first))["inserted"] == 0
    rows = records(db, kind)
    assert [r.horizon_sessions for r in rows] == list(HORIZONS)
    assert not entry_conflict(rows)
    assert all((r.net_return is None) == first for r in rows)
    if kind == "chain":
        uid = chain.outcome_binding(db, decision).decision_uid
        assert not entry_conflict(current_outcome_entries(db, uid).values())


def test_reconciliation_cannot_partially_reverse_entry(db, monkeypatch):
    decision = setup_decision(db, "chain", monkeypatch)
    assert collect(db, "chain", EXIT, Quotes(False))["inserted"] == 5
    uid = chain.outcome_binding(db, decision).decision_uid
    history = current_outcome_entries(db, uid)
    before = [row.id for row in records(db, "chain")]
    kwargs = dict(decision_date=DAY, as_of=EXIT)
    for dry in (True, False):
        result = reconcile_recorded(db, **kwargs, dry_run=dry, fetcher=Quotes(True, missing=EXIT))
        assert not result["ok"] and result["revised"] == result["would_revise"] == 0
        assert current_outcome_entries(db, uid) == history
    assert reconcile_recorded(db, **kwargs, fetcher=Quotes(True))["revised"] == 5
    assert reconcile_recorded(db, **kwargs, fetcher=Quotes(True))["revised"] == 0
    updated = current_outcome_entries(db, uid)
    assert all(r["fill_reason"] == "limit_up_no_executable_liquidity" for r in updated.values())
    assert all(updated[h]["revision"] == history[h]["revision"] + 1 for h in HORIZONS)
    assert [row.id for row in records(db, "chain")] == before
    assert all(row.fill_status == "filled" for row in records(db, "chain"))


def test_conflict_with_effective_revision_blocks_raw_insert(db, monkeypatch):
    decision = setup_decision(db, "chain", monkeypatch)
    collect(db, "chain", ENTRY, Quotes(False))
    assert reconcile_recorded(db, decision_date=DAY, as_of=ENTRY, fetcher=Quotes(True))["revised"] == 1
    # Either series now disagrees with one of the two independent ledgers.
    for flag in (True, False):
        out = collect(db, "chain", EXIT, Quotes(flag))
        assert not out["ok"] and out["inserted"] == 0
        assert out["data_gaps"][0]["reason"] == "target_entry_conflict"
    assert len(records(db, "chain")) == 1
    uid = chain.outcome_binding(db, decision).decision_uid
    assert current_outcome_entries(db, uid)[1]["execution_state"] == "unfilled"
    assert reconcile_recorded(db, decision_date=DAY, as_of=ENTRY, fetcher=Quotes(False))["revised"] == 1
    assert collect(db, "chain", EXIT, Quotes(False))["inserted"] == 4


def test_existing_contradiction_excluded_only_after_visible(db):
    run = _batch(db)
    _revise(db, run)
    db.flush()
    t20 = db.scalars(select(ChainOutcome).where(ChainOutcome.result_state == "matured")).one()
    # Simulate a pre-upgrade row. The normal writer must reject this now.
    rejection = {"fill_status": "unfilled", "entry_date": ENTRY, "fill_reason": "limit_up_no_executable_liquidity"}
    assert not chain.append_outcome_revision(
        db,
        decision_uid=t20.decision_uid,
        source_attempt_id=t20.source_attempt_id,
        horizon=1,
        row=rejection,
        as_of=EXIT,
        expected=ENTRY,
    )
    db.add(
        ChainOutcome(
            outcome_uid="bad-entry-fixture",
            decision_uid=t20.decision_uid,
            source_attempt_id=t20.source_attempt_id,
            horizon_sessions=1,
            revision=2,
            execution_state="unfilled",
            result_state="invalid",
            entry_date=ENTRY,
            fill_reason=rejection["fill_reason"],
            invalid_reason=rejection["fill_reason"],
            source_kind="native",
            expected_maturity_date=ENTRY,
            evaluation_as_of=EXIT,
            created_at=_at(EXIT + ONE),
        )
    )
    db.flush()
    assert _review(db, EXIT)["events"]["matured_t20_events"] == 1
    assert _review(db, EXIT + ONE)["events"]["matured_t20_events"] == 0
    assert watchdog.outcome_summary(db, as_of=EXIT + ONE)["sample_size"] == 0
    summary = collect(db, "chain", EXIT + ONE, Quotes(False))
    assert not summary["ok"] and summary["entry_conflicts"] == 1


def test_fully_settled_conflict_and_append_only_repair(db, monkeypatch):
    decision = setup_decision(db, "chain", monkeypatch)
    assert collect(db, "chain", EXIT, Quotes(False))["inserted"] == 5
    uid = chain.outcome_binding(db, decision).decision_uid
    prior = current_outcome_entries(db, uid)[1]
    db.add(
        ChainOutcome(
            outcome_uid="contradiction-pre-upgrade",
            decision_uid=uid,
            source_attempt_id=prior["source_attempt_id"],
            horizon_sessions=1,
            revision=prior["revision"] + 1,
            execution_state="unfilled",
            result_state="invalid",
            entry_date=ENTRY,
            fill_reason="limit_up_no_executable_liquidity",
            invalid_reason="limit_up_no_executable_liquidity",
            source_kind="native",
            expected_maturity_date=ENTRY,
            evaluation_as_of=EXIT,
            created_at=_at(EXIT),
        )
    )
    db.flush()

    def check():
        result = acceptance.evaluate(db, DAY, today=EXIT)
        return next(c for c in result["checks"] if c["id"] == "A7_outcomes")

    before = check()
    assert before["status"] == "FAIL"
    assert before["metrics"]["actual"] == before["metrics"]["expected"] == 5
    assert before["metrics"]["entry_conflict_ids"] == [decision.id]
    summary = collect(db, "chain", EXIT, Quotes(False))
    assert not summary["ok"] and summary["entry_conflict_ids"] == [decision.id] and not summary["checked"]
    assert reconcile_recorded(db, decision_date=DAY, as_of=EXIT, fetcher=Quotes(False))["revised"] == 1
    assert collect(db, "chain", EXIT, Quotes(False))["ok"]
    assert check()["status"] == "PASS"


@pytest.mark.parametrize("field", ["failed", "chain_unavailable", "data_gap_count", "waiting_data", "entry_conflicts"])
def test_task_exposes_incomplete_results(engine, monkeypatch, field):
    monkeypatch.setattr(jobs, "evaluate_pending", lambda *_a, **_k: {"benchmark_ok": True, field: 1})
    assert not jobs.outcomes_job(type("Context", (), {"engine": engine})())["ok"]


@pytest.fixture
def isolated_engine(engine, monkeypatch):
    """Allow real commits from two connections without touching other fixtures."""
    import uuid

    import pgserver
    from alembic import command

    from qp import db as database
    from qp.cli import _alembic_cfg

    server = pgserver.get_server(engine.url.query["host"], cleanup_mode=None)
    name = f"entry_{uuid.uuid4().hex}"
    server.psql(f"CREATE DATABASE {name}")
    isolated = create_engine(engine.url.set(database=name))
    try:
        with monkeypatch.context() as patch:
            patch.setattr(database, "get_engine", lambda: isolated)
            command.upgrade(_alembic_cfg(), "head")
        yield isolated
    finally:
        isolated.dispose()
        server.psql(f"DROP DATABASE {name}")


@pytest.mark.parametrize("kind", ["shadow", "raw", "chain"])
def test_concurrent_republication(isolated_engine, monkeypatch, kind):
    from qp.models.market import TradingDay

    with Session(isolated_engine) as s:
        s.add_all(TradingDay(origin="qp", date=d, is_open=True, source="test") for d in [DAY, *DAYS])
        setup_decision(s, kind, monkeypatch)
        s.commit()
    barrier = Barrier(2)

    def worker(sealed):
        with Session(isolated_engine) as s:
            result = collect(s, kind, ENTRY if sealed else DAYS[2], Quotes(sealed, barrier=barrier))
            s.commit()
            return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, [True, False]))
    assert sum(r["ok"] for r in results) == 1
    assert any(g["reason"] == "target_entry_conflict" for r in results for g in r["data_gaps"])
    with Session(isolated_engine) as s:
        rows = records(s, kind)
        assert rows and not entry_conflict(rows)


@pytest.mark.parametrize("kind", ["shadow", "raw", "chain"])
def test_sealed_exit_does_not_revoke_entry(db, monkeypatch, kind):
    setup_decision(db, kind, monkeypatch)
    assert collect(db, kind, ENTRY, Quotes(False))["inserted"] == 1

    class SealedExit(Quotes):
        def get(self, code):
            result = super().get(code)
            if code != "510300":
                result.bars[3] = DailyBar(DAYS[2], 0.9, 0.9, 0.9, 0.9, 1000)
            return result

    assert collect(db, kind, DAYS[2], SealedExit(False))["ok"]
    first, third = records(db, kind)
    assert first.fill_status == "filled" and third.fill_reason == "limit_down_no_executable_liquidity"
    assert third.net_return is None and third.entry_price == first.entry_price


def test_archived_raw_rejection_is_not_an_executable_sibling(db, monkeypatch):
    import qp.api.main  # noqa: F401
    from qp.api.signals import outcomes

    setup_decision(db, "raw", monkeypatch)
    collect(db, "raw", EXIT, Quotes(False))
    first = records(db, "raw")[0]
    first.fill_status, first.fill_reason = "unfilled", "limit_up_no_executable_liquidity"
    first.entry_price = first.net_return = None
    db.flush()
    summary = collect(db, "raw", EXIT, Quotes(False))
    assert not summary["ok"] and summary["entry_conflict_ids"] == [first.decision_id] and not summary["checked"]
    (row,) = outcomes(db=db, limit=1, offset=0)["rows"]
    assert row["horizon_sessions"] == 20 and row["entry_basis"]["status"] == "conflict"
    assert row["net_return"] is not None and row["executable_net_return"] is None
    assert not row["executable"]
    assert not row["explanation"]["executable"]
    report = outcome_explain.report(db, sources=["decision_outcome"], limit=1)
    assert report["sources"][0]["rows"][0]["explanation"] == row["explanation"]
    as_of = max(EXIT, dt.datetime.now(chain.CST).date()) + ONE
    assert watchdog.outcome_summary(db, as_of=as_of)["sample_size"] == 0


def test_history_import_rejects_conflicting_sources(db, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from qp import cli
    from qp import db as database

    decision = setup_decision(db, "raw", monkeypatch)
    collect(db, "raw", EXIT, Quotes(False))
    first = records(db, "raw")[0]
    first.fill_status, first.fill_reason = "unfilled", "limit_up_no_executable_liquidity"
    first.entry_price = first.net_return = None
    db.flush()
    monkeypatch.setenv("QP_RECORD_CHAIN", "1")
    monkeypatch.setattr(database, "session_scope", lambda: nullcontext(db))
    for apply in (False, True):
        result = chain_import.import_history(db, apply=apply, since=DAY)
        assert result["ok"] is False and result["entry_conflict_ids"] == [decision.id]
        assert result["new_outcomes"] == 0 and result["source_outcomes"] == 5
        assert cli.cmd_chain_import_history(SimpleNamespace(apply=apply, since=DAY.isoformat())) == 1
    assert db.scalars(select(ChainOutcome)).first() is None
    assert len(records(db, "raw")) == 5


def test_import_job_does_not_overwrite_conflict_status(engine, monkeypatch):
    monkeypatch.setenv("QP_RECORD_CHAIN", "1")
    monkeypatch.setattr(chain_import, "import_history", lambda *_a, **_k: {"ok": False, "entry_conflicts": 1})
    assert not jobs.chain_import_history_job(type("Context", (), {"engine": engine})())["ok"]


def test_history_import_checks_new_horizons_against_effective_revision(db, monkeypatch):
    decision = setup_decision(db, "raw", monkeypatch)
    collect(db, "raw", ENTRY, Quotes(False))
    assert chain_import.import_history(db, apply=True, since=DAY)["new_outcomes"] == 1
    binding = chain.outcome_binding(db, decision)
    assert chain.append_outcome_revision(
        db,
        decision_uid=binding.decision_uid,
        source_attempt_id=binding.attempt_id,
        horizon=1,
        row={"fill_status": "unfilled", "entry_date": ENTRY, "fill_reason": "limit_up_no_executable_liquidity"},
        expected=ENTRY,
        as_of=ENTRY,
    )
    assert collect(db, "raw", EXIT, Quotes(False))["inserted"] == 4
    for apply in (False, True):
        result = chain_import.import_history(db, apply=apply, since=DAY)
        assert not result["ok"] and result["entry_conflict_ids"] == [decision.id]
        assert result["new_outcomes"] == 0
    assert list(current_outcome_entries(db, binding.decision_uid)) == [1]


def test_fully_settled_shadow_conflict_blocks_coverage(db, monkeypatch):
    setup_decision(db, "shadow", monkeypatch)
    collect(db, "shadow", EXIT, Quotes(False))
    first = records(db, "shadow")[0]
    first.fill_status, first.fill_reason = "unfilled", "limit_up_no_executable_liquidity"
    first.entry_price = first.net_return = None
    db.flush()
    summary = collect(db, "shadow", EXIT, Quotes(False))
    assert summary["coverage"]["missing"] == 0 and not summary["ok"]
    assert summary["coverage"]["entry_conflict_ids"] == [first.shadow_id]
