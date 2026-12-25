"""Accepted archives must be verifiable independently of their supplied hashes."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest
from _dual_engine_archive_support import observation_writer  # noqa: F401

from qp.research.dualengine import ExplicitCalendar, evaluate_window, run_observation, verify_observations
from qp.research.dualengine import runner as observation_runner


def _damage(report, issue):
    events, summary = report["events"], report["summary"]
    if issue == "empty":
        events.clear()
        summary.update(n_keys=0, n_matched_keys=0, n_expected_keys=0)
    elif issue == "claimed-two":
        events.clear()
        summary.update(n_keys=2, n_matched_keys=2)
    elif issue == "missing":
        events.pop()
    elif issue == "duplicate":
        events[1] = events[0]
    elif issue == "wrong-key":
        field = next(iter(events[0]["key"]))
        for part in ("key", "python", "sql"):
            events[0][part][field] = "unexpected"
    elif issue == "sql-edited":
        events[0]["sql"]["status" if report["case"] == "c3_t20" else "cash_after"] = -999
    elif issue == "both-edited":
        # The raw rows still agree and the original summary remains self-consistent.
        for part in ("python", "sql"):
            if report["case"] == "c3_t20":
                events[0][part]["code"] = "edited"
            else:
                events[0][part]["cash_after"] = -999
    elif issue == "diffs":
        report["differences"].append({"explained": True})
    elif issue == "summary":
        summary["n_matched_keys"] += 1
    elif issue == "match":
        events[0]["match"] = not events[0]["match"]
    elif issue == "engine-clone":
        report["engines"]["sql"] = report["engines"]["python"].copy()
    elif issue == "sql-counts":
        report["engines"]["sql"]["counts"] = {}
    elif issue == "python-counts":
        report["engines"]["python"]["counts"] = {}
    elif issue == "sql-hash":
        queries = report["engines"]["sql"]["version"]["query_sha256"]
        queries[next(iter(queries))] = "0" * 64
    elif issue == "sql-version":
        report["engines"]["sql"]["version"]["duckdb"] = "fake"
    elif issue == "sql-type":
        # Python considers True == 1, including nested lists and dictionaries.
        if report["case"] == "c3_t20":
            events[0]["sql"]["selected"] = int(events[0]["sql"]["selected"])
        else:
            benchmark = next(e["sql"] for e in events if e["sql"]["n_target"] == 1)
            benchmark["n_target"] = True
    elif issue == "extra-column":
        events[0]["sql"]["extra"] = None
    elif issue == "nested-type":
        if report["case"] == "c3_t20":
            report["engines"]["python"]["counts"]["events"] = True
        else:
            rolling = next(e["sql"]["rolling_3y"] for e in events if e["sql"]["rolling_3y"])
            assert rolling["n"] == 0
            rolling["n"] = False
    else:
        raise AssertionError(issue)


@pytest.mark.parametrize("case", ["c3", "c13"])
@pytest.mark.parametrize(
    "issue",
    [
        "claimed-two",
        "missing",
        "duplicate",
        "wrong-key",
        "sql-edited",
        "both-edited",
        "diffs",
        "summary",
        "match",
        "engine-clone",
        "sql-counts",
        "python-counts",
        "sql-hash",
        "sql-version",
        "sql-type",
        "extra-column",
        "nested-type",
    ],
)
def test_semantic_defects_fail_before_archive_and_after_rehash(case, issue, write_observation, tmp_path, monkeypatch):
    day = dt.date(2020, 3, 16)
    root = tmp_path / "archive"

    def mutate(key, report):
        if key == case:
            _damage(report, issue)

    # Construct a complete, consistently hashed archive via the lower-level store.
    recorded = write_observation(root, day, mutate=mutate)
    window = evaluate_window(root, calendar=ExplicitCalendar({day: True}), start=day, as_of=day)
    assert window["status"] == "failed"
    assert window["observed_days"] == 0
    assert window["failed_days"][0]["errors"] == ["invalid_observation"]

    # Feed the same bytes back at the producer boundary.
    for key in ("c3", "c13"):
        report = json.loads((Path(recorded["path"]) / "artifacts" / f"{key}_report.json").read_bytes())
        monkeypatch.setattr(observation_runner, f"run_{key}_reconciliation", lambda _, data=report: data)
    result = run_observation(recorded["dataset_path"], root=tmp_path / "new")
    assert result["status"] == "failed"
    if issue == "both-edited":
        assert "differs from frozen replay" in result["error"]
    assert result["parameters"]["reports"][case] is None
    assert result["parameters"]["reports"]["c13" if case == "c3" else "c3"]["accepted"] is True
    assert any(error.startswith(f"{case}:") for error in result["parameters"]["errors"])


def test_ten_empty_archives_count_as_zero_even_with_matching_hashes(tmp_path, write_observation):
    days = [dt.date(2020, 3, 16) + dt.timedelta(days=i) for i in range(10)]
    root = tmp_path / "empty"
    for day in days:
        write_observation(root, day, mutate=lambda _, report: _damage(report, "empty"))
    verified = verify_observations(root)
    assert not verified["ok"]
    assert all(any("reconciliation events" in err["message"] for err in row["errors"]) for row in verified["records"])
    window = evaluate_window(root, calendar=ExplicitCalendar({d: True for d in days}), start=days[0], as_of=days[-1])
    assert window["status"] == "failed" and not window["complete"]
    assert window["observed_days"] == 0 and len(window["failed_days"]) == 10
