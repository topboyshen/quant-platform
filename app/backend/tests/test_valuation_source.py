"""Calendar, cutoff and exact daily price sources, using a synthetic ledger."""

import datetime as dt
from decimal import Decimal

import pytest
from sqlalchemy import delete, select
from test_ledger_source import _close, _decision, _record
from test_signal_data_quality import DAY, ENTRY, EXIT, ONE, _at
from test_signal_data_quality import db as db

from qp.models.market import TradingDay
from qp.models.signals import DecisionOutcome, TargetDecision
from qp.signals import valuation_source
from qp.signals.account_ledger import build_ledger
from qp.signals.chain_base import session_window_ref
from qp.signals.ledger_source import read_ledger_source
from qp.signals.valuation_source import read_valuation_source


def _position(day=ENTRY, end=EXIT):
    return {"rows": [{"code": "C000", "buy": {}, "entry_date": day, "expected_exit": end}]}


def _price(db, day, *, price="1.0511", basis="qfq", **kwargs):
    run = _close(db, day=day, **kwargs)
    target = _decision(db, run)
    target.reference_close = Decimal(price) if price is not None else None
    target.reference_price_basis = basis
    db.flush()
    return run


def test_price_read_reuses_complete_runs_including_no_trigger_and_settled_positions(db, monkeypatch):
    first = _price(db, DAY)
    _record(db, first, 1)
    _record(db, first, 20)
    # The opening session's close must still count even with no new signal.
    entry = _price(db, ENTRY, state="no_trigger")
    _price(db, EXIT, price="1.0500", state="no_trigger")
    now = _at(EXIT, 17)
    ids = {-1}
    source = read_ledger_source(db, now=now, valid_run_ids=ids)
    assert len(ids) == 3 and -1 not in ids
    assert set(source) == {"rows", "coverage"}
    ledger = build_ledger(source, now=now)
    assert ledger["counts"]["settled"] == 1
    monkeypatch.setattr(valuation_source, "_reminders", lambda *args, **kwargs: pytest.fail("unnecessary second read"))
    marks = read_valuation_source(db, ledger, now=now.astimezone(dt.UTC), valid_run_ids=ids)
    assert marks["sessions"][0] == ENTRY and marks["sessions"][-1] == EXIT and len(marks["sessions"]) == 20
    assert marks["latest_close"] == EXIT and not marks["gaps"]
    assert set(marks["closes"]) == {(ENTRY, "C000"), (EXIT, "C000")}
    assert marks["closes"][ENTRY, "C000"] == dict(
        price=Decimal("1.0511"),
        reference_price=Decimal("1.0511"),
        outcome_uid=None,
        basis="qfq",
        run_id=entry.run_id,
        decision_id=_decision(db, entry).id,
        available_at=entry.finished_at,
    )


def test_first_day_intraday_uses_yesterday_only_as_price_anchor(db):
    friday = _price(db, DAY, price="1.1000")
    _price(db, ENTRY, price="1.1600")
    marks = read_valuation_source(db, _position(), now=_at(ENTRY, 14))
    assert marks["today_state"] == "open" and marks["sessions"] == []
    assert marks["latest_close"] == marks["previous_session"] == DAY
    assert marks["next_session"] == ENTRY + ONE
    assert marks["open_days"][0] == ENTRY and marks["open_days"][-1] == EXIT + 3 * ONE
    assert set(marks["closes"]) == {(DAY, "C000")}
    assert marks["closes"][DAY, "C000"]["run_id"] == friday.run_id
    post_close = read_valuation_source(db, _position(), now=_at(ENTRY, 15))
    assert post_close["latest_close"] == ENTRY and post_close["sessions"] == [ENTRY]
    assert (ENTRY, "C000") not in post_close["closes"]  # EOD has not finished


def test_failed_retry_never_replaces_last_success_with_old_or_manual_price(db):
    first = _price(db, ENTRY, price="1.2400")
    _price(db, ENTRY, attempt=2, source="manual", price="2.5")
    final = _price(db, ENTRY, attempt=3, price="2.0")
    final.status = "failed"
    db.flush()
    early = read_valuation_source(db, _position(), now=first.finished_at)
    assert early["closes"][ENTRY, "C000"]["price"] == Decimal("1.24")
    late = read_valuation_source(db, _position(), now=_at(ENTRY, 17))
    assert not late["closes"]
    assert late["sessions"] == [ENTRY]


def test_invalid_or_missing_reference_cannot_be_invented(db):
    _price(db, ENTRY, price=None)
    _price(db, ENTRY + ONE, price="0")
    _price(db, ENTRY + 2 * ONE, price="-1")
    _price(db, ENTRY + 3 * ONE, basis=None)
    _price(db, ENTRY + 4 * ONE, basis="unknown")
    _price(db, ENTRY + 7 * ONE, price="3.2", basis="raw")
    result = read_valuation_source(db, _position(), now=_at(ENTRY + 7 * ONE, 17))
    assert len(result["sessions"]) == 6 and set(result["closes"]) == {(ENTRY + 7 * ONE, "C000")}
    assert result["closes"][ENTRY + 7 * ONE, "C000"]["basis"] == "raw"


def test_empty_and_unfilled_ledgers_have_no_history(db):
    _price(db, ENTRY)
    unfilled = {"rows": [{"code": "C000", "buy": None, "entry_date": ENTRY, "expected_exit": EXIT}]}
    for account in ({"rows": []}, unfilled):
        result = read_valuation_source(db, account, now=_at(ENTRY, 17))
        assert not result["sessions"] and not result["closes"]
        assert result["today_state"] == "open" and result["latest_close"] == ENTRY


def test_calendar_holes_and_unknown_open_day_do_not_prove_a_quote(db):
    _price(db, ENTRY)
    db.execute(delete(TradingDay).where(TradingDay.date.in_([ENTRY, ENTRY + 2 * ONE, EXIT])))
    db.add(TradingDay(origin="legacy", date=ENTRY, is_open=True, source="legacy"))
    db.flush()
    missing = read_valuation_source(db, _position(), now=_at(ENTRY, 17))
    assert missing["today_state"] == "unknown" and missing["latest_close"] is None
    assert not missing["sessions"] and not missing["closes"]
    assert missing["gaps"] == [ENTRY, ENTRY + 2 * ONE, EXIT]
    after = read_valuation_source(db, _position(), now=_at(ENTRY + ONE, 10))
    assert after["next_session"] is after["previous_session"] is after["latest_close"] is None


def test_weekend_and_declared_holiday_do_not_request_prices(db):
    _price(db, DAY, basis="raw")
    holiday = db.get(TradingDay, ("qp", ENTRY))
    holiday.is_open = False
    db.flush()
    for day in (DAY + ONE, ENTRY):
        result = read_valuation_source(db, _position(DAY, None), now=_at(day, 17))
        assert result["gaps"] == [] and result["today_state"] == "closed"
        assert result["sessions"] == [DAY]
        assert result["latest_close"] == DAY == result["previous_session"]
        assert result["next_session"] == ENTRY + ONE


def test_incomplete_pool_has_no_marks_and_local_read_never_flushes(db):
    run = _price(db, ENTRY, count=2)
    bad = db.scalar(select(TargetDecision).where(TargetDecision.run_id == run.run_id, TargetDecision.code == "C001"))
    bad.data_status = "failed"
    db.flush()
    pending = TradingDay(origin="legacy", date=DAY, is_open=True, source="unrelated")
    db.add(pending)
    result = read_valuation_source(db, _position(), now=_at(ENTRY, 17))
    assert pending in db.new and not result["closes"]


def test_naive_cutoff_is_invalid():
    with pytest.raises(ValueError, match="timezone"):
        read_valuation_source(None, _position(), now=dt.datetime(2026, 11, 20, 15))


def _corroborate(db, run, price, *, horizon=1, day=ENTRY, details=None, **changes):
    start = ENTRY if horizon == 3 else day
    window = session_window_ref(horizon, start, day)
    collected = _at(day, 17)
    props = dict(
        entry_date=start,
        exit_date=day,
        exit_fill=Decimal(price),
        source_ref=window,
        created_at=collected,
        evaluation_as_of=day,
        expected_maturity_date=day,
    )
    props.update(changes)
    o = _record(db, run, horizon, **props)
    db.add(
        DecisionOutcome(
            decision_id=_decision(db, run).id,
            horizon_sessions=horizon,
            entry_date=start,
            exit_date=day,
            fill_status="filled",
            entry_price=o.entry_fill,
            exit_price=Decimal(price),
            return_convention=o.return_convention,
            details={
                "collected_at": collected.isoformat(),
                "evaluation_as_of": day.isoformat(),
                "price_basis_source": "qfq",
                "calendar_ref": window,
                **(details or {}),
            },
        )
    )
    db.flush()
    return o


@pytest.mark.parametrize(("reference", "precise"), [("0.33", "0.334"), ("1.59", "1.585"), ("1.585", "1.585")])
def test_more_precise_source_requires_visible_attempt_and_does_not_rewrite_eod(db, reference, precise):
    signal = _price(db, DAY)
    closing = _price(db, ENTRY, price=reference, state="no_trigger")
    o = _corroborate(db, signal, precise)
    prior = read_valuation_source(db, _position(), now=_at(ENTRY, 17) - dt.timedelta(seconds=1))["closes"][
        ENTRY, "C000"
    ]
    assert prior["price"] == Decimal(reference) and prior["outcome_uid"] is None
    mark = read_valuation_source(db, _position(), now=_at(ENTRY, 17))["closes"][ENTRY, "C000"]
    assert mark["price"] == Decimal(precise) and mark["reference_price"] == Decimal(reference)
    assert mark["outcome_uid"] == o.outcome_uid and mark["available_at"] == o.created_at
    assert mark["run_id"] == closing.run_id and _decision(db, closing).reference_close == Decimal(reference)


@pytest.mark.parametrize(("reference", "precise"), [("0.33", "0.335"), ("1.585", "1.586")])
def test_material_conflict_does_not_show_a_spurious_valuation(db, reference, precise):
    first = _price(db, DAY)
    _price(db, ENTRY, price=reference)
    _corroborate(db, first, precise)
    assert (ENTRY, "C000") not in read_valuation_source(db, _position(), now=_at(ENTRY, 18))["closes"]


@pytest.mark.parametrize("second", ["0.333", "0.334"])
def test_visible_precise_closes_from_two_different_windows_must_agree(db, second):
    first = _price(db, DAY)
    another = _price(db, ENTRY + ONE)
    _price(db, ENTRY + 2 * ONE, price="0.33", state="no_trigger")
    _corroborate(db, first, "0.334", horizon=3, day=ENTRY + 2 * ONE)
    recent = _corroborate(db, another, second, day=ENTRY + 2 * ONE)
    marks = read_valuation_source(db, _position(), now=_at(ENTRY + 2 * ONE, 18))["closes"]
    key = (ENTRY + 2 * ONE, "C000")
    if second == "0.333":
        assert key not in marks
    else:
        assert marks[key]["outcome_uid"] == recent.outcome_uid and marks[key]["price"] == Decimal("0.334")


def test_precision_evidence_cannot_supply_a_different_symbol_or_missing_close(db):
    first = _price(db, DAY)
    closing = _price(db, ENTRY, count=2, price=None)
    other = db.scalar(
        select(TargetDecision).where(TargetDecision.run_id == closing.run_id, TargetDecision.code == "C001")
    )
    other.reference_price_basis = "qfq"
    other.reference_close = Decimal("0.33")
    _corroborate(db, first, "0.334")
    position = _position()
    position["rows"].append(dict(position["rows"][0], code="C001"))
    marks = read_valuation_source(db, position, now=_at(ENTRY, 18))["closes"]
    assert (ENTRY, "C000") not in marks
    assert marks[ENTRY, "C001"]["price"] == Decimal("0.33") and not marks[ENTRY, "C001"]["outcome_uid"]


@pytest.mark.parametrize(
    "changes",
    [
        {"details": {"collected_at": _at(ENTRY, 19).isoformat()}},
        {"details": {"collected_at": "garbage"}},
        {"details": {"evaluation_as_of": str(ENTRY + ONE)}},
        {"details": {"calendar_ref": "wrong"}},
        {"details": {"price_basis_source": "raw"}},
        {"evaluation_as_of": ENTRY + ONE},
        {"source_ref": "wrong"},
        {"exit_fill": Decimal("0.335")},
        {"execution_state": "unverified", "result_state": "pending_maturity"},
        {"source_kind": "migrated_v1"},
    ],
)
def test_unusable_precision_evidence_leaves_only_the_original_reference(db, changes):
    first = _price(db, DAY)
    _price(db, ENTRY, price="0.33")
    _corroborate(db, first, "0.334", **changes)
    mark = read_valuation_source(db, _position(), now=_at(ENTRY, 18))["closes"][ENTRY, "C000"]
    assert mark["price"] == Decimal("0.33") and mark["outcome_uid"] is None


def test_latest_revision_selected_before_filtering_or_matching_attempt(db):
    first = _price(db, DAY)
    _price(db, ENTRY, price="0.33")
    _corroborate(db, first, "0.334")
    _record(db, first, 1, rev=3, created_at=_at(ENTRY, 18), unbound=True, evaluation_as_of=ENTRY + ONE)
    old = read_valuation_source(db, _position(), now=_at(ENTRY, 17))["closes"][ENTRY, "C000"]
    mark = read_valuation_source(db, _position(), now=_at(ENTRY, 18))["closes"][ENTRY, "C000"]
    assert old["price"] == Decimal("0.334") and mark["price"] == Decimal("0.33")
    assert mark["outcome_uid"] is None
