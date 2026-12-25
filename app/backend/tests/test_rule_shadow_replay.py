"""Replay preserves quote evidence and cannot retroactively start cooldown."""

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from test_m13_rule_shadow import AFTER, BEFORE, DAY, cross_bars, flat_bars, target

from qp.market.kline import KlineResult
from qp.models.market import TradingDay
from qp.models.signals import RuleShadowOutcome, RuleShadowSignal
from qp.signals import rule_shadow as rule


class Quotes:
    def __init__(self, basis, bars):
        self.basis = basis
        self.bars = bars

    def get(self, code):
        return KlineResult(self.bars, source="provider-a", price_basis=self.basis)


@pytest.fixture
def session(engine):
    with Session(engine) as s:
        s.execute(delete(RuleShadowSignal))
        for day in [*BEFORE, DAY, *AFTER[:6]]:
            s.merge(TradingDay(origin="qp", date=day, is_open=True, source="test"))
        yield s


@pytest.mark.parametrize(
    "initial,later,reason",
    [
        ("raw", "raw", None),
        ("qfq", "qfq", None),
        ("raw", "qfq", "explicit_price_basis_mismatch"),
        ("qfq", "raw", "explicit_price_basis_mismatch"),
        (None, "raw", "price_basis_missing"),
        ("raw", None, "price_basis_missing"),
        (None, None, "price_basis_missing"),
    ],
)
def test_replay_preserves_price_basis_and_source(session, initial, later, reason):
    bars = cross_bars() + flat_bars(AFTER[:1], close=11)
    out = rule.backfill(session, since=DAY, until=DAY, targets=[target()], fetcher=Quotes(initial, bars))
    assert out["inserted"] == 1
    signal = session.scalars(select(RuleShadowSignal)).one()
    assert signal.detail["quote_source"] == "provider-a"
    assert signal.detail.get("price_basis") == initial
    result = rule.collect(session, as_of=AFTER[0], fetcher=Quotes(later, bars), rule_version=rule.V2_REPLAY_RULE)
    assert result["inserted"] == 1
    row = session.scalars(select(RuleShadowOutcome)).one()
    if reason:
        assert row.fill_status == "uncertain" and row.fill_reason == "price_basis_conflict"
        assert row.details["conflict_kind"] == reason
        assert row.net_return is None
    else:
        assert row.fill_status == "filled" and row.net_return is not None


def test_replay_order_cooldown_and_timer_isolation(session):
    # Breakouts at 0, 2 and 5 sessions. The middle one is in cooldown.
    bars = cross_bars() + flat_bars(AFTER[:5])
    bars[-4] = flat_bars([AFTER[1]], close=11, volume=4000)[0]
    bars[-1] = flat_bars([AFTER[4]], close=11, volume=5000)[0]
    kwargs = dict(targets=[target()], fetcher=Quotes("raw", bars))

    def play(start, end):
        return rule.backfill(session, since=start, until=end, **kwargs)

    def keys():
        return list(
            session.scalars(
                select(RuleShadowSignal.decision_date)
                .where(RuleShadowSignal.rule_version == rule.V2_REPLAY_RULE)
                .order_by(RuleShadowSignal.decision_date)
            )
        )

    assert rule.generate(session, day=DAY, **kwargs)["inserted"] == 1
    with session.begin_nested() as full:
        out = play(DAY, AFTER[4])
        assert (out["inserted"], out["skipped_cooldown"]) == (2, 1)
        whole = keys()
        assert whole == [DAY, AFTER[4]]
        full.rollback()
    with session.begin_nested() as chunks:
        assert play(DAY, AFTER[0])["inserted"] == 1
        second = play(AFTER[1], AFTER[4])
        assert (second["inserted"], second["skipped_cooldown"]) == (1, 1)
        assert keys() == whole
        assert play(DAY, AFTER[4])["inserted"] == 0
        assert keys() == whole
        chunks.rollback()
    assert play(AFTER[1], AFTER[4])["inserted"] == 1
    assert keys() == [AFTER[1]]
    for out in (play(DAY, AFTER[0]), rule.generate(session, day=DAY, manual_replay=True, **kwargs)):
        assert out["blocked"] == "rule_shadow_replay_out_of_order"
        assert out["inserted"] == 0 and not rule.generation_ok(out)
    assert keys() == [AFTER[1]]
    assert (
        session.scalar(select(RuleShadowSignal.decision_date).where(RuleShadowSignal.rule_version == rule.V2_RULE))
        == DAY
    )


def test_existing_conflict_fails_even_with_no_due_horizons(session):
    quotes = Quotes("raw", cross_bars() + flat_bars(AFTER[:5], close=11))
    assert rule.generate(session, day=DAY, targets=[target()], fetcher=quotes)["inserted"] == 1
    assert rule.collect(session, as_of=AFTER[4], fetcher=quotes)["inserted"] == 3
    first = session.scalars(select(RuleShadowOutcome).where(RuleShadowOutcome.horizon_sessions == 1)).one()
    first.fill_status, first.fill_reason = "unfilled", "limit_up_no_executable_liquidity"
    first.entry_price = first.net_return = None
    session.flush()
    result = rule.collect(session, as_of=AFTER[4], fetcher=quotes)
    assert result["due"] == 0 and not result["ok"]
    assert result["entry_conflict_ids"] == [first.signal_id]
