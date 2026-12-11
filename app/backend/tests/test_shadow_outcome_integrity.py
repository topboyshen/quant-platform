"""Natural-run shadow conflicts must be auditable without fabricating returns."""

import datetime as dt

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from test_m12_shadow import BENCHMARK, CODE, DAY, SESSIONS, FakeFetcher, bar

import qp.api.main  # noqa: F401
from qp.api.signals import shadow_samples
from qp.cli import _alembic_cfg
from qp.models.market import TradingDay
from qp.models.signals import EodRun, ShadowOutcome, ShadowSignal, TargetDecision
from qp.signals import shadow


@pytest.fixture()
def db(engine, monkeypatch):
    monkeypatch.setattr(shadow, "now_cst", lambda: dt.datetime.combine(SESSIONS[-1], dt.time(17)))
    with Session(engine) as session:
        # Leave other tests' records and schema intact when this transaction rolls back.
        session.execute(delete(ShadowSignal))
        for day in [DAY, *SESSIONS]:
            session.merge(TradingDay(origin="qp", date=day, is_open=True, source="test"))
        yield session


def record(db, day=DAY, *, reference=9.8, basis=None):
    started = dt.datetime.combine(day, dt.time(15, 30), dt.UTC)
    run = EodRun(
        decision_date=day,
        attempt_no=1,
        status="success",
        target_count=1,
        evaluated_count=1,
        failed_count=0,
        signal_count=1,
        blocked_signal_count=1,
        allowed_signal_count=0,
        started_at=started,
        finished_at=started + dt.timedelta(seconds=30),
        decision_outcome="blocked",
        reason_codes=[],
    )
    db.add(run)
    db.flush()
    db.add(
        TargetDecision(
            run_id=run.run_id,
            decision_date=day,
            code=CODE,
            data_status="ok",
            decision_state="blocked",
            risk_action="blocked",
            reason_code="macro_risk_blocked",
            raw_trigger_count=1,
            reference_close=reference,
            reference_price_basis=basis,
        )
    )
    db.flush()
    assert shadow.record(db, decision_date=day)["inserted"] == 1
    return db.scalars(select(ShadowSignal.id).where(ShadowSignal.source_run_id == run.run_id)).one()


def test_four_conflicts_store_all_seven_due_horizons_once_and_never_claim_returns(db):
    # Ages 5, 3, 2, 1 sessions. A fifth, same-day sample is not due.
    today = SESSIONS[4]
    ids = [record(db, day, reference=9.801) for day in (DAY, SESSIONS[1], SESSIONS[2], SESSIONS[3], today)]
    fetcher = FakeFetcher()
    out = shadow.collect(db, as_of=today, fetcher=fetcher)
    assert (out["checked"], out["failed"], out["inserted"]) == (4, 0, 7)
    assert out["uncertain"] == 7 and out["unfilled"] == 0
    assert shadow.collect(db, as_of=today, fetcher=fetcher)["inserted"] == 0
    rows = list(db.scalars(select(ShadowOutcome)))
    assert {(r.shadow_id, r.horizon_sessions) for r in rows} == {
        (sid, h) for sid, hs in zip(ids, ((1, 3, 5), (1, 3), (1,), (1,), ()), strict=True) for h in hs
    }
    for row in rows:
        assert row.fill_status == "uncertain" and row.fill_reason == "price_basis_conflict"
        assert row.details["reference_close"] == 9.801 and row.details["compared_close"] != 9.801
        assert row.details["return_role"] == "counterfactual_ungated" and row.details["executable"] is False
        assert row.details["evaluation_as_of"] == today.isoformat()
        assert all(getattr(row, k) is None for k in ("gross_return", "net_return", "benchmark_return", "excess_return"))
    data = shadow_samples(db=db, limit=20, offset=0)
    cells = [cell for item in data["rows"] for cell in item["outcomes"].values()]
    assert len(cells) == 7
    assert all(
        not c["executable"]
        and c["executable_net_return"] is None
        and not c["explanation"]["computed"]
        and c["explanation"]["reason_class"] == "price_basis_conflict"
        for c in cells
    )


def test_explicit_price_basis_mismatch_uses_bound_decision_even_at_same_close(db):
    record(db, basis="qfq")

    class RawFetcher(FakeFetcher):
        def get(self, code):
            result = super().get(code)
            result.price_basis = "raw" if code != BENCHMARK else "qfq"
            return result

    shadow.collect(db, as_of=SESSIONS[0], fetcher=RawFetcher())
    row = db.scalars(select(ShadowOutcome)).one()
    assert row.fill_status == "uncertain" and row.net_return is None
    assert row.details["conflict_kind"] == "explicit_price_basis_mismatch"
    assert (row.details["decision_price_basis"], row.details["series_price_basis"]) == ("qfq", "raw")


def test_queue_uncertainty_preserves_reason_and_stays_non_executable(db):
    record(db)
    fetcher = FakeFetcher()
    fetcher.bars[CODE][1] = bar(SESSIONS[0], open_=8.82, close=8.82)
    out = shadow.collect(db, as_of=SESSIONS[0], fetcher=fetcher)
    assert (out["failed"], out["inserted"]) == (0, 1)
    row = db.scalars(select(ShadowOutcome)).one()
    assert row.fill_status == "uncertain" and row.fill_reason == "queue_uncertain"
    assert row.net_return is None and row.details["executable"] is False


def test_shadow_migration_preserves_prior_rows_and_refuses_lossy_downgrade(db):
    sid = record(db, reference=9.801)
    db.add(ShadowOutcome(shadow_id=sid, horizon_sessions=1, fill_status="unfilled", fill_reason="test"))
    db.flush()
    scripts = ScriptDirectory.from_config(_alembic_cfg())
    migration = scripts.get_revision("0020").module
    with Operations.context(MigrationContext.configure(db.connection())):
        migration.downgrade()
        with pytest.raises(IntegrityError), db.begin_nested():
            db.add(
                ShadowOutcome(shadow_id=sid, horizon_sessions=3, fill_status="uncertain", fill_reason="queue_uncertain")
            )
            db.flush()
        migration.upgrade()
        assert shadow.collect(db, as_of=SESSIONS[2], fetcher=FakeFetcher())["inserted"] == 1
        for bad in (
            {"fill_status": "invented"},
            {"fill_status": "uncertain", "net_return": 0.0, "fill_reason": "price_basis_conflict"},
            {"fill_status": "uncertain"},
        ):
            with pytest.raises(IntegrityError), db.begin_nested():
                db.add(ShadowOutcome(shadow_id=sid, horizon_sessions=5, **bad))
                db.flush()
        with pytest.raises(RuntimeError, match="uncertain"):
            migration.downgrade()
        assert db.execute(
            select(ShadowOutcome.horizon_sessions, ShadowOutcome.fill_status).order_by(ShadowOutcome.horizon_sessions)
        ).all() == [(1, "unfilled"), (3, "uncertain")]


def test_storage_failure_rolls_back_only_one_sample_and_is_diagnosable(db, monkeypatch):
    broken = record(db)
    good = record(db, SESSIONS[0], reference=10.1)
    persist = shadow._persist

    def reject_one(session, rows):
        if rows[0]["decision_id"] == broken:
            # Let the first horizon insert, then raise a real PostgreSQL constraint error.
            rows[1]["fill_status"] = "invalid"
        return persist(session, rows)

    monkeypatch.setattr(shadow, "_persist", reject_one)
    out = shadow.collect(db, as_of=SESSIONS[3], fetcher=FakeFetcher())
    assert (out["failed"], out["inserted"]) == (1, 2)
    assert list(db.scalars(select(ShadowOutcome.shadow_id))) == [good, good]
    assert out["failures"] == [{"shadow_id": broken, "stage": "persist", "error": "IntegrityError"}]


def test_shadow_listing_distinguishes_missing_not_due_and_unknown_calendar(db, monkeypatch):
    from qp.signals import eod

    sid = record(db)
    db.add(ShadowOutcome(shadow_id=sid, horizon_sessions=1, fill_status="unfilled"))
    now = dt.datetime.combine(SESSIONS[2], dt.time(14, 30), dt.timezone(dt.timedelta(hours=8)))
    monkeypatch.setattr(eod, "now_cst", lambda: now)

    def listing():
        return shadow_samples(db=db, limit=10, offset=0)["rows"][0]

    assert listing()["missing_horizons"] == []
    now = now.replace(hour=17)
    assert listing()["missing_horizons"] == [3]
    assert set(listing()["outcomes"]) == {"1"}
    db.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.date == SESSIONS[1]))
    assert listing()["missing_horizons"] is None


@pytest.mark.parametrize("reason", ["\t\n", " \r\n\t ", "\u00a0", "\u2007\u202f", "\x1c\x1d\x1e\x1f\x85"])
def test_uncertain_reason_requires_non_whitespace_in_postgres(db, reason):
    sid = record(db)
    with pytest.raises(IntegrityError, match="ck_shadow_outcome_fill_status"), db.begin_nested():
        db.add(ShadowOutcome(shadow_id=sid, horizon_sessions=1, fill_status="uncertain", fill_reason=reason))
        db.flush()


def test_missing_shadow_record_counts_due_horizons_until_upstream_recovery(db):
    # Simulate a missed record job: the effective scheduled decision exists but its copy does not.
    sid = record(db)
    decision_id = db.get(ShadowSignal, sid).source_decision_id
    db.execute(delete(ShadowSignal).where(ShadowSignal.id == sid))
    feed = FakeFetcher()
    same_day = shadow.collect(db, as_of=DAY, fetcher=feed)
    assert same_day["ok"] and same_day["coverage"]["expected"] == 0
    missed = shadow.collect(db, as_of=SESSIONS[4], fetcher=feed)
    assert not missed["ok"] and missed["inserted"] == 0
    coverage = missed["coverage"]
    assert (coverage["expected"], coverage["recorded"], coverage["missing"]) == (3, 0, 3)
    assert coverage["oldest_missing_date"] == SESSIONS[0].isoformat()
    assert coverage["unrecorded_samples"] == 1 and coverage["unrecorded_decision_ids"] == [decision_id]
    assert db.scalar(select(ShadowSignal.id)) is None
    assert shadow.record(db, decision_date=DAY)["inserted"] == 1
    recovered = shadow.collect(db, as_of=SESSIONS[4], fetcher=feed)
    assert recovered["ok"] and recovered["inserted"] == 3 and recovered["coverage"]["missing"] == 0
    assert recovered["coverage"]["unrecorded_samples"] == 0 and not recovered["coverage"]["unrecorded_decision_ids"]


@pytest.mark.parametrize("requested", [SESSIONS[0], SESSIONS[1]], ids=["today", "future"])
def test_explicit_collector_date_cannot_persist_intraday_quote(db, monkeypatch, requested):
    from qp.signals import eod

    record(db)
    now = dt.datetime.combine(SESSIONS[0], dt.time(14, 59), eod.CST)
    feed = FakeFetcher()
    monkeypatch.setattr(shadow, "KlineFetcher", lambda **_: feed)
    monkeypatch.setattr(shadow, "now_cst", lambda: now)
    early = shadow.collect(db, as_of=requested)
    assert early["as_of"] == DAY.isoformat() and early["inserted"] == 0
    assert db.scalar(select(ShadowOutcome.id)) is None

    now = now.replace(hour=16, minute=15)
    feed.bars[CODE][1] = bar(SESSIONS[0], open_=10, close=10.24)
    closed = shadow.collect(db, as_of=requested)
    assert closed["as_of"] == SESSIONS[0].isoformat() and closed["inserted"] == 1
    assert float(db.scalars(select(ShadowOutcome.exit_price)).one()) == 10.24


def test_upstream_coverage_distinguishes_absent_copies_and_excludes_inactive_runs(db):
    # Two missing copies, a manual run, a superseded run and a valid pre-marker copy.
    rows = [db.get(ShadowSignal, record(db, day)) for day in (DAY, *SESSIONS[:4])]
    unrecorded = sorted(row.source_decision_id for row in rows[:2])
    db.get(EodRun, rows[2].source_run_id).details = {"batch_source": "manual"}
    db.add(EodRun(decision_date=rows[3].decision_date, attempt_no=2, status="failed"))
    legacy = rows[4]
    legacy.source_run_id = None
    db.execute(delete(ShadowSignal).where(ShadowSignal.id.in_([row.id for row in rows[:4]])))
    missing = {}
    coverage = shadow.outcome_coverage(db, as_of=SESSIONS[4], missing_by_id=missing)
    assert coverage["unrecorded_samples"] == 2 and coverage["unrecorded_decision_ids"] == unrecorded
    assert coverage["missing"] == coverage["expected"] == 3 + 2 + 1
    assert missing == {legacy.id: [1]}
    page = shadow.outcome_coverage(db, as_of=SESSIONS[4], sample_ids=[legacy.id])
    assert page["expected"] == 1 and page["unrecorded_samples"] == 0
