"""Synthetic archive construction for tests of the retired scheduled writer."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from copy import deepcopy
from functools import cache
from pathlib import Path

import pytest
from _dual_engine_provenance_support import make_provenance
from _research_validation_support import build_c13_dataset

from qp.research import validation
from qp.research.dualengine import ObservationStore
from qp.research.dualengine.common import (
    CST,
    OBSERVATION_FORMAT,
    OBSERVATION_SCHEMA_VERSION,
    REPORT_SUMMARY_FIELDS,
    engine_fingerprint,
)
from qp.research.freeze import ExperimentStore


def write_claim(root, day, *, claimed_at, schedule_provenance=None):
    """Reproduce the original JSON format without a production claim writer."""
    store = ObservationStore(root)
    store.ensure_root_identity()
    store.claims_dir.mkdir(exist_ok=True)
    payload = {
        "format": "qp-research-dual-engine-natural-claim",
        "schema_version": "1.0" if schedule_provenance is None else "1.1",
        "observed_on": day.isoformat(),
        "claimed_at": claimed_at.astimezone(CST).isoformat(),
    }
    if schedule_provenance is not None:
        payload["schedule_provenance"] = schedule_provenance
    path = store.claims_dir / f"{day.isoformat()}.json"
    with path.open("x", encoding="utf-8") as handle:
        json.dump(payload, handle, sort_keys=True)
    return path


@pytest.fixture(scope="session", name="write_observation")
def observation_writer(tmp_path_factory):
    inputs = tmp_path_factory.mktemp("dual-engine-evidence")

    @cache
    def real_reports(start, day, supplied):
        dataset = supplied or build_c13_dataset(inputs, start=start, end=day, subdir=f"{start}-{day}")["dataset"]
        reports = {"c3": validation.run_c3_reconciliation(dataset), "c13": validation.run_c13_reconciliation(dataset)}
        assert all(report["summary"]["accepted"] for report in reports.values())
        return dataset, reports

    def write(
        root: Path,
        day: dt.date,
        *,
        trigger: str = "natural",
        record_status: str = "accepted",
        executed_at: dt.datetime | None = None,
        engine: dict | None = None,
        dataset_start: dt.date = dt.date(2020, 1, 2),
        experiment_id: str | None = None,
        mutate=None,
        frozen=None,
    ) -> dict:
        engine = engine or engine_fingerprint()
        dataset, originals = real_reports(dataset_start, day, frozen)
        executed = executed_at or dt.datetime.combine(day, dt.time(18, 30, 30), tzinfo=CST)
        provenance = make_provenance(day) if trigger == "natural" else None
        if trigger == "natural":
            try:
                write_claim(root, day, claimed_at=executed, schedule_provenance=provenance)
            except FileExistsError:
                if not experiment_id:
                    raise
        artifacts = {}
        reports = {}
        tmp = tmp_path_factory.mktemp("dual-engine-reports")
        accepted = record_status == "accepted"
        for key, original in originals.items():
            report = deepcopy(original)
            if not accepted:
                report["summary"].update(accepted=False, n_unexplained=1)
            if mutate is not None:
                mutate(key, report)
            name = f"{key}_report.json"
            path = tmp / name
            raw = (json.dumps(report, ensure_ascii=False, sort_keys=True) + "\n").encode()
            path.write_bytes(raw)
            reports[key] = {
                "artifact": name,
                "sha256": hashlib.sha256(raw).hexdigest(),
                "bytes": len(raw),
                "case": report["case"],
                "accepted": report["summary"]["accepted"],
                "summary": {field: report["summary"][field] for field in REPORT_SUMMARY_FIELDS},
            }
            artifacts[name] = path
        return ExperimentStore(root).record(
            experiment_id=experiment_id,
            name="dual-engine-c3-c13-reconciliation",
            dataset=dataset,
            status="succeeded" if accepted else "failed",
            command=["test"],
            parameters={
                "observation_format": OBSERVATION_FORMAT,
                "observation_schema_version": OBSERVATION_SCHEMA_VERSION,
                "observed_on": day.isoformat(),
                "trigger": trigger,
                "natural": trigger == "natural",
                "executed_at": executed.isoformat(),
                "dataset": {k: v for k, v in originals["c3"]["dataset"].items() if k != "tables"},
                "engine": engine,
                "status": record_status,
                "errors": [] if accepted else ["synthetic unexplained mismatch"],
                "reports": reports,
                "schedule_provenance": provenance,
            },
            code_version=engine,
            artifacts=artifacts,
            error=None if accepted else "reconciliation failed: synthetic",
        )

    return write
