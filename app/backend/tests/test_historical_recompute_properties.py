"""Property-based checks for canonical historical recomputation."""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_historical_recompute import _build_recompute_fixture  # noqa: E402

from qp.research.recompute import (  # noqa: E402
    canonical_phase3_simulate,
    compare_archived_results,
    run_historical_recomputation,
)
from qp.research.validation.common import research_modules  # noqa: E402
from qp.signals.return_convention import RETURN_CONVENTION_VERSION, compute_ledger  # noqa: E402

pytestmark = pytest.mark.assets

PRICE = st.floats(min_value=0.05, max_value=5000.0, allow_nan=False, allow_infinity=False)
COST_PARAMS = st.sampled_from(
    [
        ("primary", 0.0003, 5.0, 0.0005, 0.0),
        ("double", 0.0006, 10.0, 0.001, 0.0),
    ]
)


@settings(max_examples=80, deadline=None)
@given(entry=PRICE, exit_=PRICE, cost_params=COST_PARAMS)
def test_canonical_phase3_simulate_never_borrows_cash_and_matches_shared_ledger(entry, exit_, cost_params):
    name, rate, min_commission, slippage, stamp = cost_params
    qa = research_modules()["quality_analysis"]
    cost = qa.CostModel(name, rate, min_commission, slippage, stamp)
    simulated = canonical_phase3_simulate(entry, exit_, cost)
    ledger = compute_ledger(
        entry,
        exit_,
        notional=qa.NOTIONAL,
        lot_size=qa.LOT,
        commission_rate=rate,
        min_commission=min_commission,
        slippage_rate=slippage,
        stamp_duty_rate=stamp,
    )
    if ledger is None:
        assert simulated is None
        return
    assert simulated is not None
    assert simulated["shares"] == ledger.shares
    assert simulated["shares"] % qa.LOT == 0 and simulated["shares"] > 0
    assert simulated["buy_amount"] + simulated["buy_fee"] <= qa.NOTIONAL + 1e-6
    assert simulated["net"] == pytest.approx(ledger.net_return, rel=0, abs=1e-12)
    identity = ledger.gross_return_on_notional - ledger.slippage_return - ledger.fees_return
    assert ledger.net_return == pytest.approx(identity, rel=1e-12, abs=1e-12)


@settings(max_examples=8, deadline=None)
@given(delta=st.floats(min_value=-1.0, max_value=1.0, allow_nan=False))
def test_archive_comparison_detects_numeric_changes_without_modifying_files(tmp_path_factory, delta):
    if abs(delta) < 1e-9:
        delta = 1e-6
    tmp_path = tmp_path_factory.mktemp("archive-prop")
    fixture = _build_recompute_fixture(tmp_path, subdir="prop")
    report = run_historical_recomputation(fixture["out_dir"], phases=("phase4",))
    old_value = report["results"]["phase4"]["candidates"]["C1"]["primary"]["mean_net"]
    if old_value is not None:
        changed = old_value + delta
    else:
        changed = delta if delta != 0 else 1e-6
    old = tmp_path / "old4.json"
    old.write_text(
        json.dumps(
            {
                "candidates": {"C1": {"primary": {"mean_net": changed}}},
                "holm_family": report["results"]["phase4"]["holm_family"],
                "overlap_week_keys": report["results"]["phase4"]["overlap_week_keys"],
                "any_worth_v2_hypothesis": report["results"]["phase4"]["any_worth_v2_hypothesis"],
                "conclusion": report["results"]["phase4"]["conclusion"],
            }
        ),
        encoding="utf-8",
    )
    before = old.read_bytes()
    comparison = compare_archived_results(report, phase4_path=old)
    assert old.read_bytes() == before
    paths = {item["path"] for item in comparison["phase4"]["differences"]}
    if changed != old_value and not (
        old_value is not None and math.isclose(changed, old_value, rel_tol=1e-12, abs_tol=0.0)
    ):
        assert "candidates.C1.primary.mean_net" in paths
    else:
        assert "candidates.C1.primary.mean_net" not in paths


@settings(max_examples=2, deadline=None)
@given(phases=st.sampled_from([("phase3",), ("phase4",), ("phase5",), ("phase3", "phase4", "phase5")]))
def test_recomputation_stays_deterministic_and_strict_json(tmp_path_factory, phases):
    tmp_path = tmp_path_factory.mktemp("determinism-prop")
    fixture = _build_recompute_fixture(tmp_path, subdir="det")
    first = run_historical_recomputation(fixture["out_dir"], phases=phases)
    second = run_historical_recomputation(fixture["out_dir"], phases=phases)
    text1 = json.dumps(first, ensure_ascii=False, sort_keys=True, allow_nan=False)
    text2 = json.dumps(second, ensure_ascii=False, sort_keys=True, allow_nan=False)
    assert text1 == text2
    assert first["parameters"]["return_convention"] == RETURN_CONVENTION_VERSION
