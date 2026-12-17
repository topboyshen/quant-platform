"""Real historical full recomputation over frozen research inputs."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _research_validation_support import (  # noqa: E402
    C13_CODES,
    build_c13_dataset,
    make_weekly_event,
    open_days,
)

from qp.research.freeze import ExperimentStore  # noqa: E402
from qp.research.recompute import (  # noqa: E402
    RECOMPUTE_FORMAT,
    RECOMPUTE_SCHEMA_VERSION,
    RecomputeVerificationError,
    canonical_phase3_simulate,
    compare_archived_results,
    recompute_phase4,
    recompute_phase5,
    run_historical_recomputation,
    write_recompute_result,
)
from qp.research.recompute import cli as recompute_cli  # noqa: E402
from qp.research.recompute.common import require_accepted_report, values_close  # noqa: E402
from qp.research.validation import run_c3_reconciliation, run_c13_reconciliation  # noqa: E402
from qp.research.validation.common import ValidationInputError  # noqa: E402
from qp.signals.return_convention import RETURN_CONVENTION_VERSION, compute_ledger  # noqa: E402

pytestmark = pytest.mark.assets


def _daily_event(code: str, day: dt.date, *, allowed: bool = True, level: str = "ok") -> dict[str, str]:
    return {
        "code": code,
        "name": "测试ETF",
        "sector": "行业",
        "data_date": day.isoformat(),
        "first_decision_date": day.isoformat(),
        "last_decision_date": day.isoformat(),
        "days_triggered": "1",
        "signal_type": "daily_macd_golden_cross",
        "period": "D",
        "dif": "0.001",
        "dea": "0.0005",
        "close": "1.1",
        "first_level": level,
        "gate": "allowed" if allowed else "blocked",
        "allowed_any": "True" if allowed else "False",
        "allowed_first": "True" if allowed else "False",
    }


def _build_recompute_fixture(tmp_path: Path, *, subdir: str = "recompute", bar_overrides=None) -> dict:
    start = dt.date(2020, 1, 2)
    end = dt.date(2020, 5, 29)
    days = open_days(start, end)
    weekly = [
        # C3 only: initially blocked and never allowed.
        make_weekly_event(
            C13_CODES[1],
            days[0],
            allowed_first=False,
            allowed_any=False,
            first_level="critical",
            data_date=days[0],
        ),
        # C1 and C2: allowed on the first decision day with critical level.
        make_weekly_event(
            C13_CODES[2],
            days[0],
            allowed_first=True,
            allowed_dates=[days[0]],
            first_level="critical",
            data_date=days[0],
        ),
        # C1 only: allowed with ok level.
        make_weekly_event(
            C13_CODES[0],
            days[0],
            allowed_first=True,
            allowed_dates=[days[0]],
            first_level="ok",
            data_date=days[0],
        ),
    ]
    daily = [
        _daily_event(C13_CODES[0], days[0], allowed=True, level="ok"),
        _daily_event(C13_CODES[1], days[1], allowed=False, level="blocked"),
    ]
    return build_c13_dataset(
        tmp_path,
        subdir=subdir,
        start=start,
        end=end,
        dataset_name="recompute-synthetic",
        weekly_events_rows=weekly,
        daily_events_rows=daily,
        bar_overrides=bar_overrides,
    )


def _file_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_recompute_end_to_end_verifies_frozen_inputs_and_is_deterministic(tmp_path):
    fixture = _build_recompute_fixture(tmp_path)
    first = run_historical_recomputation(fixture["out_dir"])
    second = run_historical_recomputation(fixture["out_dir"])
    assert json.dumps(first, ensure_ascii=False, sort_keys=True, allow_nan=False) == json.dumps(
        second, ensure_ascii=False, sort_keys=True, allow_nan=False
    )
    assert first["format"] == RECOMPUTE_FORMAT
    assert first["schema_version"] == RECOMPUTE_SCHEMA_VERSION
    assert first["parameters"]["return_convention"] == RETURN_CONVENTION_VERSION
    assert first["dataset"]["dataset_id"] == fixture["dataset"].manifest["dataset_id"]
    assert first["dataset"]["manifest_sha256"] == fixture["dataset"].manifest_sha256
    assert first["verification"]["c3"]["accepted"] is True
    assert first["verification"]["c13"]["accepted"] is True
    assert first["verification"]["c3"]["n_unexplained"] == 0
    assert first["verification"]["c13"]["n_unexplained"] == 0
    phase4 = first["results"]["phase4"]
    assert set(phase4["candidates"]) == {"C1", "C2", "C3", "C4"}
    assert phase4["candidates"]["C1"]["n_events"] == 2
    assert phase4["candidates"]["C2"]["n_events"] == 1
    assert phase4["candidates"]["C3"]["n_events"] == 1
    assert phase4["candidates"]["C4"]["n_events"] == 1
    assert len(phase4["events"]) == (2 + 1 + 1 + 1) * 2
    assert phase4["events"] == sorted(
        phase4["events"], key=lambda row: (row["candidate"], row["cost_model"], row["code"], row["data_date"])
    )
    assert first["results"]["phase3"]["inputs"]["events_rows"] == 2
    assert first["results"]["phase3"]["classification"]["final"] in {
        "insufficient",
        "quality_fails",
        "quality_holds",
        "relative_only",
        "stability_classification_unresolved",
    }
    phase5 = first["results"]["phase5"]
    assert set(phase5["portfolios"]) == {"c13", "ew_same_pool_20d", "ew_broad_20d", "benchmark_510300"}
    assert phase5["period"]["start"] == "2020-01-02"
    assert phase5["period"]["end"] == "2020-05-29"
    assert {"top_minus_same_pool", "same_pool_minus_broad", "top_minus_broad"} <= set(
        phase5["return_spreads"]["total_return"]
    )


def test_phase3_recompute_uses_canonical_ledger_and_restores_frozen_module(tmp_path, monkeypatch):
    fixture = _build_recompute_fixture(tmp_path, subdir="phase3-canonical")
    from qp.research.validation.common import research_modules

    qa = research_modules()["quality_analysis"]
    original_simulate = qa.simulate
    calls = {"n": 0}
    real_canonical = canonical_phase3_simulate

    def counting_simulate(entry_price, exit_price, cost):
        calls["n"] += 1
        return real_canonical(entry_price, exit_price, cost)

    monkeypatch.setattr("qp.research.recompute.phase3.canonical_phase3_simulate", counting_simulate)
    result = run_historical_recomputation(fixture["out_dir"], phases=("phase3",))
    assert result["results"]["phase3"]["inputs"]["events_rows"] == 2
    assert calls["n"] > 0
    assert qa.simulate is original_simulate

    cost = qa.PRIMARY_COST
    normal = canonical_phase3_simulate(10.0, 10.2, cost)
    ledger = compute_ledger(
        10.0,
        10.2,
        notional=qa.NOTIONAL,
        lot_size=qa.LOT,
        commission_rate=cost.commission_rate,
        min_commission=cost.min_commission,
        slippage_rate=cost.slippage,
        stamp_duty_rate=cost.stamp_duty,
    )
    assert ledger is not None and normal is not None
    assert normal["shares"] == ledger.shares
    assert normal["net"] == pytest.approx(ledger.net_return, rel=0, abs=1e-15)
    assert normal["buy_amount"] == pytest.approx(ledger.buy_amount)
    assert normal["buy_fee"] == pytest.approx(ledger.buy_fee)
    assert normal["sell_amount"] == pytest.approx(ledger.sell_amount)
    assert normal["sell_fee"] == pytest.approx(ledger.sell_fee)
    # Frozen phase-3 simulate() buys one lot even though cash after commission is
    # negative; the canonical convention rejects that trade.
    assert canonical_phase3_simulate(9_994.0, 9_994.0, cost) is None
    assert qa.simulate(9_994.0, 9_994.0, cost) is not None


def test_phase4_c3_details_match_independent_validation_rows(tmp_path):
    fixture = _build_recompute_fixture(tmp_path, subdir="c3-cross-check")
    report = run_historical_recomputation(fixture["out_dir"], phases=("phase4",))
    validation = run_c3_reconciliation(fixture["out_dir"])
    assert validation["summary"]["accepted"] is True
    expected = {
        (entry["python"]["code"], entry["python"]["data_date"], entry["python"]["cost_model"]): entry["python"]
        for entry in validation["events"]
        if entry["python"]["selected"] is True
    }
    actual = {
        (row["code"], row["data_date"], row["cost_model"]): row
        for row in report["results"]["phase4"]["events"]
        if row["candidate"] == "C3"
    }
    assert set(actual) == set(expected)
    for key, left in expected.items():
        right = actual[key]
        assert right["status"] == left["status"]
        assert right["entry_date"] == left["entry_date"]
        assert right["exit_date"] == left["exit_date"]
        for field in ("net_return", "benchmark_net_return", "excess_return", "gross_return", "mdd"):
            if left[field] is None:
                assert right[field] is None
            else:
                assert right[field] == pytest.approx(left[field], rel=0, abs=1e-12)


def test_phase5_outputs_match_validation_summary_and_rebalance_counts(tmp_path):
    fixture = _build_recompute_fixture(tmp_path, subdir="c13-cross-check")
    report = run_historical_recomputation(fixture["out_dir"], phases=("phase5",))
    validation = run_c13_reconciliation(fixture["out_dir"])
    assert validation["summary"]["accepted"] is True
    summaries = {
        entry["python"]["portfolio"]: entry["python"]
        for entry in validation["events"]
        if entry["python"]["record_type"] == "summary"
    }
    phase5 = report["results"]["phase5"]
    for portfolio, summary in summaries.items():
        computed = phase5["portfolios"][portfolio]
        assert computed["metrics"]["total_return"] == summary["total_return"]
        assert computed["metrics"]["cagr"] == summary["cagr"]
        assert computed["metrics"]["vol"] == summary["vol"]
        assert computed["metrics"]["sharpe"] == summary["sharpe"]
        assert computed["metrics"]["max_drawdown"] == summary["max_drawdown"]
        assert computed["yearly"] == summary["yearly"]
        assert computed["rolling_3y"] == summary["rolling_3y"]
        assert computed["return_status"] == summary["return_status"]
        assert len(computed["rebalances"]) == summary["rebalances_count"]
        assert all("target" in row and "missing" in row and "shares_after" in row for row in computed["rebalances"])
    spreads = phase5["return_spreads"]
    for metric in ("total_return", "cagr"):
        values = spreads[metric]
        if values is not None and all(value is not None for value in values.values()):
            assert values["top_minus_broad"] == pytest.approx(
                values["top_minus_same_pool"] + values["same_pool_minus_broad"], rel=0, abs=1e-15
            )


def test_recompute_blocks_unverified_reconciliation_and_writes_no_partial_output(tmp_path, monkeypatch):
    fixture = _build_recompute_fixture(tmp_path, subdir="unverified")

    def rejected(*args, **kwargs):
        return {"summary": {"accepted": False, "n_unexplained": 1}, "events": []}

    monkeypatch.setattr("qp.research.recompute.runner.run_c3_reconciliation", rejected)
    out = tmp_path / "blocked.json"
    code = recompute_cli.main(["run", "--dataset", str(fixture["out_dir"]), "--out", str(out)])
    assert code == 1
    assert not out.exists()
    with pytest.raises(RecomputeVerificationError):
        run_historical_recomputation(fixture["out_dir"])


def test_recompute_result_writer_is_immutable_and_archive_comparison_is_read_only(tmp_path):
    fixture = _build_recompute_fixture(tmp_path, subdir="immutable")
    report = run_historical_recomputation(fixture["out_dir"], phases=("phase3", "phase4", "phase5"))
    out = tmp_path / "result.json"
    write_recompute_result(report, out)
    before = out.read_bytes()
    with pytest.raises(FileExistsError):
        write_recompute_result(report, out)
    assert out.read_bytes() == before

    old3 = tmp_path / "old3.json"
    old4 = tmp_path / "old4.json"
    old5 = tmp_path / "old5.json"
    old3.write_text(
        json.dumps(
            {
                "full_sample": {"h20": {"mean_net": 99.0}},
                "classification": {"final": "quality_fails"},
            }
        ),
        encoding="utf-8",
    )
    old4.write_text(
        json.dumps(
            {
                "candidates": {"C1": {"primary": {"mean_net": 99.0}}},
                "holm_family": {},
                "overlap_week_keys": {},
                "any_worth_v2_hypothesis": False,
                "conclusion": "old",
            }
        ),
        encoding="utf-8",
    )
    old5.write_text(
        json.dumps(
            {
                "c13": {
                    "metrics": {"total_return": 99.0},
                    "yearly": {},
                    "rolling_3y": {},
                },
                "ew_20d": {
                    "metrics": {"total_return": 98.0},
                    "yearly": {},
                    "rolling_3y": {},
                },
                "benchmark_510300": {
                    "metrics": {"total_return": 97.0},
                    "yearly": {},
                    "rolling_3y": {},
                },
            }
        ),
        encoding="utf-8",
    )
    hashes = {path: _file_sha(path) for path in (old3, old4, old5)}
    comparison = compare_archived_results(
        report,
        phase3_path=old3,
        phase4_path=old4,
        phase5_path=old5,
    )
    assert {path: _file_sha(path) for path in (old3, old4, old5)} == hashes
    assert comparison["phase3"]["sha256"] == hashes[old3]
    assert comparison["phase3"]["n_differences"] > 0
    phase4_paths = {item["path"] for item in comparison["phase4"]["differences"]}
    assert "candidates.C1.primary.mean_net" in phase4_paths
    phase5_paths = {item["path"] for item in comparison["phase5"]["differences"]}
    assert "c13.metrics.total_return" in phase5_paths
    assert "ew_broad_20d.metrics.total_return" in phase5_paths


def test_cli_writes_verification_reports_and_records_experiment(tmp_path):
    fixture = _build_recompute_fixture(tmp_path, subdir="cli")
    out = tmp_path / "out" / "result.json"
    verification_dir = tmp_path / "out" / "verification"
    experiments = tmp_path / "experiments"
    code = recompute_cli.main(
        [
            "run",
            "--dataset",
            str(fixture["out_dir"]),
            "--out",
            str(out),
            "--verification-dir",
            str(verification_dir),
            "--experiments-root",
            str(experiments),
            "--experiment-id",
            "exp-recompute-test",
        ]
    )
    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["format"] == RECOMPUTE_FORMAT
    assert (verification_dir / "c3-reconciliation.json").is_file()
    assert (verification_dir / "c13-reconciliation.json").is_file()
    assert payload["verification"]["c3"]["report_sha256"] == _file_sha(verification_dir / "c3-reconciliation.json")
    store = ExperimentStore(experiments)
    verified = store.verify_experiment("exp-recompute-test")
    assert verified["ok"] is True
    assert [item["experiment_id"] for item in store.list_experiments()] == ["exp-recompute-test"]
    metadata = store.list_experiments()[0]
    assert metadata["results_rows"] == 9
    assert (Path(metadata["path"]) / "results.parquet").is_file()
    assert "--verification-dir" in metadata["command"]
    assert "--experiments-root" in metadata["command"]

    before = out.read_bytes()
    code2 = recompute_cli.main(["run", "--dataset", str(fixture["out_dir"]), "--out", str(out)])
    assert code2 == 1
    assert out.read_bytes() == before


def test_frozen_source_snapshot_bytes_are_not_modified_by_recompute(tmp_path):
    fixture = _build_recompute_fixture(tmp_path, subdir="readonly")
    dataset_dir = Path(fixture["out_dir"])
    before = {
        path.relative_to(dataset_dir).as_posix(): _file_sha(path) for path in dataset_dir.rglob("*") if path.is_file()
    }
    run_historical_recomputation(dataset_dir, phases=("phase3", "phase4", "phase5"))
    after = {
        path.relative_to(dataset_dir).as_posix(): _file_sha(path) for path in dataset_dir.rglob("*") if path.is_file()
    }
    assert after == before


def test_archive_comparison_detects_empty_sections_bool_int_and_reports_uncompared_fields(tmp_path):
    assert values_close(False, 0) is False
    assert values_close(True, 1) is False
    assert values_close(False, False) is True
    old3 = tmp_path / "old3.json"
    old4 = tmp_path / "old4.json"
    old5 = tmp_path / "old5.json"
    old3.write_text(json.dumps({"classification": [], "full_sample": {}}), encoding="utf-8")
    old4.write_text(
        json.dumps(
            {
                "candidates": {"C1": {}},
                "holm_family": {},
                "overlap_week_keys": {},
                "any_worth_v2_hypothesis": False,
                "conclusion": "same",
            }
        ),
        encoding="utf-8",
    )
    old5.write_text(
        json.dumps(
            {
                "c13": {"metrics": {"total_return": 1.0}, "yearly": {}, "rolling_3y": {}, "navs": [1.0]},
                "ew_20d": {"metrics": {}, "yearly": {}, "rolling_3y": {}},
                "benchmark_510300": {"metrics": {}, "yearly": {}, "rolling_3y": {}},
            }
        ),
        encoding="utf-8",
    )
    report = {
        "results": {
            "phase3": {"classification": {}, "full_sample": {"h20": {}}},
            "phase4": {
                "candidates": {"C1": {"capacity": {}}},
                "holm_family": {},
                "overlap_week_keys": {},
                "any_worth_v2_hypothesis": True,
                "conclusion": "same",
            },
            "phase5": {
                "portfolios": {
                    "c13": {
                        "metrics": {"total_return": 1.0},
                        "yearly": {},
                        "rolling_3y": {},
                        "rebalances": [],
                    },
                    "ew_broad_20d": {"metrics": {}, "yearly": {}, "rolling_3y": {}},
                    "benchmark_510300": {"metrics": {}, "yearly": {}, "rolling_3y": {}},
                    "ew_same_pool_20d": {"metrics": {}, "yearly": {}, "rolling_3y": {}},
                }
            },
        }
    }
    comparison = compare_archived_results(
        report,
        phase3_path=old3,
        phase4_path=old4,
        phase5_path=old5,
    )
    phase3_paths = {(item["path"], item["change"]) for item in comparison["phase3"]["differences"]}
    assert ("classification", "changed") in phase3_paths
    assert any(path.startswith("full_sample") for path, _change in phase3_paths)
    phase4_paths = {(item["path"], item["change"]) for item in comparison["phase4"]["differences"]}
    assert ("candidates.C1.capacity", "added") in phase4_paths
    assert ("any_worth_v2_hypothesis", "changed") in phase4_paths
    phase5_uncompared = comparison["phase5"]["uncompared_fields_by_portfolio"]
    assert "navs" in phase5_uncompared["c13"]["old_only"]
    assert "rebalances" in phase5_uncompared["c13"]["new_only"]
    assert "ew_same_pool_20d" in comparison["phase5"]["new_only_portfolios"]


def test_phase_functions_require_accepted_reports_and_cli_catches_validation_error(tmp_path, monkeypatch):
    rejected = {"summary": {"accepted": False, "n_unexplained": 1}, "events": []}
    with pytest.raises(RecomputeVerificationError):
        recompute_phase4(None, None, validation_c3_report=rejected)
    with pytest.raises(RecomputeVerificationError):
        recompute_phase5(None, None, validation_c13_report=rejected)
    integrity_failed = {
        "summary": {"accepted": True, "n_unexplained": 0, "integrity_errors": [{"code": "duplicate_key"}]},
        "events": [],
    }
    with pytest.raises(RecomputeVerificationError):
        recompute_phase5(None, None, validation_c13_report=integrity_failed)
    # Invalid experiment ids are rejected before opening inputs or writing outputs.
    code = recompute_cli.main(
        [
            "run",
            "--dataset",
            str(tmp_path / "missing"),
            "--out",
            str(tmp_path / "out.json"),
            "--experiment-id",
            "bad/id",
        ]
    )
    assert code == 1
    assert not (tmp_path / "out.json").exists()
    fixture = _build_recompute_fixture(tmp_path, subdir="cli-validation-error")

    def validation_failure(*args, **kwargs):
        raise ValidationInputError("bad validation input")

    monkeypatch.setattr("qp.research.recompute.cli.run_historical_recomputation", validation_failure)
    out = tmp_path / "validation-error.json"
    code = recompute_cli.main(["run", "--dataset", str(fixture["out_dir"]), "--out", str(out)])
    assert code == 1
    assert not out.exists()


@pytest.mark.parametrize(
    "summary",
    [
        {"accepted": True, "n_unexplained": False, "integrity_errors": []},
        {"accepted": True, "n_unexplained": 0.0, "integrity_errors": []},
        {"accepted": True, "integrity_errors": []},
        {"accepted": True, "n_unexplained": 0},
        {"accepted": True, "n_unexplained": 0, "integrity_errors": "bad"},
        {"accepted": True, "n_unexplained": "0", "integrity_errors": []},
    ],
)
def test_require_accepted_report_enforces_strict_zero_and_integrity_list(summary):
    with pytest.raises(RecomputeVerificationError):
        require_accepted_report("c3", {"summary": summary})
    accepted = require_accepted_report(
        "c3", {"summary": {"accepted": True, "n_unexplained": 0, "integrity_errors": []}}
    )
    assert accepted["accepted"] is True


def test_recompute_phase3_requires_accepted_validation_report():
    from qp.research.recompute.phase3 import recompute_phase3

    rejected = {"summary": {"accepted": False, "n_unexplained": 1, "integrity_errors": []}, "events": []}
    with pytest.raises(RecomputeVerificationError):
        recompute_phase3(None, None, validation_phase3_report=rejected)


def test_recompute_phase3_rejects_validation_report_missing_frozen_events(tmp_path):
    from qp.research.recompute.phase3 import recompute_phase3
    from qp.research.validation.common import as_dataset, research_modules
    from qp.research.validation.runner_phase3 import run_phase3_reconciliation

    fixture = _build_recompute_fixture(tmp_path, subdir="phase3-coverage")
    report = run_phase3_reconciliation(fixture["out_dir"])
    assert report["summary"]["accepted"] is True
    assert report["events"]
    report["events"] = report["events"][:-1]
    with pytest.raises(RecomputeVerificationError, match="do not cover"):
        recompute_phase3(
            as_dataset(fixture["out_dir"]),
            research_modules(),
            validation_phase3_report=report,
        )
