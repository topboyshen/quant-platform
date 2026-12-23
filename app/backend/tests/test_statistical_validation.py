"""Independent statistical validation over verified recomputation results."""

from __future__ import annotations

import copy
import datetime as dt
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _research_validation_support import C13_CODES, build_c13_dataset, make_weekly_event  # noqa: E402
from test_historical_recompute import _build_recompute_fixture, _daily_event  # noqa: E402

from qp.research.freeze import ExperimentStore  # noqa: E402
from qp.research.recompute import (
    run_historical_recomputation,  # noqa: E402
    write_recompute_result,  # noqa: E402
)
from qp.research.statistics import (  # noqa: E402
    STATISTICS_FORMAT,
    STATISTICS_SCHEMA_VERSION,
    StatisticsInputError,
    StatisticsVerificationError,
    block_bootstrap_stat,
    bootstrap_stat,
    build_event_clusters,
    holm_correction,
    permutation_test,
    run_statistical_validation,
    statistics_parameters,
    write_statistics_report,
)
from qp.research.statistics import cli as statistics_cli  # noqa: E402
from qp.research.statistics.common import StatisticsWindow, report_json_bytes  # noqa: E402
from qp.research.statistics.engine import (  # noqa: E402
    CANDIDATE_MIN_CLUSTERS,
    _analyze_candidate,
    _analyze_portfolio,
    _bootstrap_robustness,
    _leave_one_year_out_clusters,
    _portfolio_interval_returns,
    _portfolio_leave_one_year_out,
    _rolling_oos_candidate,
    _split_summary,
)
from qp.signals.return_convention import RETURN_CONVENTION_VERSION  # noqa: E402


@pytest.fixture(scope="module")
def recompute_case(tmp_path_factory):
    root = tmp_path_factory.mktemp("stats-recompute")
    fixture = _build_recompute_fixture(root, subdir="stats")
    report = run_historical_recomputation(fixture["out_dir"])
    report_path = root / "recompute.json"
    write_recompute_result(report, report_path)
    return fixture, report, report_path


def test_bootstrap_block_permutation_and_holm_primitives():
    values = [0.01, 0.02, -0.01, 0.03, 0.015]
    boot = bootstrap_stat(values, "mean", n=500, seed=123)
    assert boot["n"] == 5
    assert boot["value"] == pytest.approx(sum(values) / len(values))
    assert boot["ci_low"] <= boot["ci_high"]
    assert 0.0 <= boot["p_two_sided"] <= 1.0
    assert boot == bootstrap_stat(values, "mean", n=500, seed=123)
    assert bootstrap_stat([], "mean", n=50, seed=1)["value"] is None
    assert bootstrap_stat([0.01], "mean", n=50, seed=1)["p_two_sided"] is None

    block = block_bootstrap_stat(values, "mean", block_length=2, n=500, seed=123)
    assert block["n"] == 5
    assert block["block_length"] == 2
    assert block["value"] == pytest.approx(sum(values) / len(values))
    assert block["ci_low"] <= block["ci_high"]
    assert block == block_bootstrap_stat(values, "mean", block_length=2, n=500, seed=123)

    perm = permutation_test(values, n=500, seed=7)
    assert perm["n"] == 5
    assert perm["observed_mean"] == pytest.approx(sum(values) / len(values))
    assert 0.0 <= perm["p_two_sided"] <= 1.0
    assert 0.0 <= perm["p_one_sided_positive"] <= 1.0
    assert perm == permutation_test(values, n=500, seed=7)
    positive = permutation_test([0.01, 0.02, 0.03, 0.04], n=1000, seed=7)
    assert positive["p_one_sided_positive"] <= positive["p_two_sided"]
    assert permutation_test([], n=100, seed=1)["p_two_sided"] is None

    holm = holm_correction({"A": 0.01, "B": 0.02, "C": 0.03, "D": 0.5}, family_size=4, alpha=0.05)
    assert holm["A"]["reject"] is True and holm["A"]["threshold"] == pytest.approx(0.05 / 4)
    assert holm["B"]["reject"] is False and holm["B"]["adjusted_p"] == pytest.approx(0.06)
    assert holm["C"]["reject"] is False and holm["D"]["reject"] is False
    with_none = holm_correction({"A": 0.01, "B": None}, family_size=2, alpha=0.05)
    assert with_none["A"]["reject"] is True
    assert with_none["B"]["p"] is None and with_none["B"]["reject"] is False
    assert with_none["B"]["adjusted_p"] is None


def test_build_event_clusters_groups_by_week_and_cost_and_keeps_pending_counts():
    rows = [
        {
            "candidate": "C1",
            "cost_model": "primary",
            "status": "matured",
            "decision_date": "2020-01-02",
            "net_return": 0.01,
            "excess_return": 0.005,
        },
        {
            "candidate": "C1",
            "cost_model": "primary",
            "status": "matured",
            "decision_date": "2020-01-03",
            "net_return": 0.03,
            "excess_return": 0.015,
        },
        {
            "candidate": "C1",
            "cost_model": "primary",
            "status": "pending",
            "decision_date": "2020-01-06",
            "net_return": None,
            "excess_return": None,
        },
        {
            "candidate": "C1",
            "cost_model": "double",
            "status": "matured",
            "decision_date": "2020-01-02",
            "net_return": 0.02,
            "excess_return": -0.001,
        },
        {
            "candidate": "C2",
            "cost_model": "primary",
            "status": "matured",
            "decision_date": "2020-01-02",
            "net_return": 0.99,
            "excess_return": 0.99,
        },
    ]
    clusters = build_event_clusters(rows, "C1", "primary")
    assert len(clusters) == 2
    first = clusters[0]
    assert first["week"] == [2020, 1]
    assert first["year"] == 2020
    assert first["n_events"] == 2
    assert first["n_matured"] == 2
    assert first["net"] == pytest.approx(0.02)
    assert first["excess"] == pytest.approx(0.01)
    second = clusters[1]
    assert second["week"] == [2020, 2]
    assert second["n_events"] == 1
    assert second["n_matured"] == 0
    assert second["net"] is None and second["excess"] is None
    double = build_event_clusters(rows, "C1", "double")
    assert len(double) == 1 and double[0]["net"] == pytest.approx(0.02)


def test_end_to_end_statistics_report_replays_recomputed_results(recompute_case):
    fixture, recomputed, _ = recompute_case
    first = run_statistical_validation(
        fixture["out_dir"],
        recomputed,
        bootstrap_n=200,
        permutation_n=200,
    )
    second = run_statistical_validation(
        fixture["out_dir"],
        recomputed,
        bootstrap_n=200,
        permutation_n=200,
    )
    assert json.dumps(first, ensure_ascii=False, sort_keys=True, allow_nan=False) == json.dumps(
        second, ensure_ascii=False, sort_keys=True, allow_nan=False
    )
    assert first["format"] == STATISTICS_FORMAT
    assert first["schema_version"] == STATISTICS_SCHEMA_VERSION
    assert first["parameters"]["return_convention"] == RETURN_CONVENTION_VERSION
    assert first["parameters"]["same_data_exploration"] is True
    assert first["parameters"]["independent_unseen_holdout"] is False
    assert first["parameters"]["promotion_allowed"] is False
    assert first["inputs"]["dataset"]["dataset_id"] == fixture["dataset"].manifest["dataset_id"]
    phase4 = first["results"]["phase4_candidates"]
    assert set(phase4["candidates"]) == {"C1", "C2", "C3", "C4"}
    for candidate in ("C1", "C2", "C3", "C4"):
        entry = phase4["candidates"][candidate]
        assert entry["full_sample"]["consistency"]["ok"] is True
        assert entry["full_sample"]["primary"]["permutation"]["p_two_sided"] is not None
        # This fixture ends in May 2020, so neither a full year nor a
        # multi-year period is covered by its attested research window.
        assert [row["year"] for row in entry["walk_forward_yearly"]] == [2020]
        assert entry["rolling_3y"] == []
        assert entry["splits"] == {}
        assert entry["leave_one_year_out"]["folds"]
        assert entry["rolling_oos"]["label_leakage_check_ok"] is True
        assert entry["rolling_oos"]["purge_rule"]
        assert entry["bootstrap_robustness"]["seeds"]
    assert phase4["phase3_t20_cross_check"]["ok"] is True
    assert set(phase4["holm"]["full_sample"]) == {"C1", "C2", "C3", "C4"}
    phase5 = first["results"]["phase5_portfolios"]
    assert set(phase5["portfolios"]) == {"c13", "ew_same_pool_20d", "ew_broad_20d", "benchmark_510300"}
    for name in ("c13", "ew_same_pool_20d", "ew_broad_20d"):
        entry = phase5["portfolios"][name]
        assert entry["yearly_consistency"]["ok"] is True
        assert entry["period_returns"]["available"] is True
        assert entry["period_returns"]["n"] >= 1
        assert entry["leave_one_year_out"]["base_years"] == []
        assert entry["leave_one_year_out"]["partial_years_excluded"] == [2020]
    assert phase5["portfolios"]["benchmark_510300"]["period_returns"]["available"] is False
    assert phase5["paired_comparisons"]
    assert first["summary"]["promotion_allowed"] is False
    assert first["summary"]["independent_unseen_holdout"] is False
    assert first["summary"]["rolling_oos_label_leakage_checks_ok"] is True
    audit = first["results"]["dataset_audits"]["survivorship_bias"]
    assert audit["performed"] is True
    assert audit["point_in_time_universe_history_available"] is False
    assert first["summary"]["survivorship_bias_check"]["performed"] is True
    assert "survivorship_bias_risk_detected_static_current_pool" in first["summary"]["warnings"]


def test_statistics_use_verified_window_for_2027_events(tmp_path):
    start = dt.date(2027, 1, 4)
    decision = dt.date(2027, 1, 15)
    weekly = [
        make_weekly_event(
            code,
            decision,
            allowed_first=allowed,
            allowed_any=allowed,
            allowed_dates=[decision] if allowed else [],
            data_date=decision,
            first_level="critical",
        )
        for code, allowed in ((C13_CODES[0], True), (C13_CODES[1], False))
    ]
    fixture = build_c13_dataset(
        tmp_path,
        start=start,
        end=start + dt.timedelta(days=49),
        prehistory_start=start - dt.timedelta(days=560),
        weekly_events_rows=weekly,
        daily_events_rows=[_daily_event(C13_CODES[2], decision)],
    )
    path = fixture["out_dir"]
    report = run_statistical_validation(path, run_historical_recomputation(path), bootstrap_n=20, permutation_n=20)
    params = report["parameters"]
    assert params["walk_forward_years"] == params["partial_years"] == [2027]
    assert params["full_years"] == params["rolling_windows"] == params["rolling_oos_test_years"] == []
    assert all("2026" not in warning for warning in report["summary"]["warnings"])
    for entry in report["results"]["phase4_candidates"]["candidates"].values():
        assert entry["stability"]["years_with_clusters"] == [2027]
        assert entry["walk_forward_yearly"][0]["n_clusters"] == entry["full_sample"]["primary"]["n_clusters"] > 0
        assert entry["leave_one_year_out"]["folds"]["2027"]["partial_dropped"]
        assert entry["rolling_oos"]["test_years"] == []
    for entry in report["results"]["phase5_portfolios"]["portfolios"].values():
        assert entry["yearly"]["partial_year_return"] == entry["yearly"]["returns"]["2027"]
        assert entry["rolling_3y_calendar"]["windows"] == []


def test_statistics_year_windows_preserve_registered_splits_and_mark_both_partial_edges():
    historical = statistics_parameters(bootstrap_n=10, permutation_n=10)
    assert historical["walk_forward_years"] == list(range(2020, 2027))
    assert historical["full_years"] == list(range(2020, 2026))
    assert historical["partial_years"] == [2026]
    assert historical["rolling_oos_test_years"] == list(range(2021, 2026))
    assert set(historical["splits"]) == {"early_2020_2022", "late_2023_2025"}

    window = StatisticsWindow.from_manifest({"start": "2025-09-01", "end": "2029-03-31"})
    parameters = statistics_parameters(bootstrap_n=10, permutation_n=10, window=window)
    assert parameters["walk_forward_years"] == list(range(2025, 2030))
    assert parameters["full_years"] == [2026, 2027, 2028]
    assert parameters["partial_year"] is None
    assert parameters["partial_years"] == [2025, 2029]
    assert parameters["rolling_oos_test_years"] == [2027, 2028]
    assert parameters["rolling_windows"] == [[2025, 2027], [2026, 2028], [2027, 2029]]
    assert parameters["splits"] == {}
    portfolio = {
        "return_status": "available",
        "metrics": {"total_return": 1.01**5 - 1},
        "yearly": {str(year): 0.01 for year in window.years},
        "rebalances": [],
    }
    entry, errors = _analyze_portfolio("c13", portfolio, nboot=10, nperm=10, window=window)
    assert errors == []
    assert entry["yearly"]["partial_year_returns"] == {"2025": 0.01, "2029": 0.01}
    assert entry["leave_one_year_out"]["base_years"] == [2026, 2027, 2028]
    assert [row["partial_years"] for row in entry["rolling_3y_calendar"]["windows"]] == [[2025], [], [2029]]


def test_leave_one_year_out_rolling_oos_purge_and_bootstrap_robustness():
    clusters = [
        {"year": 2020, "net": 0.01, "excess": 0.005, "n_events": 2, "n_matured": 2},
        {"year": 2021, "net": 0.02, "excess": 0.01, "n_events": 1, "n_matured": 1},
        {"year": 2022, "net": -0.03, "excess": -0.01, "n_events": 1, "n_matured": 1},
    ]
    loyo = _leave_one_year_out_clusters(clusters, min_clusters=1)
    assert set(loyo["folds"]) == {"2020", "2021", "2022"}
    assert loyo["folds"]["2020"]["mean_net"] == pytest.approx(-0.005)
    assert loyo["folds"]["2022"]["positive_mean_net"] is True
    assert loyo["all_remaining_positive"] is False

    robust = _bootstrap_robustness(clusters, nboot=120)
    assert robust["seeds"] == [20261210, 20261211, 20261212]
    assert robust["n_draws_per_seed"] == 120
    assert len(robust["results"]) == 3

    rows = [
        {
            "candidate": "C1",
            "cost_model": "primary",
            "status": "matured",
            "decision_date": "2020-06-01",
            "exit_date": "2020-06-30",
            "net_return": 0.01,
            "excess_return": 0.005,
        },
        {
            "candidate": "C1",
            "cost_model": "primary",
            "status": "matured",
            "decision_date": "2020-12-20",
            "exit_date": "2021-01-09",
            "net_return": 0.02,
            "excess_return": 0.01,
        },
        {
            "candidate": "C1",
            "cost_model": "primary",
            "status": "matured",
            "decision_date": "2021-03-01",
            "exit_date": "2021-03-30",
            "net_return": 0.015,
            "excess_return": 0.004,
        },
        {
            "candidate": "C1",
            "cost_model": "primary",
            "status": "matured",
            "decision_date": "2022-02-01",
            "exit_date": "2022-03-01",
            "net_return": -0.01,
            "excess_return": -0.002,
        },
    ]
    rolling = _rolling_oos_candidate(rows, "C1", "primary", nboot=40, nperm=40, min_clusters=1)
    assert rolling["label_leakage_check_ok"] is True
    fold_2021 = next(fold for fold in rolling["folds"] if fold["test_year"] == 2021)
    assert fold_2021["n_train_events"] == 1
    assert fold_2021["n_purged_training_label_overlap"] == 1
    assert fold_2021["n_test_events"] == 1
    assert fold_2021["test_sample_ok"] is True
    assert fold_2021["positive_test_mean_net"] is True
    assert fold_2021["sign_consistent_with_train"] is True
    assert fold_2021["label_overlap_check_ok"] is True
    fold_2022 = next(fold for fold in rolling["folds"] if fold["test_year"] == 2022)
    assert fold_2022["n_test_events"] == 1
    assert fold_2022["positive_test_mean_net"] is False
    assert fold_2022["sign_consistent_with_train"] is False
    assert rolling["pooled_oos"]["n_events"] == 2
    assert rolling["positive_test_years"] == [2021]

    yearly = {str(year): 0.1 for year in range(2020, 2026)}
    portfolio_loyo = _portfolio_leave_one_year_out(yearly)
    assert portfolio_loyo["all_available_folds_positive"] is True
    assert portfolio_loyo["folds"]["2020"]["remaining_years"] == [2021, 2022, 2023, 2024, 2025]
    assert portfolio_loyo["folds"]["2020"]["cumulative_return"] == pytest.approx(1.1**5 - 1)
    incomplete = _portfolio_leave_one_year_out({"2020": 0.1, "2021": 0.2})
    assert incomplete["all_available_folds_positive"] is False
    assert incomplete["folds"]["2020"]["available"] is False


def test_statistics_validation_blocks_tampered_or_unverified_inputs(recompute_case):
    fixture, recomputed, _ = recompute_case

    bad_verification = copy.deepcopy(recomputed)
    bad_verification["verification"]["c3"]["accepted"] = False
    with pytest.raises(StatisticsInputError):
        run_statistical_validation(fixture["out_dir"], bad_verification, bootstrap_n=50, permutation_n=50)

    bad_dataset = copy.deepcopy(recomputed)
    bad_dataset["dataset"]["manifest_sha256"] = "0" * 64
    with pytest.raises(StatisticsInputError):
        run_statistical_validation(fixture["out_dir"], bad_dataset, bootstrap_n=50, permutation_n=50)

    bad_number = copy.deepcopy(recomputed)
    bad_number["results"]["phase4"]["candidates"]["C1"]["primary"]["mean_net"] += 0.01
    with pytest.raises(StatisticsVerificationError):
        run_statistical_validation(fixture["out_dir"], bad_number, bootstrap_n=50, permutation_n=50)

    bad_format = copy.deepcopy(recomputed)
    bad_format["format"] = "not-a-recompute-report"
    with pytest.raises(StatisticsInputError):
        run_statistical_validation(fixture["out_dir"], bad_format, bootstrap_n=50, permutation_n=50)


def test_statistics_cli_writes_immutable_report_and_experiment(recompute_case, tmp_path):
    fixture, _, report_path = recompute_case
    out = tmp_path / "stats" / "report.json"
    experiments = tmp_path / "stats-experiments"
    code = statistics_cli.main(
        [
            "validate",
            "--dataset",
            str(fixture["out_dir"]),
            "--recompute-report",
            str(report_path),
            "--out",
            str(out),
            "--experiments-root",
            str(experiments),
            "--experiment-id",
            "exp-statistics-test",
        ]
    )
    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["format"] == STATISTICS_FORMAT
    store = ExperimentStore(experiments)
    verified = store.verify_experiment("exp-statistics-test")
    assert verified["ok"] is True
    metadata = store.list_experiments()[0]
    assert metadata["results_rows"] >= 1
    assert (Path(metadata["path"]) / "results.parquet").is_file()
    before = out.read_bytes()
    code2 = statistics_cli.main(
        [
            "validate",
            "--dataset",
            str(fixture["out_dir"]),
            "--recompute-report",
            str(report_path),
            "--out",
            str(out),
        ]
    )
    assert code2 == 1
    assert out.read_bytes() == before
    with pytest.raises(FileExistsError):
        write_statistics_report(payload, out)

    bad_out = tmp_path / "stats" / "rejected.json"
    bad_report = tmp_path / "stats" / "bad.json"
    tampered = copy.deepcopy(json.loads(report_path.read_text(encoding="utf-8")))
    tampered["verification"]["c13"]["accepted"] = False
    bad_report.write_text(json.dumps(tampered), encoding="utf-8")
    code3 = statistics_cli.main(
        [
            "validate",
            "--dataset",
            str(fixture["out_dir"]),
            "--recompute-report",
            str(bad_report),
            "--out",
            str(bad_out),
        ]
    )
    assert code3 == 1
    assert not bad_out.exists()


def test_portfolio_rolling_splits_and_paired_intervals_with_multi_year_data():
    from qp.research.statistics.engine import _analyze_portfolio, _paired_comparisons

    def portfolio(navs):
        intervals = [navs[i] / navs[i - 1] - 1.0 for i in range(1, len(navs))]
        yearly = {str(year): 0.02 for year in range(2020, 2027)}
        total = 1.0
        for value in yearly.values():
            total *= 1.0 + value
        return {
            "return_status": "available",
            "metrics": {"total_return": total - 1.0},
            "yearly": yearly,
            "rebalances": [
                {"execute_date": f"{2020 + i}-01-0{2 + i % 7}", "nav_close": value} for i, value in enumerate(navs)
            ],
            "interval_count": len(intervals),
        }

    c13 = portfolio([100.0, 110.0, 99.0])
    broad = portfolio([100.0, 105.0, 104.0])
    entry, errors = _analyze_portfolio("c13", c13, nboot=50, nperm=50)
    assert errors == []
    assert entry["yearly_consistency"]["ok"] is True
    assert entry["rolling_3y_calendar"]["available_windows"] == 5
    assert entry["rolling_3y_calendar"]["positive_windows"] == [
        "2020-2022",
        "2021-2023",
        "2022-2024",
        "2023-2025",
        "2024-2026",
    ]
    assert entry["splits"]["early_2020_2022"]["available"] is True
    assert entry["splits"]["late_2023_2025"]["annualized"] == pytest.approx(0.02)
    assert entry["period_returns"]["available"] is True
    assert entry["period_returns"]["n"] == 2
    assert entry["period_returns"]["mean"] == pytest.approx(0.0)
    paired = _paired_comparisons(
        {"c13": c13, "ew_same_pool_20d": broad, "ew_broad_20d": broad},
        nboot=50,
        nperm=50,
    )
    comparison = paired["c13_minus_ew_same_pool_20d"]
    assert comparison["available"] is True
    assert comparison["n"] == 2
    assert comparison["start_date"] == "2020-01-02"
    assert comparison["end_date"] == "2022-01-04"
    assert comparison["mean_diff"] == pytest.approx(((0.1 - 0.05) + (-0.1 - (-1.0 / 105.0))) / 2)


def test_verification_gates_reject_typed_counts_integrity_and_malformed_shapes(recompute_case):
    fixture, recomputed, _ = recompute_case
    bad_cases = []
    for bad_value in (False, 0.9, "0", None):
        bad = copy.deepcopy(recomputed)
        bad["verification"]["c3"]["n_unexplained"] = bad_value
        bad_cases.append(bad)
    for bad_value in (False, "0", None):
        bad = copy.deepcopy(recomputed)
        bad["verification"]["c13"]["summary"]["n_unexplained"] = bad_value
        bad_cases.append(bad)
    bad = copy.deepcopy(recomputed)
    bad["verification"]["c3"]["summary"]["integrity_errors"] = ["boom"]
    bad_cases.append(bad)
    bad = copy.deepcopy(recomputed)
    bad["results"]["phase4"]["candidates"]["C1"] = None
    bad_cases.append(bad)
    bad = copy.deepcopy(recomputed)
    bad["results"]["phase4"]["candidates"]["C1"]["primary"] = None
    bad_cases.append(bad)
    bad = copy.deepcopy(recomputed)
    bad["results"]["phase3"]["full_sample"] = None
    bad_cases.append(bad)
    bad = copy.deepcopy(recomputed)
    bad["results"]["phase4"]["meta"]["min_clusters"]["C1"] = 0
    bad_cases.append(bad)
    for bad in bad_cases:
        with pytest.raises(StatisticsInputError):
            run_statistical_validation(fixture["out_dir"], bad, bootstrap_n=20, permutation_n=20)
    with pytest.raises(ValueError):
        bootstrap_stat([0.1, float("nan")], "mean", n=10)
    with pytest.raises(ValueError):
        block_bootstrap_stat([float("inf")], "mean", n=10)
    with pytest.raises(ValueError):
        permutation_test([0.1, float("nan")], n=10)


def test_split_threshold_is_fixed_12_and_full_sample_requires_three_years():
    assert CANDIDATE_MIN_CLUSTERS == {"C1": 30, "C2": 12, "C3": 12, "C4": 12}
    usable = []
    for year in (2020, 2021, 2022):
        for index in range(4):
            usable.append({"year": year, "net": 0.01 + index * 0.001, "excess": 0.005, "n_events": 1, "n_matured": 1})
    split = _split_summary(usable, [], (2020, 2021, 2022), nboot=20, nperm=20, min_clusters=12)
    assert split["n_clusters"] == 12 and split["sample_ok"] is True

    def events_for(years):
        rows = []
        for year in years:
            for week in range(10):
                day = dt.date(year, 1, 6) + dt.timedelta(weeks=week)
                rows.append(
                    {
                        "candidate": "C1",
                        "cost_model": "primary",
                        "status": "matured",
                        "decision_date": day.isoformat(),
                        "net_return": 0.01,
                        "excess_return": 0.005,
                    }
                )
        return rows

    published = {"primary": {}, "auxiliary": {}, "double_cost": {}}
    one_year, _ = _analyze_candidate(events_for((2020,)), "C1", published, min_clusters=30, nboot=20, nperm=20)
    assert one_year["full_sample"]["n_clusters"] == 10
    assert one_year["full_sample"]["primary"]["sample_ok"] is False
    three_years, _ = _analyze_candidate(
        events_for((2020, 2021, 2022)), "C1", published, min_clusters=30, nboot=20, nperm=20
    )
    assert three_years["full_sample"]["n_clusters"] == 30
    assert three_years["full_sample"]["primary"]["sample_ok"] is True
    two_years, _ = _analyze_candidate(events_for((2020, 2021)), "C1", published, min_clusters=30, nboot=20, nperm=20)
    assert two_years["full_sample"]["n_clusters"] == 20
    assert two_years["full_sample"]["primary"]["sample_ok"] is False


def test_strict_json_rejects_nonfinite_before_creating_file_and_edge_portfolios(tmp_path):
    with pytest.raises(ValueError):
        report_json_bytes({"x": float("nan")})
    with pytest.raises(ValueError):
        report_json_bytes({"x": [float("inf")]})
    out = tmp_path / "nonfinite.json"
    with pytest.raises(ValueError):
        write_statistics_report({"x": float("nan")}, out)
    assert not out.exists()

    negative = {
        "return_status": "available",
        "metrics": {"total_return": -3.0},
        "yearly": {"2020": -3.0, "2021": 0.0, "2022": 0.0},
        "rebalances": [],
    }
    entry, errors = _analyze_portfolio("c13", negative, nboot=20, nperm=20)
    assert errors == []
    assert entry["rolling_3y_calendar"]["windows"][0]["available"] is True
    assert entry["rolling_3y_calendar"]["windows"][0]["annualized"] is None
    assert entry["splits"]["early_2020_2022"]["annualized"] is None
    json.dumps(entry, allow_nan=False)

    with pytest.raises(StatisticsVerificationError):
        _portfolio_interval_returns(
            {
                "rebalances": [
                    {"execute_date": "2020-01-02", "nav_close": 100.0},
                    {"execute_date": "2020-01-02", "nav_close": 101.0},
                ]
            }
        )
    for bad_nav in (0.0, -1.0, float("nan")):
        with pytest.raises(StatisticsVerificationError):
            _portfolio_interval_returns({"rebalances": [{"execute_date": "2020-01-02", "nav_close": bad_nav}]})


def test_statistics_cli_failure_paths_leave_no_output_and_audit_failures(recompute_case, tmp_path):
    fixture, _, report_path = recompute_case
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not-json", encoding="utf-8")
    malformed_out = tmp_path / "malformed-out.json"
    malformed_experiments = tmp_path / "malformed-experiments"
    code = statistics_cli.main(
        [
            "validate",
            "--dataset",
            str(fixture["out_dir"]),
            "--recompute-report",
            str(bad_json),
            "--out",
            str(malformed_out),
            "--experiments-root",
            str(malformed_experiments),
            "--experiment-id",
            "exp-malformed-json",
        ]
    )
    assert code == 1
    assert not malformed_out.exists()
    malformed_store = ExperimentStore(malformed_experiments)
    assert [item["experiment_id"] for item in malformed_store.list_failures()] == ["exp-malformed-json"]
    assert malformed_store.verify_experiment("exp-malformed-json")["ok"] is True

    first_out = tmp_path / "first.json"
    experiments = tmp_path / "dup-experiments"
    assert (
        statistics_cli.main(
            [
                "validate",
                "--dataset",
                str(fixture["out_dir"]),
                "--recompute-report",
                str(report_path),
                "--out",
                str(first_out),
                "--experiments-root",
                str(experiments),
                "--experiment-id",
                "dup-exp",
            ]
        )
        == 0
    )
    second_out = tmp_path / "second.json"
    code = statistics_cli.main(
        [
            "validate",
            "--dataset",
            str(fixture["out_dir"]),
            "--recompute-report",
            str(report_path),
            "--out",
            str(second_out),
            "--experiments-root",
            str(experiments),
            "--experiment-id",
            "dup-exp",
        ]
    )
    assert code == 1
    assert not second_out.exists()
    store = ExperimentStore(experiments)
    assert [item["experiment_id"] for item in store.list_experiments()] == ["dup-exp"]

    nul_out = tmp_path / "nul.json"
    code = statistics_cli.main(
        [
            "validate",
            "--dataset",
            str(fixture["out_dir"]),
            "--recompute-report",
            str(report_path),
            "--out",
            str(nul_out),
            "--experiments-root",
            str(experiments),
            "--experiment-id",
            "bad\x00id",
        ]
    )
    assert code == 1
    assert not nul_out.exists()


@pytest.mark.parametrize("case", ["phase4", "phase3"])
def test_statistics_gate_requires_all_four_verification_reports(recompute_case, case):
    fixture, recomputed, _ = recompute_case
    missing = copy.deepcopy(recomputed)
    del missing["verification"][case]
    with pytest.raises(StatisticsInputError):
        run_statistical_validation(fixture["out_dir"], missing, bootstrap_n=20, permutation_n=20)
    rejected = copy.deepcopy(recomputed)
    rejected["verification"][case]["accepted"] = False
    with pytest.raises(StatisticsInputError):
        run_statistical_validation(fixture["out_dir"], rejected, bootstrap_n=20, permutation_n=20)
    bad_count = copy.deepcopy(recomputed)
    bad_count["verification"][case]["n_unexplained"] = False
    with pytest.raises(StatisticsInputError):
        run_statistical_validation(fixture["out_dir"], bad_count, bootstrap_n=20, permutation_n=20)
