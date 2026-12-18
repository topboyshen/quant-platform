"""Hypothesis properties for dual-engine natural observation window and calendar."""

from __future__ import annotations

import datetime as dt
import hashlib
import tempfile
from pathlib import Path
from zoneinfo import ZoneInfo

from _dual_engine_provenance_support import make_provenance
from hypothesis import given, settings
from hypothesis import strategies as st

from qp.research.dualengine import REQUIRED_NATURAL_DAYS, ExplicitCalendar, ObservationStore, evaluate_window
from qp.research.dualengine.common import OBSERVATION_FORMAT, OBSERVATION_SCHEMA_VERSION, engine_fingerprint
from qp.research.freeze import ExperimentStore

CST = ZoneInfo("Asia/Shanghai")
START = dt.date(2020, 3, 16)


class FakeDataset:
    def __init__(self, day: dt.date) -> None:
        payload = f"prop:{day.isoformat()}".encode()
        digest = hashlib.sha256(payload).hexdigest()
        self.manifest = {
            "dataset_id": f"prop-{day.isoformat()}-{digest[:12]}",
            "content_sha256": digest,
            "tables": {},
            "parameters": {"research_window": {"start": "2020-01-02", "end": day.isoformat()}},
        }
        self.manifest_sha256 = hashlib.sha256(b"manifest:" + payload).hexdigest()
        self.path = Path(f"/virtual/prop/{day.isoformat()}")


def _summary() -> dict:
    return {
        "n_keys": 0,
        "n_matched_keys": 0,
        "n_diff_keys": 0,
        "difference_count": 0,
        "n_explained": 0,
        "n_unexplained": 0,
        "field_diff_counts": {},
        "diff_type_counts": {},
        "integrity_errors": [],
        "accepted": True,
    }


def _record(root: Path, day: dt.date, trigger: str) -> None:
    dataset = FakeDataset(day)
    workspace = Path(tempfile.mkdtemp(prefix="qp-dual-prop-report-"))
    artifacts: dict[str, Path] = {}
    reports: dict[str, dict] = {}
    engine = engine_fingerprint()
    for key, case in (("c3", "c3_t20"), ("c13", "c13_same_pool")):
        report = {
            "case": case,
            "report_schema_version": "1.0",
            "dataset": {
                "dataset_id": dataset.manifest["dataset_id"],
                "content_sha256": dataset.manifest["content_sha256"],
                "manifest_sha256": dataset.manifest_sha256,
                "path": str(dataset.path),
                "research_window": dataset.manifest["parameters"]["research_window"],
                "tables": {},
            },
            "parameters": {},
            "engines": {},
            "events": [],
            "differences": [],
            "explained_differences": [],
            "summary": _summary(),
            "minimal_failure_sample": None,
        }
        name = f"{key}_report.json"
        path = workspace / name
        import json

        path.write_text(json.dumps(report, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        raw = path.read_bytes()
        reports[key] = {
            "artifact": name,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "bytes": len(raw),
            "case": case,
            "accepted": True,
            "summary": _summary(),
        }
        artifacts[name] = path
    executed = dt.datetime.combine(day, dt.time(18, 30, 30), tzinfo=CST)
    provenance = make_provenance(day) if trigger == "natural" else None
    if trigger == "natural":
        ObservationStore(root).claim_natural_day(
            day,
            claimed_at=executed,
            schedule_provenance=provenance,
        )
    parameters = {
        "observation_format": OBSERVATION_FORMAT,
        "observation_schema_version": OBSERVATION_SCHEMA_VERSION,
        "observed_on": day.isoformat(),
        "trigger": trigger,
        "natural": trigger == "natural",
        "executed_at": executed.isoformat(),
        "dataset": {
            "dataset_id": dataset.manifest["dataset_id"],
            "content_sha256": dataset.manifest["content_sha256"],
            "manifest_sha256": dataset.manifest_sha256,
            "path": str(dataset.path),
            "research_window": dataset.manifest["parameters"]["research_window"],
        },
        "engine": engine,
        "status": "accepted",
        "errors": [],
        "reports": reports,
        "schedule_provenance": provenance,
    }
    ExperimentStore(root).record(
        name="dual-engine-c3-c13-reconciliation",
        dataset=dataset,
        status="succeeded",
        command=["test"],
        parameters=parameters,
        code_version=engine,
        artifacts=artifacts,
    )


@settings(max_examples=6, deadline=None)
@given(
    kinds=st.lists(
        st.sampled_from(["natural", "manual", "missing"]),
        min_size=REQUIRED_NATURAL_DAYS,
        max_size=REQUIRED_NATURAL_DAYS,
    )
)
def test_window_complete_iff_all_ten_open_days_are_valid_natural(kinds):
    days = [START + dt.timedelta(days=index) for index in range(REQUIRED_NATURAL_DAYS)]
    with tempfile.TemporaryDirectory(prefix="qp-dual-prop-window-") as temp:
        root = Path(temp) / "observations"
        for day, kind in zip(days, kinds, strict=True):
            if kind != "missing":
                _record(root, day, kind)
        calendar = ExplicitCalendar({day: True for day in days}, origin="test")
        result = evaluate_window(root, calendar=calendar, start=days[0], as_of=days[-1])
        natural_count = kinds.count("natural")
        manual_count = kinds.count("manual")
        assert result["observed_days"] == natural_count
        assert result["trading_days_elapsed"] == REQUIRED_NATURAL_DAYS
        assert result["manual_records_ignored"] == manual_count
        assert result["missing_days"] == [days[i].isoformat() for i, kind in enumerate(kinds) if kind != "natural"]
        assert result["complete"] is (natural_count == REQUIRED_NATURAL_DAYS)
        assert result["status"] == ("complete" if natural_count == REQUIRED_NATURAL_DAYS else "failed")


@settings(max_examples=80, deadline=None)
@given(
    rows=st.dictionaries(
        st.dates(min_value=dt.date(2020, 1, 1), max_value=dt.date(2020, 12, 31)),
        st.booleans(),
        min_size=1,
        max_size=13,
    ),
    day=st.dates(min_value=dt.date(2019, 12, 1), max_value=dt.date(2021, 2, 1)),
)
def test_explicit_calendar_tri_state_contract(rows, day):
    calendar = ExplicitCalendar(rows, origin="prop")
    status = calendar.status(day)
    if day in rows:
        assert status.state == ("open" if rows[day] else "closed")
        assert status.source == "prop_calendar"
        return
    if day.weekday() >= 5:
        assert status.state == "closed" and status.source == "calendar_weekend"
    elif day < min(rows) or day > max(rows):
        assert status.state == "unknown" and status.reason == "calendar_not_covered"
    else:
        assert status.state == "unknown" and status.reason == "calendar_gap"
