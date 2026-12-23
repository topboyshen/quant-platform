"""B2 regression tests: reconciliation coverage and statistical evidence contracts."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from test_historical_recompute import _build_recompute_fixture

from qp.research.recompute import run_historical_recomputation, write_recompute_result
from qp.research.recompute.runner import _verify_case
from qp.research.statistics import StatisticsInputError, run_statistical_validation
from qp.research.validation import reconcile_results, run_c3_reconciliation
from qp.research.validation import runner as c3_runner
from qp.research.validation import runner_c13 as c13_runner
from qp.research.validation import runner_phase3 as phase3_runner
from qp.research.validation import runner_phase4 as phase4_runner
from qp.research.validation.expected import expected_c3_keys
from qp.research.validation.parameters import C3_COMPARE_FIELDS, COST_MODELS


@pytest.fixture(scope="module")
def evidence_bundle(tmp_path_factory):
    root = tmp_path_factory.mktemp("b2-evidence")
    fixture = _build_recompute_fixture(root, subdir="evidence-memory")
    recomputed = run_historical_recomputation(fixture["out_dir"])
    return fixture, recomputed, root


@pytest.fixture(scope="module")
def file_evidence_bundle(tmp_path_factory):
    root = tmp_path_factory.mktemp("b2-evidence-files")
    fixture = _build_recompute_fixture(root, subdir="evidence-files")
    verification_dir = root / "verification"
    recomputed = run_historical_recomputation(fixture["out_dir"], verification_dir=verification_dir)
    report_path = root / "recompute.json"
    write_recompute_result(recomputed, report_path)
    return fixture, recomputed, report_path, verification_dir


def test_reconcile_rejects_empty_keys_missing_fields_and_expected_coverage_gaps():
    key_fields = ("event_id", "cost_model")
    compare_fields = ("status", "net_return")
    row = {"event_id": "e1", "cost_model": "primary", "status": "matured", "net_return": 0.1}

    empty = reconcile_results(
        "c3_t20", left_rows=[], right_rows=[], key_fields=key_fields, compare_fields=compare_fields
    )
    assert empty["summary"]["accepted"] is False
    assert empty["summary"]["no_events"] is True
    assert any(item["code"] == "empty_results" for item in empty["summary"]["integrity_errors"])

    blank_rows = reconcile_results(
        "c3_t20", left_rows=[{}], right_rows=[{}], key_fields=key_fields, compare_fields=compare_fields
    )
    assert blank_rows["summary"]["accepted"] is False
    assert {item["code"] for item in blank_rows["summary"]["integrity_errors"]} >= {"empty_key"}

    for bad_row in (
        {**row, "event_id": ""},
        {**row, "event_id": None},
        {**row, "event_id": None, "cost_model": None},
    ):
        report = reconcile_results(
            "c3_t20",
            left_rows=[bad_row],
            right_rows=[bad_row],
            key_fields=key_fields,
            compare_fields=compare_fields,
        )
        assert report["summary"]["accepted"] is False
        assert any(item["code"] == "empty_key" for item in report["summary"]["integrity_errors"])

    duplicate = reconcile_results(
        "c3_t20",
        left_rows=[row, row],
        right_rows=[row],
        key_fields=key_fields,
        compare_fields=compare_fields,
    )
    assert duplicate["summary"]["accepted"] is False
    assert any(item["code"] == "duplicate_key" for item in duplicate["summary"]["integrity_errors"])

    both_missing_field = reconcile_results(
        "c3_t20",
        left_rows=[{"event_id": "e1", "cost_model": "primary", "status": "matured"}],
        right_rows=[{"event_id": "e1", "cost_model": "primary", "status": "matured"}],
        key_fields=key_fields,
        compare_fields=compare_fields,
    )
    assert both_missing_field["summary"]["accepted"] is False
    assert any(item["code"] == "missing_field" for item in both_missing_field["summary"]["integrity_errors"])

    # A field present with a business-allowed null value on both sides is not a missing field.
    both_null = reconcile_results(
        "c3_t20",
        left_rows=[
            {"event_id": "e1", "cost_model": "primary", "status": "pending", "entry_date": None, "net_return": None}
        ],
        right_rows=[
            {"event_id": "e1", "cost_model": "primary", "status": "pending", "entry_date": None, "net_return": None}
        ],
        key_fields=key_fields,
        compare_fields=("status", "entry_date", "net_return"),
    )
    assert both_null["summary"]["accepted"] is True
    assert both_null["summary"]["difference_count"] == 0

    missing_expected = reconcile_results(
        "c3_t20",
        left_rows=[row],
        right_rows=[row],
        key_fields=key_fields,
        compare_fields=compare_fields,
        expected_keys=[("e1", "primary"), ("e2", "primary")],
    )
    assert missing_expected["summary"]["accepted"] is False
    assert missing_expected["summary"]["coverage_complete"] is False
    assert missing_expected["summary"]["n_missing_expected_keys"] == 1
    assert any(item["code"] == "missing_expected_key" for item in missing_expected["summary"]["integrity_errors"])

    unexpected = reconcile_results(
        "c3_t20",
        left_rows=[row],
        right_rows=[row],
        key_fields=key_fields,
        compare_fields=compare_fields,
        expected_keys=[("e2", "primary")],
    )
    assert unexpected["summary"]["accepted"] is False
    assert any(item["code"] == "unexpected_key" for item in unexpected["summary"]["integrity_errors"])


def _patch_drop_same_key(monkeypatch, module, python_name: str, sql_name: str, key_fields: tuple[str, ...]):
    original_python = getattr(module, python_name)
    original_sql = getattr(module, sql_name)
    state: dict[str, tuple] = {}

    def python_wrapper(*args, **kwargs):
        result = dict(original_python(*args, **kwargs))
        rows = list(result["rows"])
        dropped = rows.pop(0)
        state["key"] = tuple(dropped.get(field) for field in key_fields)
        result["rows"] = rows
        return result

    def sql_wrapper(*args, **kwargs):
        result = dict(original_sql(*args, **kwargs))
        dropped_key = state.get("key")
        result["rows"] = [row for row in result["rows"] if tuple(row.get(field) for field in key_fields) != dropped_key]
        return result

    monkeypatch.setattr(module, python_name, python_wrapper)
    monkeypatch.setattr(module, sql_name, sql_wrapper)


@pytest.mark.parametrize("stage", ["c3", "c13", "phase3", "phase4"])
def test_stage_runner_rejects_key_missing_from_both_engines(evidence_bundle, monkeypatch, stage):
    fixture, _recomputed, _root = evidence_bundle
    if stage == "c3":
        _patch_drop_same_key(monkeypatch, c3_runner, "run_c3_python", "run_c3_sql", ("event_id", "cost_model"))
        report = c3_runner.run_c3_reconciliation(fixture["out_dir"])
    elif stage == "c13":
        _patch_drop_same_key(
            monkeypatch, c13_runner, "run_c13_python", "run_c13_sql", ("record_type", "portfolio", "execute_date")
        )
        report = c13_runner.run_c13_reconciliation(fixture["out_dir"])
    elif stage == "phase3":
        _patch_drop_same_key(
            monkeypatch,
            phase3_runner,
            "run_phase3_python",
            "run_phase3_sql",
            ("horizon", "cost_model", "code", "data_date"),
        )
        report = phase3_runner.run_phase3_reconciliation(fixture["out_dir"])
    else:
        _patch_drop_same_key(
            monkeypatch,
            phase4_runner,
            "run_phase4_python",
            "run_phase4_sql",
            ("candidate", "cost_model", "code", "data_date"),
        )
        report = phase4_runner.run_phase4_reconciliation(fixture["out_dir"])
    summary = report["summary"]
    assert summary["accepted"] is False
    assert summary["coverage_complete"] is False
    assert summary["n_missing_expected_keys"] >= 1
    assert any(item["code"] == "missing_expected_key" for item in summary["integrity_errors"])
    assert summary["n_expected_keys"] == summary["n_keys"] + summary["n_missing_expected_keys"]


def test_valid_recomputation_passes_statistics_in_memory(evidence_bundle):
    fixture, recomputed, _root = evidence_bundle
    report = run_statistical_validation(fixture["out_dir"], recomputed, bootstrap_n=20, permutation_n=20)
    assert report["inputs"]["recompute_report"]["content_sha256"]
    for case in ("c3", "c13", "phase4", "phase3"):
        entry = report["inputs"]["recompute_report"]["verification"][case]
        assert entry["accepted"] is True
        assert entry["n_keys"] > 0
        assert entry["report_sha256"]


def _mutate_zero_coverage(entry):
    entry["summary"]["n_keys"] = 0
    entry["summary"]["n_matched_keys"] = 0
    entry["n_keys"] = 0


def _mutate_zero_matched_only(entry):
    entry["summary"]["n_matched_keys"] = 0


def _mutate_zero_entry_n_keys(entry):
    entry["n_keys"] = 0


def _mutate_remove_sha(entry):
    entry.pop("report_sha256")


def _mutate_zero_sha(entry):
    entry["report_sha256"] = "0" * 64


def _mutate_remove_summary(entry):
    entry.pop("summary")


def _mutate_rejected_status(entry):
    entry["summary"]["accepted"] = False


def _mutate_changed_coverage(entry):
    entry["summary"]["n_keys"] += 1
    entry["summary"]["n_matched_keys"] += 1
    if "n_expected_keys" in entry["summary"]:
        entry["summary"]["n_expected_keys"] += 1
    if "n_keys" in entry:
        entry["n_keys"] += 1


MUTATIONS = {
    "zero_coverage": _mutate_zero_coverage,
    "zero_matched_only": _mutate_zero_matched_only,
    "zero_entry_n_keys": _mutate_zero_entry_n_keys,
    "remove_sha": _mutate_remove_sha,
    "zero_sha": _mutate_zero_sha,
    "remove_summary": _mutate_remove_summary,
    "rejected_status": _mutate_rejected_status,
    "changed_coverage": _mutate_changed_coverage,
}


@pytest.mark.parametrize("stage", ["c3", "c13", "phase4", "phase3"])
@pytest.mark.parametrize("mutation", sorted(MUTATIONS))
def test_statistics_rejects_single_condition_mutation_per_stage(evidence_bundle, stage, mutation):
    fixture, recomputed, _root = evidence_bundle
    bad = copy.deepcopy(recomputed)
    MUTATIONS[mutation](bad["verification"][stage])
    with pytest.raises(StatisticsInputError):
        run_statistical_validation(fixture["out_dir"], bad, bootstrap_n=20, permutation_n=20)


@pytest.mark.parametrize("stage", ["c3", "c13", "phase4", "phase3"])
def test_statistics_rejects_no_events_marker_per_stage(evidence_bundle, stage):
    fixture, recomputed, _root = evidence_bundle
    bad = copy.deepcopy(recomputed)
    bad["verification"][stage]["summary"]["no_events"] = True
    with pytest.raises(StatisticsInputError):
        run_statistical_validation(fixture["out_dir"], bad, bootstrap_n=20, permutation_n=20)


def test_statistics_verifies_report_sha256_from_files_and_memory(file_evidence_bundle):
    fixture, recomputed, report_path, verification_dir = file_evidence_bundle
    for case in ("c3", "c13", "phase4", "phase3"):
        assert "path" in recomputed["verification"][case]
        assert recomputed["verification"][case]["report_sha256"]

    # In-memory dict whose verification entries point at the written report files.
    in_memory = run_statistical_validation(fixture["out_dir"], recomputed, bootstrap_n=20, permutation_n=20)
    assert in_memory["inputs"]["recompute_report"]["verification"]["c3"]["accepted"] is True

    # File path call reads the recompute report from disk and still verifies each report.
    from_file = run_statistical_validation(
        fixture["out_dir"],
        json.loads(report_path.read_text(encoding="utf-8")),
        recompute_report_path=report_path,
        bootstrap_n=20,
        permutation_n=20,
    )
    assert from_file["inputs"]["recompute_report"]["file_sha256"]

    # Changing one byte of the original verification report breaks report_sha256.
    target = verification_dir / "c13-reconciliation.json"
    target.chmod(0o644)
    original = target.read_bytes()
    target.write_bytes(original + b" ")
    try:
        with pytest.raises(StatisticsInputError, match="digest"):
            run_statistical_validation(fixture["out_dir"], recomputed, bootstrap_n=20, permutation_n=20)
    finally:
        target.write_bytes(original)

    # Removing the verification report file makes the evidence unavailable.
    target.unlink()
    try:
        with pytest.raises(StatisticsInputError, match="unreadable"):
            run_statistical_validation(fixture["out_dir"], recomputed, bootstrap_n=20, permutation_n=20)
    finally:
        target.write_bytes(original)
    valid = run_statistical_validation(fixture["out_dir"], recomputed, bootstrap_n=20, permutation_n=20)
    assert valid["summary"]["phase4_full_replication_ok"] in (True, False)


@pytest.mark.parametrize("case", ["c3", "c13", "phase3", "phase4"])
def test_statistics_rejects_duplicate_event_replacing_expected(evidence_bundle, case):
    fixture, original, _root = evidence_bundle
    handle = fixture["dataset"]
    report = copy.deepcopy(original)
    verification = report["verification"][case]["report"]
    events = verification["events"]
    assert events[0]["key"] != events[1]["key"]
    events[1] = copy.deepcopy(events[0])
    report["verification"][case] = _verify_case(case, verification, embed_report=True)[0]
    with pytest.raises(StatisticsInputError):
        run_statistical_validation(handle, report, bootstrap_n=20, permutation_n=20)


def test_statistics_rejects_same_size_report_for_different_c3_models(evidence_bundle):
    fixture, original, _root = evidence_bundle
    handle = fixture["dataset"]
    report = copy.deepcopy(original)
    models = {
        "primary": COST_MODELS["primary"],
        "triple": dict(COST_MODELS["double"], name="triple", slippage=0.0015),
    }
    other = run_c3_reconciliation(handle, cost_models=models)
    assert other["summary"]["accepted"] is True
    assert other["summary"]["n_keys"] == report["verification"]["c3"]["n_keys"]
    report["verification"]["c3"] = _verify_case("c3", other, embed_report=True)[0]
    with pytest.raises(StatisticsInputError):
        run_statistical_validation(handle, report, bootstrap_n=20, permutation_n=20)


@pytest.mark.parametrize(("field", "value"), [("no_events", True), ("coverage_complete", False)])
def test_statistics_rejects_conflicting_verification_metadata(evidence_bundle, field, value):
    fixture, original, _root = evidence_bundle
    handle = fixture["dataset"]
    report = copy.deepcopy(original)
    report["verification"]["c3"][field] = value
    with pytest.raises(StatisticsInputError):
        run_statistical_validation(handle, report, bootstrap_n=20, permutation_n=20)


def test_c3_rejects_null_business_fields_despite_valid_keys(evidence_bundle):
    fixture, _original, _root = evidence_bundle
    handle = fixture["dataset"]
    keys = expected_c3_keys(handle)
    rows = [{"event_id": event_id, "cost_model": model, **dict.fromkeys(C3_COMPARE_FIELDS)} for event_id, model in keys]
    result = reconcile_results(
        "c3_t20",
        left_rows=rows,
        right_rows=rows,
        key_fields=("event_id", "cost_model"),
        compare_fields=C3_COMPARE_FIELDS,
        expected_keys=keys,
    )
    assert result["summary"]["accepted"] is False
    assert any(item["code"] == "invalid_business_value" for item in result["summary"]["integrity_errors"])


def test_statistics_rejects_external_c3_null_business_rows(evidence_bundle):
    fixture, original, _root = evidence_bundle
    handle = fixture["dataset"]
    report = copy.deepcopy(original)
    c3_report = copy.deepcopy(report["verification"]["c3"]["report"])
    for event in c3_report["events"]:
        for engine_name in ("python", "sql"):
            row = event[engine_name]
            for field in C3_COMPARE_FIELDS:
                if field not in ("event_id", "cost_model"):
                    row[field] = None
    report["verification"]["c3"] = _verify_case("c3", c3_report, embed_report=True)[0]
    with pytest.raises(StatisticsInputError, match="invalid"):
        run_statistical_validation(handle, report, bootstrap_n=20, permutation_n=20)


def test_statistics_loads_relative_verification_dir_from_other_cwd(evidence_bundle, tmp_path, monkeypatch):
    fixture, _original, _root = evidence_bundle
    handle = fixture["dataset"]
    monkeypatch.chdir(tmp_path)
    report = run_historical_recomputation(handle, verification_dir=Path("out/verification"))
    out = tmp_path / "out" / "result.json"
    write_recompute_result(report, out)
    data = json.loads(out.read_text(encoding="utf-8"))
    first = run_statistical_validation(handle, data, recompute_report_path=out, bootstrap_n=20, permutation_n=20)
    monkeypatch.chdir(out.parent)
    second = run_statistical_validation(handle, data, recompute_report_path=out, bootstrap_n=20, permutation_n=20)
    assert first["summary"]["phase4_full_replication_ok"] == second["summary"]["phase4_full_replication_ok"]
    assert all(Path(report["verification"][case]["path"]).is_absolute() for case in ("c3", "c13", "phase3", "phase4"))


@pytest.mark.parametrize("case", ["c3", "c13", "phase3", "phase4"])
def test_statistics_rejects_empty_event_details_under_valid_keys(evidence_bundle, case):
    fixture, original, _root = evidence_bundle
    handle = fixture["dataset"]
    report = copy.deepcopy(original)
    details = copy.deepcopy(report["verification"][case]["report"])
    for event in details["events"]:
        event["python"] = {}
        event["sql"] = {}
    report["verification"][case] = _verify_case(case, details, embed_report=True)[0]
    with pytest.raises(StatisticsInputError):
        run_statistical_validation(handle, report, bootstrap_n=20, permutation_n=20)


def test_statistics_rejects_event_key_disagreement_with_detail(evidence_bundle):
    fixture, original, _root = evidence_bundle
    handle = fixture["dataset"]
    report = copy.deepcopy(original)
    details = copy.deepcopy(report["verification"]["c3"]["report"])
    event = details["events"][0]
    assert event["key"]["cost_model"] == event["sql"]["cost_model"]
    event["sql"]["cost_model"] = "triple"
    report["verification"]["c3"] = _verify_case("c3", details, embed_report=True)[0]
    with pytest.raises(StatisticsInputError):
        run_statistical_validation(handle, report, bootstrap_n=20, permutation_n=20)


@pytest.mark.parametrize("mode", ["embedded", "file"])
def test_statistics_rejects_engine_disagreement_despite_match_label(evidence_bundle, tmp_path, mode):
    fixture, original, _root = evidence_bundle
    handle = fixture["dataset"]
    report = copy.deepcopy(original)
    details = copy.deepcopy(report["verification"]["c3"]["report"])
    event = next(row for row in details["events"] if row["python"]["status"] == "matured")
    assert event["match"] is True
    event["sql"]["net_return"] += 0.10
    output = tmp_path / "c3.json" if mode == "file" else None
    entry, payload = _verify_case("c3", details, embed_report=output is None)
    if output is not None:
        output.write_bytes(payload)
        entry["path"] = str(output)
    report["verification"]["c3"] = entry
    with pytest.raises(StatisticsInputError):
        run_statistical_validation(handle, report, bootstrap_n=20, permutation_n=20)


@pytest.mark.parametrize("case", ["phase3", "phase4"])
def test_statistics_rejects_cost_parameter_disagreement(evidence_bundle, case):
    fixture, original, _root = evidence_bundle
    handle = fixture["dataset"]
    report = copy.deepcopy(original)
    details = copy.deepcopy(report["verification"][case]["report"])
    details["parameters"]["cost_models"]["primary"]["slippage"] += 0.01
    report["verification"][case] = _verify_case(case, details, embed_report=True)[0]
    with pytest.raises(StatisticsInputError):
        run_statistical_validation(handle, report, bootstrap_n=20, permutation_n=20)


def test_statistics_accepts_legacy_relative_verification_paths_across_cwd(evidence_bundle, tmp_path, monkeypatch):
    fixture, _original, _root = evidence_bundle
    handle = fixture["dataset"]
    report = run_historical_recomputation(handle, verification_dir=tmp_path / "verification")
    for case in ("c3", "c13", "phase3", "phase4"):
        entry = report["verification"][case]
        entry["path"] = str(Path(entry["path"]).relative_to(tmp_path))
    report_path = tmp_path / "recompute.json"
    write_recompute_result(report, report_path)
    saved = json.loads(report_path.read_text(encoding="utf-8"))

    monkeypatch.chdir(tmp_path)
    first = run_statistical_validation(
        handle, saved, recompute_report_path=report_path, bootstrap_n=20, permutation_n=20
    )
    monkeypatch.chdir(tmp_path / "verification")
    second = run_statistical_validation(
        handle, saved, recompute_report_path=report_path, bootstrap_n=20, permutation_n=20
    )
    assert first["summary"]["phase4_full_replication_ok"] == second["summary"]["phase4_full_replication_ok"]


@pytest.mark.parametrize(
    "field",
    ["decision_date", "exit_date", "status", "event_key", "net_return", "excess_return", "missing", "duplicate"],
)
def test_statistics_bind_phase4_events_to_verified_rows(evidence_bundle, field):
    from qp.research.statistics import analyze_recomputation_report

    _, original, _ = evidence_bundle
    changed = copy.deepcopy(original)
    events = changed["results"]["phase4"]["events"]
    if field == "missing":
        events.pop()
    elif field == "duplicate":
        events[0] = copy.deepcopy(events[1])
    elif field == "decision_date":
        for event in events:
            if event["candidate"] == "C1":
                event[field] = "2021-01-04"
    elif field in {"net_return", "excess_return"}:
        events[0][field] += 0.01
    else:
        events[0][field] = None
    assert changed["verification"] == original["verification"]
    with pytest.raises(StatisticsInputError, match="phase4"):
        analyze_recomputation_report(changed, bootstrap_n=20, permutation_n=20)


@pytest.mark.parametrize(
    "field",
    ["nav_close", "signal_date", "execute_date", "duplicate", "missing", "fees", "yearly", "rebalances_count"],
)
def test_statistics_bind_phase5_to_verified_rebalances_and_summary(evidence_bundle, field):
    from qp.research.statistics import validate_recomputation_report

    _, original, _ = evidence_bundle
    changed = copy.deepcopy(original)
    portfolio = changed["results"]["phase5"]["portfolios"]["c13"]
    rebalances = portfolio["rebalances"]
    if field == "nav_close":
        rebalances[1][field] *= 2
    elif field == "duplicate":
        rebalances[1] = copy.deepcopy(rebalances[0])
    elif field == "missing":
        rebalances.pop()
    elif field == "fees":
        rebalances[0]["fills"][0]["fee"] = 0
    elif field == "yearly":
        # A self-consistent replacement for both published aggregates must fail.
        portfolio["yearly"]["2020"] = portfolio["metrics"]["total_return"] = 0.30
    elif field == "rebalances_count":
        portfolio[field] = True
    else:
        del rebalances[1][field]
    assert changed["verification"] == original["verification"]
    with pytest.raises(StatisticsInputError, match="phase5"):
        validate_recomputation_report(changed)


def test_saved_nav_tampering_blocks_statistics_output(file_evidence_bundle, tmp_path):
    from qp.research.statistics.cli import main

    fixture, original, _, _ = file_evidence_bundle
    changed = copy.deepcopy(original)
    changed["results"]["phase5"]["portfolios"]["ew_same_pool_20d"]["rebalances"][1]["nav_close"] *= 1.01
    path = tmp_path / "altered.json"
    write_recompute_result(changed, path)
    out = tmp_path / "stats.json"
    assert (
        main(["validate", "--dataset", str(fixture["out_dir"]), "--recompute-report", str(path), "--out", str(out)])
        == 1
    )
    assert not out.exists()


def test_statistics_rejects_mismatched_recompute_file_before_analysis(file_evidence_bundle, tmp_path, monkeypatch):
    fixture, original, _, _ = file_evidence_bundle
    path = tmp_path / "other.json"
    write_recompute_result({**original, "dataset": {}}, path)
    monkeypatch.setattr(
        "qp.research.statistics.runner.analyze_recomputation_report",
        lambda *a, **kw: pytest.fail("analysis started with different content on disk"),
    )
    with pytest.raises(StatisticsInputError, match="file differs"):
        run_statistical_validation(
            fixture["dataset"], original, recompute_report_path=path, bootstrap_n=20, permutation_n=20
        )
