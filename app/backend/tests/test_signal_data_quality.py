"""Check weekly signal diagnostics from observations available at the Shanghai cutoff."""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session
from test_m4_eod import FakeFetcher
from test_m4_eod import result as kline_result

from qp.market.kline import DailyBar
from qp.models.chain import ChainAttempt, ChainDecision, ChainOutcome
from qp.models.market import TradingDay
from qp.models.ops import JobRun
from qp.models.signals import DecisionOutcome, EodRun, RiskSnapshot, TargetDecision
from qp.signals import attribution, chain, data_quality
from qp.signals.outcome_core import evaluate_decision
from qp.signals.outcomes import evaluate_pending, reconcile_recorded

DAY = dt.date(2026, 11, 13)
ENTRY = dt.date(2026, 11, 16)
EXIT = dt.date(2026, 12, 11)
ONE = dt.timedelta(days=1)


def test_daily_and_weekly_events_use_the_source_date():
    raw = {"signal_type": "volume_breakout_ma60", "detail": {"data_date": str(DAY)}}
    decision = {"trade_date": DAY, "code": "A", "raw_trigger_count": 1, "raw_signals": [raw]}
    assert data_quality._event_keys(decision) == {("A", "volume_breakout_ma60", str(DAY))}
    decision["trade_date"] = DAY + ONE
    assert not data_quality._event_keys(decision)
    raw["signal_type"] = "weekly_macd_golden_cross"
    assert data_quality._event_keys(decision) == {("A", "weekly_macd_golden_cross", str(DAY))}
    raw["data_date"] = str(DAY + ONE)
    assert not data_quality._event_keys(decision)


def _at(day, hour=16):
    return dt.datetime.combine(day, dt.time(hour), tzinfo=chain.CST)


@pytest.fixture
def db(engine, monkeypatch):
    monkeypatch.setenv("QP_RECORD_CHAIN", "1")
    with Session(engine) as session:
        # Everything, including truncation, is rolled back on fixture teardown.
        session.execute(text("TRUNCATE signals.chain_policy, signals.chain_universe CASCADE"))
        session.execute(delete(EodRun))
        session.execute(delete(JobRun))
        session.execute(delete(TradingDay).where(TradingDay.origin == "qp"))
        session.add_all(
            TradingDay(origin="qp", date=day, is_open=True, source="fixture")
            for day in (DAY + k * ONE for k in range(-10, 60))
            if day.weekday() < 5
        )
        yield session


def _acceptance(db, day=DAY, *, status="succeeded", finish=None, run=None, trigger="timer", quality="natural"):
    evidence = {"ok": status == "succeeded", "date": day.isoformat(), "run_quality": quality}
    if run:
        evidence["checks"] = [{"id": "A1_run", "status": "PASS", "metrics": {"run_id": run.run_id}}]
    job = JobRun(
        job_name="signals.acceptance",
        status=status,
        trigger=trigger,
        started_at=_at(day, 17) + dt.timedelta(minutes=50),
        finished_at=finish or _at(day, 18),
    )
    db.add(job)
    db.flush()
    evidence.update(
        formal_evaluation=trigger == "timer",
        evaluation_run_id=job.id,
        generated_at=job.finished_at.isoformat(),
        verdict="PASS" if status == "succeeded" else "FAIL",
    )
    if quality == "retry_recovered":
        evidence["delivery"] = {
            "execution_source": "scheduled",
            "send_execution_source": "scheduled",
            "recovery": "retry",
            "message_id": 100,
            "last_ok_at": _at(day, 17).isoformat(),
        }
    job.result = evidence


def _batch(
    db,
    *,
    day=DAY,
    count=1,
    source="timer",
    attempt=1,
    signal_day=None,
    macro_missing=False,
    split="live_oos",
    finish=None,
    state="allowed",
):
    started = _at(day) + dt.timedelta(minutes=attempt)
    run = EodRun(
        decision_date=day,
        attempt_no=attempt,
        status="success",
        legacy_run_id="legacy-1" if source == "legacy" else None,
        target_count=count,
        evaluated_count=count,
        started_at=started,
        finished_at=finish or started,
    )
    db.add(run)
    db.flush()
    db.add(
        RiskSnapshot(
            run_id=run.run_id,
            decision_at=started,
            level="critical" if macro_missing else "ok",
            values={} if macro_missing else {"vix": 17.0},
            missing_fields=sorted(data_quality.MACRO_FIELDS) if macro_missing else [],
        )
    )
    rows = []
    for i in range(count):
        row = dict(
            code=f"C{i:03d}",
            decision_state=state,
            data_status="ok",
            validation_split=split,
            risk_action="allowed" if state == "allowed" else "not_applicable",
            reason_code="signal_allowed",
            reference_close=1.0,
            raw_trigger_count=int(state == "allowed"),
            raw_signals=[
                {"signal_type": "weekly_macd_golden_cross", "detail": {"data_date": (signal_day or day).isoformat()}}
            ]
            if state == "allowed"
            else [],
        )
        rows.append(row)
        db.add(TargetDecision(run_id=run.run_id, decision_date=day, **row))
    db.flush()
    if source in {"timer", "manual"}:
        chain.register_run(db, run=run, run_status=run.status, decisions=rows, source=source, now=run.finished_at)
    return run


def _revise(
    db, run, *, collected=None, revision=2, invalid=False, negative=False, unbound=False, as_of=None, exit_date=None
):
    days = list(
        db.scalars(
            select(TradingDay.date)
            .where(TradingDay.origin == "qp", TradingDay.is_open.is_(True), TradingDay.date > run.decision_date)
            .order_by(TradingDay.date)
            .limit(20)
        )
    )
    end = days[-1]
    stock = [DailyBar(run.decision_date, 1, 1, 1, 1, 1000)] + [
        DailyBar(d, 1, 1.1, 0.9, 0.95 if negative else 1.05, 1000) for d in days
    ]
    bench = [DailyBar(d, 1, 1, 1, 1, 1000) for d in days]
    attempts = dict(
        db.execute(
            select(ChainDecision.code, ChainAttempt).join(ChainAttempt).where(ChainAttempt.run_id == run.run_id)
        ).all()
    )
    for decision in db.scalars(select(TargetDecision).where(TargetDecision.run_id == run.run_id)):
        result = evaluate_decision(
            dict(decision_id=decision.id, decision_date=run.decision_date, reference_close=1.0),
            code_bars=stock,
            benchmark_bars=bench,
            as_of=end,
            sessions=days,
        )[-1]
        assert result["horizon_sessions"] == 20 and result["exit_date"] == end
        if revision == 2:
            db.add(DecisionOutcome(**{k: v for k, v in result.items() if k != "evaluation_as_of"}))
        if decision.code not in attempts:
            continue
        attempt = attempts[decision.code]
        db.add(
            ChainOutcome(
                outcome_uid=f"oc_fixture_{decision.id}_{revision}",
                decision_uid=attempt.decision_uid,
                source_attempt_id=None if unbound else attempt.attempt_id,
                horizon_sessions=20,
                revision=revision,
                expected_maturity_date=end,
                evaluation_as_of=as_of or end,
                created_at=collected or _at(end),
                execution_state="unfilled" if invalid else "filled",
                result_state="invalid" if invalid else "matured",
                invalid_reason="price_basis_conflict" if invalid else None,
                source_kind="native",
                entry_date=days[0],
                exit_date=exit_date or end,
                net_return=None if invalid else result["net_return"],
                excess_return=None if invalid else result["excess_return"],
                revision_reason="correction",
            )
        )
    db.flush()


def _review(db, day=EXIT):
    db.flush()
    return data_quality.review(db, as_of=day)


def test_recorded_returns_and_exit_dates_are_descriptive(db):
    run = _batch(db, count=30)
    _acceptance(db, run=run)
    _revise(db, run)
    result = _review(db)
    assert set(result) == {"issues", "events", "missing_fields"}
    assert result["issues"] == []
    sample = result["events"]
    assert sample["live_allowed_decisions"] == sample["live_allowed_events"] == sample["matured_t20_events"] == 30
    assert sample["avg_excess_return"] > 0
    assert sample["latest_entry_date"] == ENTRY.isoformat()
    assert sample["latest_exit_date"] == EXIT.isoformat()
    assert _review(db, EXIT + 15 * ONE)["events"] == sample


def test_collector_and_price_correction_flow_through_to_summary(db, monkeypatch):
    _batch(db)
    days = [DAY + k * ONE for k in range(1, 29) if (DAY + k * ONE).weekday() < 5]
    stock = [DailyBar(d, 1, 1.1, 1, 1.05, 1000) for d in days]
    bench = [DailyBar(d, 1, 1, 1, 1, 1000) for d in days]
    real_append = chain.append_outcome_revision

    def collect(fn, observed_price, stamp):
        bars = [DailyBar(DAY, observed_price, observed_price, observed_price, observed_price, 1000), *stock]
        fetcher = FakeFetcher({"C000": kline_result(bars), "510300": kline_result(bench)})
        monkeypatch.setattr(chain, "append_outcome_revision", lambda s, **kw: real_append(s, now=stamp, **kw))
        return fn(db, fetcher=fetcher, as_of=EXIT, decision_date=DAY)

    assert collect(evaluate_pending, 1, _at(EXIT))["inserted"] == 5
    before = _review(db)
    assert before["events"]["matured_t20_events"] == 1
    assert collect(reconcile_recorded, 1.2, _at(EXIT + ONE))["revised"] == 5
    assert _review(db) == before
    after = _review(db, EXIT + ONE)["events"]
    assert after["matured_t20_events"] == 0 and after["invalid_events"] == 1
    assert db.scalar(select(DecisionOutcome.fill_status).where(DecisionOutcome.horizon_sessions == 20)) == "filled"


def test_no_stale_run_while_a_newer_run_is_unfinished(db):
    _acceptance(db, run=_batch(db))
    _batch(db, day=ENTRY, finish=_at(ENTRY + ONE))
    _acceptance(db, day=ENTRY, finish=_at(ENTRY + ONE))
    result = _review(db, ENTRY)
    assert {"eod", "acceptance", "macro"} <= set(result["issues"])
    assert result["events"]["live_allowed_decisions"] == 1


def test_unknown_due_date_does_not_disguise_missing_collection(db):
    _revise(db, _batch(db))
    db.execute(delete(TradingDay).where(TradingDay.date >= EXIT - ONE))
    _batch(db, day=DAY - ONE)
    current = _review(db)
    sample = current["events"]
    assert sample["unknown_maturity_events"] == 1
    assert sample["pending_events"] == 1
    assert sample["unresolved_maturity_events"] == 1


def test_retry_without_its_own_pending_revision_surfaces_missing_collection(db):
    _revise(db, _batch(db))
    _batch(db, day=DAY - ONE)
    _batch(db, day=DAY - ONE, attempt=2)
    assert _review(db)["events"]["overdue_events"] == 1


def test_unbound_native_result_is_unverified_in_attribution_and_collection(db):
    _revise(db, _batch(db), unbound=True)
    assert _review(db)["events"]["unverified_events"] == 1
    data = attribution.report(db, as_of=EXIT)
    assert data["overall"]["n"] == data["eligible"]["n"] == 0
    assert data["sample"]["unverified_native_fills"] == 1


@pytest.mark.parametrize("reason", ["manual_job", "manual_run", "manual_recovered", "no_proof", "retry_recovered"])
def test_acceptance_requires_proof_of_the_natural_attempt(db, reason):
    natural = _batch(db)
    manual = _batch(db, attempt=2, source="manual")
    _acceptance(db, run=natural, status="failed")
    _acceptance(
        db,
        run=manual if reason == "manual_run" else None if reason == "no_proof" else natural,
        trigger="manual" if reason == "manual_job" else "timer",
        quality=reason if reason.endswith("_recovered") else "natural",
    )
    assert ("acceptance" in _review(db)["issues"]) == (reason != "retry_recovered")


def test_newer_failed_acceptance_cannot_be_hidden_by_late_insertion(db):
    _acceptance(db, ENTRY, status="failed")
    _acceptance(db, DAY)
    assert "acceptance" in _review(db)["issues"]


def test_collection_collapses_daily_repetition_to_one_event(db):
    for offset in range(5):
        _revise(db, _batch(db, day=DAY - offset * ONE, signal_day=DAY - 4 * ONE), negative=offset == 4)
    result = _review(db)
    sample = result["events"]
    assert sample["live_allowed_decisions"] == 5
    assert sample["live_allowed_events"] == sample["matured_t20_events"] == 1
    assert sample["avg_net_return"] < 0


@pytest.mark.parametrize("source", ["legacy", "manual", "untracked"])
def test_non_live_rows_cannot_supply_evidence(db, source):
    _revise(db, _batch(db, source=source))
    result = _review(db)
    assert result["events"]["live_allowed_decisions"] == result["events"]["matured_t20_events"] == 0
    assert {"eod", "macro"} <= set(result["issues"])


def test_collection_rejects_ineligible_or_non_triggering_rows(db):
    _revise(db, _batch(db, split="in_sample"))
    _batch(db, day=ENTRY, state="no_trigger")
    assert _review(db)["events"]["live_allowed_decisions"] == 0


@pytest.mark.parametrize("negative", [False, True])
def test_single_outcome_is_visible_and_has_no_effect_on_data_checks(db, negative):
    from qp.signals.watchdog import outcome_summary

    run = _batch(db)
    _acceptance(db, run=run)
    before = _review(db)
    assert before["issues"] == []
    assert before["events"]["live_allowed_events"] == 1
    assert before["events"]["matured_t20_events"] == 0
    assert outcome_summary(db, as_of=EXIT)["metrics"] is None
    _revise(db, run, negative=negative)
    result = _review(db)
    assert result["issues"] == before["issues"]
    assert result["events"]["matured_t20_events"] == 1
    assert (result["events"]["avg_net_return"] < 0) is negative
    observed = outcome_summary(db, as_of=EXIT)
    assert "minimum_samples" not in observed and "label" not in observed
    assert observed["sample_size"] == 1
    assert (observed["metrics"]["mean_net"] < 0) is negative
    assert observed["metrics"]["win_rate"] == (0 if negative else 1)


def test_reports_macro_gap_and_acceptance_failure(db):
    _acceptance(db, status="failed")
    _batch(db, macro_missing=True)
    assert {"acceptance", "macro"} <= set(_review(db)["issues"])


def test_append_future_observations_cannot_rewrite_history(db):
    before = _review(db, DAY - ONE)
    _acceptance(db, EXIT)
    _revise(db, _batch(db, count=30))
    assert _review(db, DAY - ONE) == before
    at_entry = _review(db, ENTRY)
    assert at_entry["events"]["pending_events"] == 30
    assert at_entry["events"]["matured_t20_events"] == 0
    assert {"acceptance"} <= set(at_entry["issues"])


def test_day_end_uses_shanghai_clock_and_completion_time(db):
    midnight = _at(DAY + ONE, 0).astimezone(dt.UTC)
    _acceptance(db, finish=midnight, run=_batch(db, finish=midnight))
    result = _review(db, DAY)
    assert {"eod", "acceptance", "macro"} <= set(result["issues"])
    assert result["events"]["live_allowed_decisions"] == 0
    assert set(_review(db, DAY + ONE)["issues"]).isdisjoint({"eod", "acceptance", "macro"})


def test_newer_manual_and_future_runs_cannot_mask_natural_failure(db):
    _acceptance(db, status="failed")
    _batch(db, macro_missing=True)
    before = _review(db, DAY)
    _batch(db, attempt=2, source="manual")
    _batch(db, day=ENTRY)
    _acceptance(db, ENTRY)
    assert _review(db, DAY) == before


def test_weekly_attribution_uses_same_observation_cutoff_as_collection(db):
    run = _batch(db)
    _revise(db, run)
    _revise(db, run, collected=_at(EXIT + ONE), revision=3, invalid=True)
    for day, expected in [(ENTRY, 0), (EXIT, 1), (EXIT + ONE, 0)]:
        report = attribution.report(db, end=day, as_of=day)
        assert report["overall"]["n"] == expected
        assert _review(db, day)["events"]["matured_t20_events"] == expected


def test_latest_visible_revision_wins_even_when_invalid(db):
    run = _batch(db)
    _revise(db, run)
    before = _review(db)
    assert before["events"]["matured_t20_events"] == 1
    _revise(db, run, collected=_at(EXIT + ONE, 0).astimezone(dt.UTC), revision=3, invalid=True)
    assert _review(db) == before
    after = _review(db, EXIT + ONE)["events"]
    assert after["matured_t20_events"] == 0
    assert after["invalid_events"] == 1 and after["pending_events"] == 0


@pytest.mark.parametrize("reason", ["collected_later", "evaluated_later", "exit_later", "unbound"])
def test_invisible_or_unbound_result_cannot_be_admitted(db, reason):
    run = _batch(db)
    _revise(
        db,
        run,
        collected=_at(EXIT + ONE if reason == "collected_later" else EXIT - ONE),
        as_of=EXIT + ONE if reason == "evaluated_later" else EXIT,
        unbound=reason == "unbound",
    )
    sample = _review(db, EXIT - ONE if reason == "exit_later" else EXIT)["events"]
    assert sample["matured_t20_events"] == 0
    if reason != "unbound":
        assert _review(db, EXIT + ONE)["events"]["matured_t20_events"] == 1


def test_future_macro_availability_is_flagged(db):
    run = _batch(db)
    snapshot = db.scalars(select(RiskSnapshot).where(RiskSnapshot.run_id == run.run_id)).one()
    snapshot.available_at = dict.fromkeys(data_quality.MACRO_FIELDS, _at(DAY + ONE, 0).timestamp())
    assert "macro" in _review(db, DAY)["issues"]


def test_retry_qualifies_once_and_uses_its_own_outcome(db):
    _revise(db, _batch(db))
    retry = _batch(db, attempt=2)
    assert _review(db)["events"]["matured_t20_events"] == 0
    # The retry appends its own pending revision after the first fill.
    _revise(db, retry, revision=4, negative=True)
    result = _review(db)["events"]
    assert result["live_allowed_decisions"] == result["matured_t20_events"] == 1
    assert result["avg_net_return"] < 0


def test_long_closure_moves_maturity_and_late_collection_does_not_refresh_exit(db):
    db.execute(delete(TradingDay).where(TradingDay.date.between(ENTRY, ENTRY + 6 * ONE)))
    run = _batch(db)
    exit_day = EXIT + 7 * ONE
    _revise(db, run, collected=_at(exit_day + 15 * ONE))
    assert _review(db, EXIT)["events"]["matured_t20_events"] == 0
    assert _review(db, exit_day)["events"]["matured_t20_events"] == 0
    result = _review(db, exit_day + 15 * ONE)
    assert result["events"]["latest_exit_date"] == exit_day.isoformat()
    assert result["events"]["latest_collected_at"] == _at(exit_day + 15 * ONE).isoformat()


def test_overdue_collection_is_distinct_from_fresh_exit(db):
    _batch(db, day=DAY - ONE)  # due yesterday, still pending
    _revise(db, _batch(db))
    _batch(db, day=ENTRY)  # not due yet
    result = _review(db)
    assert result["events"]["due_events"] == 2
    assert result["events"]["overdue_events"] == 1
    assert result["events"]["pending_events"] == 2


def test_retired_cli_is_not_registered():
    from qp.cli import main

    with pytest.raises(SystemExit) as out:
        main(["signals", "go-live-gate", "--help"])
    assert out.value.code == 2


def test_risk_level_override_without_observations_cannot_replace_macro_inputs(db, tmp_path):
    from qp.signals.eod import load_risk_override, persist_risk_snapshot

    run = _batch(db)
    db.execute(delete(RiskSnapshot).where(RiskSnapshot.run_id == run.run_id))
    path = tmp_path / "override.json"
    path.write_text('{"level":"ok"}')
    risk = load_risk_override(path)
    persist_risk_snapshot(db, run.run_id, risk, decision_at=run.started_at)
    assert "macro" in _review(db)["issues"]


@pytest.mark.parametrize("timestamp", ["observed_at", "available_at"])
def test_data_first_known_after_decision_cannot_replace_macro_inputs_on_later_replay(db, timestamp):
    run = _batch(db)
    snapshot = db.scalars(select(RiskSnapshot).where(RiskSnapshot.run_id == run.run_id)).one()
    snapshot.values = {"vix": 19}
    setattr(snapshot, timestamp, {"vix": run.started_at.timestamp() + 60})
    assert "macro" in _review(db)["issues"]


def test_failed_later_attempt_does_not_reclassify_prior_canonical_success(db):
    _revise(db, _batch(db))
    retry = _batch(db, attempt=2, state="no_trigger")
    retry.status = "failed"
    result = _review(db)
    assert "eod" in result["issues"]
    assert result["events"]["matured_t20_events"] == 1
    assert attribution.report(db, as_of=EXIT)["eligible"]["n"] == 1


@pytest.mark.parametrize("reason", ["no_detail", "future_signal", "premature_exit", "incomplete_run"])
def test_unproven_events_are_not_mature_live_evidence(db, reason):
    run = _batch(db, signal_day=ENTRY if reason == "future_signal" else DAY)
    _revise(db, run, exit_date=EXIT - ONE if reason == "premature_exit" else None)
    if reason == "no_detail":
        db.scalars(select(TargetDecision).where(TargetDecision.run_id == run.run_id)).one().raw_signals = []
    elif reason == "incomplete_run":
        run.target_count += 1
    result = _review(db)
    assert result["events"]["matured_t20_events"] == 0
    if reason == "incomplete_run":
        assert "eod" in result["issues"]
    if reason == "premature_exit":
        assert attribution.report(db, as_of=EXIT)["overall"]["n"] == 0


@pytest.mark.parametrize("issue", ["backdated", "wrong_job_id", "explicit_reassessment", "bad_clock"])
def test_formal_evidence_must_belong_to_the_original_job_and_time(db, issue):
    _acceptance(db, run=_batch(db))
    job = db.scalars(select(JobRun)).one()
    updates = {
        "backdated": {"generated_at": _at(EXIT).isoformat()},
        "wrong_job_id": {"evaluation_run_id": job.id + 1},
        "explicit_reassessment": {"formal_evaluation": False},
        "bad_clock": {"generated_at": "not a timestamp"},
    }
    job.result = {**job.result, **updates[issue]}
    assert "acceptance" in _review(db)["issues"]


def test_incomplete_attempt_cannot_be_verified_by_one_remaining_target(db):
    run = _batch(db, count=2)
    _revise(db, run)
    db.execute(delete(TargetDecision).where(TargetDecision.run_id == run.run_id, TargetDecision.code == "C001"))
    result = _review(db)
    assert "eod" in result["issues"]
    assert result["events"]["matured_t20_events"] == 0


def test_untracked_explicit_manual_run_does_not_mask_a_scheduled_run(db):
    _batch(db)
    _batch(db, attempt=2, source="untracked").details = {"batch_source": "manual"}
    assert "eod" not in _review(db)["issues"]


def test_eod_refresh_completed_before_risk_decision_counts_as_available(db, monkeypatch, tmp_path):
    from types import SimpleNamespace

    from test_m4_eod import flat_bars, macro_ok

    from qp.models.signals import RiskState
    from qp.signals import eod, macro
    from qp.signals.universe import TARGETS

    db.execute(delete(RiskState))
    start = _at(DAY).timestamp()
    clock = SimpleNamespace(time=lambda: start)
    monkeypatch.setattr(eod, "time", clock)
    monkeypatch.setattr(macro, "time", clock)

    def fetch(url, **kwargs):
        clock.time = lambda: start + 1.25
        price = 17 if "VIX" in url else 4 if "TNX" in url else 74
        meta = {"regularMarketPrice": price, "regularMarketTime": start - 1}
        return SimpleNamespace(json=lambda: {"chart": {"result": [{"meta": meta}]}})

    target = TARGETS[0]
    out = eod.run_eod(
        db,
        decision_date=DAY,
        targets=[target],
        fetcher=FakeFetcher({target.code: kline_result(flat_bars(DAY))}),
        macro_slice=macro_ok(DAY),
        risk_loader=lambda: eod.load_risk_state(db, fetch_fn=fetch, override_path=tmp_path / "absent"),
    )
    snapshot = db.scalars(select(RiskSnapshot).where(RiskSnapshot.run_id == out["run_id"])).one()
    assert snapshot.level == "ok" and set(snapshot.available_at.values()) == {start + 1.25}
    assert data_quality.missing_macro(snapshot, _at(DAY + ONE, 0)) == []
    assert snapshot.decision_at.timestamp() == start + 1.25


def test_attribution_cross_horizon_assessment_requires_visible_bound_revision(db):
    run = _batch(db)
    attempt = db.scalar(select(ChainAttempt).where(ChainAttempt.run_id == run.run_id))
    for revision, day, bound in [(2, ENTRY, True), (3, ENTRY + ONE, False)]:
        db.add(
            ChainOutcome(
                outcome_uid=f"oc_short_{revision}",
                decision_uid=attempt.decision_uid,
                source_attempt_id=attempt.attempt_id if bound else None,
                horizon_sessions=1,
                revision=revision,
                expected_maturity_date=ENTRY,
                evaluation_as_of=day,
                created_at=_at(day),
                execution_state="unfilled",
                result_state="invalid",
                invalid_reason="not_filled",
                source_kind="native",
                revision_reason="correction",
            )
        )
    db.flush()
    for cutoff, expected in [(DAY, None), (ENTRY, ENTRY.isoformat()), (ENTRY + ONE, None)]:
        data = attribution.report(db, horizon=20, end=cutoff, as_of=cutoff)
        assert data["freshness"]["latest_allowed_evaluation_date"] == expected
        assert data["freshness"]["latest_matured_exit_date"] is None
        assert data["sample"]["native_matured"] == 0


@pytest.mark.parametrize(
    "mode",
    ["holiday", "legacy", "open", "missing", "mismatch", "prior_failure", "other_fault", "wrong_run", "wrong_source"],
)
def test_weekly_uses_prior_trading_receipts_only_for_confirmed_closures(db, mode):
    prior = _batch(db)
    _acceptance(db, run=prior, status="failed" if mode == "prior_failure" else "succeeded")
    day = ENTRY
    calendar = db.get(TradingDay, ("qp", day))
    if mode == "missing":
        db.delete(calendar)
    elif mode != "open":
        calendar.is_open = False
    skipped = EodRun(
        decision_date=day,
        attempt_no=1,
        status="skipped",
        reason_codes=["non_trading_day"],
        started_at=_at(day),
        finished_at=_at(day, 17),
    )
    db.add(skipped)
    db.flush()
    payload = {
        "ok": True,
        "skipped": "non_trading_day",
        "date": str(DAY if mode == "mismatch" else day),
        "calendar_source": "unknown" if mode == "wrong_source" else "qp_calendar",
    }
    legacy = mode in ("legacy", "other_fault", "wrong_run")
    if legacy:
        checks = [
            {
                "id": "A1_run",
                "status": "FAIL",
                "metrics": {"run_id": prior.run_id if mode == "wrong_run" else skipped.run_id, "state": "skipped"},
            }
        ]
        if mode == "other_fault":
            checks.append({"id": "A7_outcomes", "status": "FAIL"})
        payload = {"formal_evaluation": True, "ok": False, "date": str(day), "checks": checks}
    db.add(
        JobRun(
            job_name="signals.acceptance",
            trigger="timer",
            status="failed" if legacy else "succeeded",
            result=payload,
            started_at=_at(day, 17) + dt.timedelta(minutes=50),
            finished_at=_at(day, 18),
        )
    )
    issues = _review(db, day)["issues"]
    if mode in ("holiday", "legacy"):
        assert issues == []
    elif mode in ("prior_failure", "mismatch", "other_fault", "wrong_run", "wrong_source"):
        assert issues == ["acceptance"]
    else:
        assert set(issues) == {"eod", "acceptance", "macro"}
