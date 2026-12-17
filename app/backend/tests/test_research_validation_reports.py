"""Reconciliation report structure, diff classification and CLI tests."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _research_validation_support import build_validation_dataset  # noqa: E402

from qp.research.validation import (  # noqa: E402
    reconcile_results,
    run_c3_reconciliation,
    write_report,
)
from qp.research.validation.cli import main as cli_main  # noqa: E402

pytestmark = pytest.mark.assets


def _rows(**overrides):
    row = {
        "event_id": "weekly_macd:510500:2020-01-02",
        "cost_model": "primary",
        "status": "matured",
        "net_return": 0.01,
        "value_open": 1000.0,
        "target": ["510500"],
        "yearly": {"2020": 0.01},
    }
    row.update(overrides)
    return [row]


def _reconcile(left, right, *, case="c3_t20", fields=("status", "net_return")):
    return reconcile_results(
        case,
        left_rows=left,
        right_rows=right,
        key_fields=("event_id", "cost_model"),
        compare_fields=fields,
    )


def test_report_classifies_every_diff_type_and_blocks_unexplained():
    identical = _reconcile(_rows(), _rows())
    assert identical["summary"]["accepted"] is True
    assert identical["summary"]["n_keys"] == 1
    assert identical["summary"]["n_matched_keys"] == 1
    assert identical["differences"] == []
    assert identical["minimal_failure_sample"] is None

    status = _reconcile(_rows(), _rows(status="pending"))
    assert status["summary"]["accepted"] is False
    assert status["summary"]["n_unexplained"] == 1
    assert status["differences"][0]["field"] == "status"
    assert status["differences"][0]["diff_type"] == "status_mismatch"
    assert status["minimal_failure_sample"]["field"] == "status"
    assert status["minimal_failure_sample"]["python"] == "matured"
    assert status["minimal_failure_sample"]["sql"] == "pending"

    numeric = _reconcile(_rows(net_return=0.01), _rows(net_return=0.02))
    assert numeric["summary"]["accepted"] is False
    assert numeric["differences"][0]["diff_type"] == "numeric_mismatch"

    null = _reconcile(_rows(net_return=None), _rows(net_return=0.01))
    assert null["differences"][0]["diff_type"] == "null_mismatch"

    missing = _reconcile(_rows(), [])
    assert missing["differences"][0]["diff_type"] == "missing_key"
    assert missing["summary"]["accepted"] is False

    extra = _reconcile([], _rows())
    assert extra["differences"][0]["diff_type"] == "extra_key"

    boolean = _reconcile(
        [{"event_id": "e", "cost_model": "primary", "selected": True}],
        [{"event_id": "e", "cost_model": "primary", "selected": False}],
        fields=("selected",),
    )
    assert boolean["differences"][0]["diff_type"] == "boolean_mismatch"

    date = _reconcile(
        [{"event_id": "e", "cost_model": "primary", "entry_date": "2020-01-03"}],
        [{"event_id": "e", "cost_model": "primary", "entry_date": "2020-01-06"}],
        fields=("entry_date",),
    )
    assert date["differences"][0]["diff_type"] == "date_mismatch"

    structured = _reconcile(
        _rows(yearly={"2020": 0.01}),
        _rows(yearly={"2020": 0.02}),
        fields=("yearly",),
    )
    assert structured["differences"][0]["diff_type"] == "structured_value_mismatch"

    duplicate = _reconcile(_rows() + _rows(), _rows())
    assert duplicate["summary"]["accepted"] is False
    assert any(issue["code"] == "duplicate_key" for issue in duplicate["summary"]["integrity_errors"])


def test_precision_differences_are_explained_only_on_registered_c13_fields():
    left = [
        {
            "record_type": "summary",
            "portfolio": "c13",
            "execute_date": None,
            "value_open": 1000.0,
            "yearly": {"2020": 0.1},
            "entry_price": 1.0,
        }
    ]
    right = [
        {
            "record_type": "summary",
            "portfolio": "c13",
            "execute_date": None,
            "value_open": 1000.0 + 1e-12,
            "yearly": {"2020": 0.1 + 1e-13},
            "entry_price": 1.0 + 1e-12,
        }
    ]
    report = reconcile_results(
        "c13_same_pool",
        left_rows=left,
        right_rows=right,
        key_fields=("record_type", "portfolio", "execute_date"),
        compare_fields=("value_open", "yearly", "entry_price"),
    )
    assert report["summary"]["accepted"] is False  # entry_price is not in the explanation scope
    by_field = {diff["field"]: diff for diff in report["differences"]}
    assert by_field["value_open"]["diff_type"] == "numeric_precision"
    assert by_field["value_open"]["explained"] is True
    assert by_field["value_open"]["explanation_id"] == "c13_floating_accumulation"
    assert by_field["yearly"]["diff_type"] == "numeric_precision"
    assert by_field["yearly"]["explained"] is True
    assert by_field["entry_price"]["explained"] is False
    assert report["summary"]["n_unexplained"] == 1

    # A structured semantic difference is never downgraded to precision.
    semantic = reconcile_results(
        "c13_same_pool",
        left_rows=[{"record_type": "summary", "portfolio": "c13", "execute_date": None, "yearly": {"2020": 0.1}}],
        right_rows=[{"record_type": "summary", "portfolio": "c13", "execute_date": None, "yearly": {"2020": None}}],
        key_fields=("record_type", "portfolio", "execute_date"),
        compare_fields=("yearly",),
    )
    assert semantic["summary"]["accepted"] is False
    assert semantic["differences"][0]["diff_type"] == "structured_value_mismatch"


def test_c3_report_contains_reproducible_minimal_sample_on_failure(tmp_path):
    fixture = build_validation_dataset(tmp_path, subdir="report-sample")
    report = run_c3_reconciliation(fixture["dataset"])
    assert report["summary"]["accepted"] is True
    assert report["minimal_failure_sample"] is None

    # Build a synthetic failing reconciliation and verify JSON report writing is immutable.
    broken = _reconcile(_rows(net_return=0.01), _rows(net_return=0.02))
    out = tmp_path / "reports" / "diff.json"
    write_report(broken, out)
    loaded = json.loads(out.read_text(encoding="utf-8"))
    assert loaded["summary"]["accepted"] is False
    assert loaded["differences"][0]["field"] == "net_return"
    with pytest.raises(FileExistsError):
        write_report(broken, out)
    with pytest.raises(TypeError):
        write_report({"bad": object()}, tmp_path / "reports" / "bad.json")


def test_cli_reconcile_writes_machine_readable_report(tmp_path):
    fixture = build_validation_dataset(tmp_path, subdir="cli-c3")
    out = tmp_path / "cli-report.json"
    code = cli_main(
        [
            "reconcile",
            "--case",
            "c3",
            "--dataset",
            str(fixture["out_dir"]),
            "--out",
            str(out),
        ]
    )
    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["case"] == "c3_t20"
    assert payload["summary"]["accepted"] is True
    assert payload["report_schema_version"] == "1.0"
    assert payload["events"]
    # refused overwrite -> non-zero without modifying existing report
    before = out.read_text(encoding="utf-8")
    code2 = cli_main(
        [
            "reconcile",
            "--case",
            "c3",
            "--dataset",
            str(fixture["out_dir"]),
            "--out",
            str(out),
        ]
    )
    assert code2 == 1
    assert out.read_text(encoding="utf-8") == before
