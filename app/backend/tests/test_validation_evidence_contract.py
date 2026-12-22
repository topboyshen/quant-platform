"""B2 regression tests: reconciliation coverage and statistical evidence contracts."""

from __future__ import annotations

import copy
import json

import pytest
from test_historical_recompute import _build_recompute_fixture

from qp.research.recompute import run_historical_recomputation, write_recompute_result
from qp.research.statistics import StatisticsInputError, run_statistical_validation
from qp.research.validation import reconcile_results
from qp.research.validation import runner as c3_runner
from qp.research.validation import runner_c13 as c13_runner
from qp.research.validation import runner_phase3 as phase3_runner
from qp.research.validation import runner_phase4 as phase4_runner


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
        left_rows=[{"event_id": "e1", "cost_model": "primary", "status": None, "net_return": None}],
        right_rows=[{"event_id": "e1", "cost_model": "primary", "status": None, "net_return": None}],
        key_fields=key_fields,
        compare_fields=compare_fields,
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
