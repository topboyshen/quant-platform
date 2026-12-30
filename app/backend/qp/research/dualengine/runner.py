"""Run Python and DuckDB reconciliation engines and archive an immutable observation."""

from __future__ import annotations

import datetime as dt
import tempfile
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from qp.research.experiments.common import ensure_root_dir
from qp.research.freeze import FrozenDataset, open_frozen_dataset
from qp.research.freeze.errors import FreezeError

from .common import (
    CST,
    EXPECTED_CASES,
    MARKET_CLOSE,
    OBSERVATION_FORMAT,
    OBSERVATION_SCHEMA_VERSION,
    REPORT_SUMMARY_FIELDS,
    calendar_from_dataset,
    engine_fingerprint,
    now_cst,
    parse_date_text,
    report_summary_problems,
    require_aware_datetime,
    sha256_bytes,
    strict_json_dumps,
    validate_json_value,
    validate_trigger,
    validation_package,
    verify_window_imports,
    window_engine,
)
from .errors import DualEngineError, DualEngineInputError
from .evidence import verify_report_evidence
from .provenance import schedule_provenance_problems
from .store import ObservationStore


def _dataset_info(handle: FrozenDataset, start: dt.date, end: dt.date) -> dict[str, Any]:
    return {
        "dataset_id": str(handle.manifest["dataset_id"]),
        "content_sha256": str(handle.manifest["content_sha256"]),
        "manifest_sha256": handle.manifest_sha256,
        "path": str(handle.path),
        "research_window": {"start": start.isoformat(), "end": end.isoformat()},
    }


def _report_matches_dataset(report: Mapping[str, Any], dataset_info: Mapping[str, Any]) -> bool:
    report_dataset = report.get("dataset")
    if not isinstance(report_dataset, Mapping):
        return False
    return all(
        report_dataset.get(field) == dataset_info.get(field)
        for field in ("dataset_id", "content_sha256", "manifest_sha256", "path")
    ) and report_dataset.get("research_window") == dataset_info.get("research_window")


def run_observation(
    dataset: FrozenDataset | Path | str,
    *,
    root: Path | str,
    trigger: str = "manual",
    observed_on: dt.date | str | None = None,
    calendar: Any | None = None,
    now: dt.datetime | None = None,
    schedule_provenance: Mapping[str, Any] | None = None,
    anchor_path: Path | str | None = None,
) -> dict[str, Any]:
    """Run C3+C13 Python-vs-DuckDB reconciliation and record one observation.

    Natural observations require verified systemd timer provenance, an explicit
    open session, execution on that session after 15:00 Asia/Shanghai, and a
    frozen dataset whose research window ends exactly on that session. Natural
    attempts claim the day exactly once; manual records are archived but never
    count.
    """

    trigger = validate_trigger(trigger)
    try:
        handle = open_frozen_dataset(dataset.path if isinstance(dataset, FrozenDataset) else Path(dataset))
        if isinstance(dataset, FrozenDataset) and handle.manifest_sha256 != dataset.manifest_sha256:
            raise DualEngineInputError("frozen dataset manifest changed after opening")
    except (FreezeError, OSError, ValueError, TypeError) as exc:
        raise DualEngineInputError(f"invalid frozen dataset: {exc}") from exc
    manifest = handle.manifest
    manifest_parameters = manifest.get("parameters")
    if not isinstance(manifest_parameters, Mapping):
        raise DualEngineInputError("frozen dataset lacks parameters mapping")
    window = manifest_parameters.get("research_window")
    if not isinstance(window, Mapping):
        raise DualEngineInputError("frozen dataset lacks parameters.research_window")
    try:
        window_start = parse_date_text(window.get("start"), field="research_window.start")
        window_end = parse_date_text(window.get("end"), field="research_window.end")
    except DualEngineInputError:
        raise
    if window_start > window_end:
        raise DualEngineInputError("frozen dataset research_window start is after end")
    target_day = window_end if observed_on is None else parse_date_text(observed_on, field="observed_on")
    if target_day != window_end:
        raise DualEngineInputError(
            f"observed_on {target_day.isoformat()} must equal frozen research_window end {window_end.isoformat()}"
        )
    cal = calendar if calendar is not None else calendar_from_dataset(handle)
    try:
        status = cal.status(target_day)
    except Exception as exc:
        raise DualEngineInputError(f"calendar lookup failed for {target_day.isoformat()}: {exc}") from exc
    if getattr(status, "state", None) != "open":
        raise DualEngineInputError(
            f"observed_on {target_day.isoformat()} is not an explicit open session "
            f"(state={getattr(status, 'state', None)!r}, reason={getattr(status, 'reason', None)!r})"
        )
    local_now = now_cst() if now is None else require_aware_datetime(now, field="now").astimezone(CST)
    verified_provenance = None
    if trigger == "natural":
        if local_now.date() != target_day:
            raise DualEngineInputError("natural observation must execute on the observed trading day")
        if local_now.time() < MARKET_CLOSE:
            raise DualEngineInputError("natural observation must execute after 15:00 Asia/Shanghai")
        if schedule_provenance is None:
            raise DualEngineInputError("natural observation requires verified systemd timer schedule provenance")
        if not isinstance(schedule_provenance, Mapping):
            raise DualEngineInputError("schedule provenance must be an object")
        provenance_errors = schedule_provenance_problems(
            schedule_provenance,
            role="dual",
            business_day=target_day,
            now=local_now,
        )
        if provenance_errors:
            detail = "; ".join(f"{item['code']}: {item['message']}" for item in provenance_errors)
            raise DualEngineInputError(f"invalid natural schedule provenance: {detail}")
        verified_provenance = dict(schedule_provenance)

    # Check the exact source set before any root, anchor or daily claim is
    # created. A bad release must not consume the one natural attempt.
    engine = engine_fingerprint(observed_on=target_day, trigger=trigger)
    frozen = window_engine(target_day, trigger)
    package = validation_package(frozen=frozen)
    if frozen:
        verify_window_imports(package, engine)

    try:
        ensure_root_dir(Path(root))
    except Exception as exc:
        raise DualEngineInputError(f"invalid observation root: {exc}") from exc
    store = ObservationStore(root, anchor_path=anchor_path)
    store.ensure_root_identity()
    if trigger == "natural":
        store.claim_natural_day(
            target_day,
            claimed_at=local_now,
            schedule_provenance=schedule_provenance,
        )

    dataset_info = _dataset_info(handle, window_start, window_end)
    temp_dir = Path(tempfile.mkdtemp(prefix="qp-dual-reports-"))
    infos: dict[str, dict[str, Any] | None] = {"c3": None, "c13": None}
    artifacts: dict[str, Path] = {}
    errors: list[str] = []
    try:
        for key, func, expected_case in (
            ("c3", package.run_c3_reconciliation, EXPECTED_CASES["c3"]),
            ("c13", package.run_c13_reconciliation, EXPECTED_CASES["c13"]),
        ):
            try:
                report = func(handle)
                if not isinstance(report, Mapping):
                    raise ValueError("reconciliation report must be a mapping")
                validate_json_value(report)
                if report.get("case") != expected_case:
                    raise ValueError(f"unexpected report case {report.get('case')!r}")
                summary = report.get("summary")
                if not isinstance(summary, Mapping):
                    raise ValueError("reconciliation report lacks summary")
                summary_problems = report_summary_problems(summary)
                if summary_problems:
                    raise ValueError("; ".join(summary_problems))
                if not isinstance(report.get("differences"), list):
                    raise ValueError("reconciliation report differences must be a list")
                if not _report_matches_dataset(report, dataset_info):
                    raise ValueError("reconciliation report dataset does not match frozen input")
                if summary["accepted"]:
                    verify_report_evidence(handle, key, report, package=package)
                filename = f"{key}_report.json"
                report_path = temp_dir / filename
                payload = (strict_json_dumps(report, indent=2) + "\n").encode("utf-8")
                report_path.write_bytes(payload)
                info = {
                    "artifact": filename,
                    "sha256": sha256_bytes(payload),
                    "bytes": len(payload),
                    "case": report["case"],
                    "accepted": summary["accepted"],
                    "summary": {field: summary[field] for field in REPORT_SUMMARY_FIELDS},
                }
                infos[key] = info
                artifacts[filename] = report_path
                if info["accepted"] is not True:
                    errors.append(
                        f"{key}: reconciliation not accepted "
                        f"(n_unexplained={summary.get('n_unexplained')}, "
                        f"integrity_errors={summary.get('integrity_errors')})"
                    )
            except Exception as exc:
                errors.append(f"{key}: {type(exc).__name__}: {exc}")
        accepted = not errors and all(
            (report_info := infos[key]) is not None and report_info["accepted"] is True for key in EXPECTED_CASES
        )
        status_text = "accepted" if accepted else "failed"
        parameters = {
            "observation_format": OBSERVATION_FORMAT,
            "observation_schema_version": OBSERVATION_SCHEMA_VERSION,
            "observed_on": target_day.isoformat(),
            "trigger": trigger,
            "natural": trigger == "natural",
            "executed_at": local_now.isoformat(),
            "dataset": dataset_info,
            "engine": engine,
            "status": status_text,
            "errors": errors if not accepted else [],
            "reports": {"c3": infos["c3"], "c13": infos["c13"]},
            "schedule_provenance": verified_provenance,
        }
        error_text = None if accepted else "; ".join(errors) or "dual-engine reconciliation failed"
        experiment_id = f"dual-{target_day.strftime('%Y%m%d')}-{trigger}-{uuid.uuid4().hex[:8]}"
        command = [
            "python",
            "-m",
            "qp.research.dualengine",
            "reconcile",
            "--dataset",
            str(handle.path),
            "--observed-on",
            target_day.isoformat(),
            "--trigger",
            trigger,
        ]
        try:
            recorded = store.store.record(
                experiment_id=experiment_id,
                name="dual-engine-c3-c13-reconciliation",
                dataset=handle,
                status="succeeded" if accepted else "failed",
                command=command,
                parameters=parameters,
                code_version=engine,
                artifacts=artifacts,
                error=error_text,
            )
        except Exception as exc:
            raise DualEngineError(f"failed to archive observation snapshot: {exc}") from exc
        return recorded
    finally:
        import shutil

        shutil.rmtree(temp_dir, ignore_errors=True)
