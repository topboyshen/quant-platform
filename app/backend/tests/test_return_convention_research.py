"""Research-side parity checks for the canonical return convention.

The frozen phase-3/phase-4 scripts are not modified.  These tests pin that the
phase-4 net ledger and the legacy phase-3 simulator's normal path agree with the
shared canonical implementation, and document the frozen phase-3 funding-boundary
difference that is intentionally left untouched.
"""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

from qp.research.validation.parameters import C3_PARAMETERS, C13_PARAMETERS
from qp.signals.return_convention import RETURN_CONVENTION_VERSION, compute_benchmark_return, compute_ledger

pytestmark = pytest.mark.assets


@pytest.fixture
def research(monkeypatch):
    root = Path(__file__).resolve().parents[3] / "research"
    for folder in (
        "phase2-longhistory-20261209",
        "phase3-quality-20261210",
        "phase4-profit-candidates-20261210",
        "phase5-rotation-20261210",
    ):
        monkeypatch.syspath_prepend(str(root / folder))
    return importlib.import_module


@pytest.mark.parametrize(
    ("entry_open", "exit_close"),
    [
        (10.0, 10.2),
        (100.0, 100.5),
        (1.234567, 1.987654),
        (51.0, 55.0),
    ],
)
def test_canonical_ledger_matches_phase4_funded_net_return(research, entry_open, exit_close):
    weekly = research("net_income_compare")
    qa = weekly.qa
    assert qa.NOTIONAL == 1_000_000.0 and qa.LOT == 100
    for cost in (qa.PRIMARY_COST, qa.DOUBLE_COST):
        position = weekly._buy(entry_open, cost)
        assert position is not None
        shares, cash = position
        expected_net = weekly._net_return(position, exit_close, cost)
        ledger = compute_ledger(
            entry_open,
            exit_close,
            notional=qa.NOTIONAL,
            lot_size=qa.LOT,
            commission_rate=cost.commission_rate,
            min_commission=cost.min_commission,
            slippage_rate=cost.slippage,
            stamp_duty_rate=cost.stamp_duty,
        )
        assert ledger is not None
        assert ledger.convention == RETURN_CONVENTION_VERSION
        assert ledger.shares == shares
        assert ledger.cash_after_buy == pytest.approx(cash, abs=1e-12)
        assert ledger.net_return == pytest.approx(expected_net, rel=0, abs=1e-15)


def test_canonical_benchmark_matches_phase4_same_cost_net(research):
    weekly = research("net_income_compare")
    qa = weekly.qa
    cost = qa.PRIMARY_COST
    position = weekly._buy(100.0, cost)
    assert position is not None
    expected = weekly._net_return(position, 100.5, cost)
    benchmark = compute_benchmark_return(
        100.0,
        100.5,
        notional=qa.NOTIONAL,
        lot_size=qa.LOT,
        commission_rate=cost.commission_rate,
        min_commission=cost.min_commission,
        slippage_rate=cost.slippage,
        stamp_duty_rate=cost.stamp_duty,
    )
    assert benchmark.gross_return == pytest.approx(0.005)
    assert benchmark.net_return == pytest.approx(expected, rel=0, abs=1e-15)
    assert benchmark.net_return != pytest.approx(benchmark.gross_return)


def test_frozen_phase3_normal_path_matches_canonical_and_funding_edge_is_legacy(research):
    qa = importlib.import_module("quality_analysis")
    canonical = compute_ledger(
        10.0,
        10.2,
        notional=qa.NOTIONAL,
        lot_size=qa.LOT,
        commission_rate=qa.PRIMARY_COST.commission_rate,
        min_commission=qa.PRIMARY_COST.min_commission,
        slippage_rate=qa.PRIMARY_COST.slippage,
        stamp_duty_rate=qa.PRIMARY_COST.stamp_duty,
    )
    simulated = qa.simulate(10.0, 10.2, qa.PRIMARY_COST)
    assert canonical is not None and simulated is not None
    assert simulated["shares"] == canonical.shares
    assert simulated["net"] == pytest.approx(canonical.net_return, rel=0, abs=1e-15)

    # Frozen phase-3 simulate() does not include commission in the sizing constraint;
    # the phase-4/canonical convention requires the full buy amount plus commission to
    # fit inside notional.  The frozen script and its historical results stay unchanged.
    boundary_open = 9_994.0
    assert (
        compute_ledger(
            boundary_open,
            boundary_open,
            notional=qa.NOTIONAL,
            lot_size=qa.LOT,
            commission_rate=qa.PRIMARY_COST.commission_rate,
            min_commission=qa.PRIMARY_COST.min_commission,
            slippage_rate=qa.PRIMARY_COST.slippage,
            stamp_duty_rate=qa.PRIMARY_COST.stamp_duty,
        )
        is None
    )
    legacy_simulated = qa.simulate(boundary_open, boundary_open, qa.PRIMARY_COST)
    assert legacy_simulated is not None
    assert legacy_simulated["shares"] == 100


def test_validation_report_parameters_declare_the_canonical_convention():
    assert C3_PARAMETERS["return_convention"] == RETURN_CONVENTION_VERSION
    assert C13_PARAMETERS["return_convention"] == RETURN_CONVENTION_VERSION
