"""Immutable observation storage (ExperimentStore snapshots + natural claims)."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from qp.research.experiments.common import (
    ensure_no_symlink_components,
    ensure_root_dir,
    write_immutable_bytes,
)
from qp.research.freeze import ExperimentStore

from .common import (
    CST,
    EXPECTED_CASES,
    MARKET_CLOSE,
    OBSERVATION_FORMAT,
    OBSERVATION_SCHEMA_VERSION,
    REPORT_SUMMARY_FIELDS,
    canonical_json_bytes,
    is_digest,
    parse_aware_timestamp,
    parse_date_text,
    report_summary_problems,
    sha256_bytes,
    sha256_file,
    strict_json_dumps,
    strict_json_loads,
    validate_trigger,
)
from .errors import DualEngineInputError, ObservationConflictError, ObservationIntegrityError


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _error(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def engine_problems(engine: Any) -> list[str]:
    if not isinstance(engine, Mapping):
        return ["engine must be an object"]
    problems: list[str] = []
    if not isinstance(engine.get("return_convention"), str) or not engine["return_convention"]:
        problems.append("engine.return_convention must be a non-empty string")
    for key in ("modules", "legacy_engines"):
        mapping = engine.get(key)
        if not isinstance(mapping, Mapping) or any(
            not isinstance(name, str) or not isinstance(digest, str) or not digest for name, digest in mapping.items()
        ):
            problems.append(f"engine.{key} must map names to non-empty strings")
    if not is_digest(engine.get("fingerprint_sha256")):
        problems.append("engine.fingerprint_sha256 must be a SHA-256 digest")
    if problems:
        return problems
    try:
        material = {
            "return_convention": engine["return_convention"],
            "modules": dict(engine["modules"]),
            "legacy_engines": dict(engine["legacy_engines"]),
        }
        expected = sha256_bytes(canonical_json_bytes(material))
    except Exception as exc:
        return [f"engine fingerprint material is invalid: {exc}"]
    if expected != engine["fingerprint_sha256"]:
        problems.append("engine.fingerprint_sha256 does not match engine fields")
    return problems


class ObservationStore:
    """Durable observation evidence under ``root``.

    Each observation is a write-once ``ExperimentStore`` snapshot containing the
    two reconciliation reports; natural attempts additionally claim their
    trading date atomically so a natural day cannot be silently retried later.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.store = ExperimentStore(self.root)

    @property
    def claims_dir(self) -> Path:
        return self.root / "natural_claims"

    def claim_natural_day(self, day: dt.date, *, claimed_at: dt.datetime) -> Path:
        root = ensure_root_dir(self.root)
        day = parse_date_text(day)
        if self.claims_dir.is_symlink():
            raise DualEngineInputError(f"natural claims directory must not be a symlink: {self.claims_dir}")
        if self.claims_dir.exists() and not self.claims_dir.is_dir():
            raise DualEngineInputError(f"natural claims path is not a directory: {self.claims_dir}")
        ensure_no_symlink_components(root, self.claims_dir)
        local = claimed_at.astimezone(CST)
        payload = (
            strict_json_dumps(
                {
                    "format": "qp-research-dual-engine-natural-claim",
                    "schema_version": "1.0",
                    "observed_on": day.isoformat(),
                    "claimed_at": local.isoformat(),
                },
                indent=2,
            )
            + "\n"
        ).encode("utf-8")
        path = self.claims_dir / f"{day.isoformat()}.json"
        try:
            write_immutable_bytes(path, payload, root=root)
        except Exception as exc:
            if path.exists() or path.is_symlink() or "overwrite" in str(exc).lower():
                raise ObservationConflictError(f"natural observation already attempted for {day.isoformat()}") from exc
            if isinstance(exc, (DualEngineInputError, ObservationConflictError)):
                raise
            raise DualEngineInputError(f"cannot claim natural observation day safely: {exc}") from exc
        return path

    def natural_claims(self) -> tuple[dict[dt.date, dict[str, Any]], list[dict[str, str]]]:
        errors: list[dict[str, str]] = []
        claims: dict[dt.date, dict[str, Any]] = {}
        if self.root.is_symlink():
            return {}, [_error("root_symlink", f"observation root must not be a symlink: {self.root}")]
        if self.claims_dir.is_symlink():
            return {}, [_error("natural_claim_invalid", "natural_claims directory must not be a symlink")]
        if not self.claims_dir.exists():
            return claims, errors
        if not self.claims_dir.is_dir():
            return {}, [_error("natural_claim_invalid", "natural_claims is not a directory")]
        for path in sorted(self.claims_dir.iterdir()):
            if path.name.startswith("."):
                continue
            if path.is_symlink() or not path.is_file() or path.suffix != ".json":
                errors.append(_error("natural_claim_invalid", f"unexpected natural claim entry: {path.name}"))
                continue
            try:
                day = parse_date_text(path.stem, field="claim date")
            except DualEngineInputError:
                errors.append(_error("natural_claim_invalid", f"invalid natural claim file name: {path.name}"))
                continue
            if path.name != f"{day.isoformat()}.json":
                errors.append(_error("natural_claim_invalid", f"non-canonical natural claim file name: {path.name}"))
                continue
            if day in claims:
                errors.append(_error("natural_claim_duplicate", f"duplicate natural claim for {day.isoformat()}"))
                continue
            try:
                payload = strict_json_loads(path.read_bytes())
            except Exception as exc:
                errors.append(_error("natural_claim_invalid", f"invalid natural claim JSON {path.name}: {exc}"))
                continue
            if (
                not isinstance(payload, Mapping)
                or payload.get("format") != "qp-research-dual-engine-natural-claim"
                or payload.get("schema_version") != "1.0"
                or payload.get("observed_on") != day.isoformat()
            ):
                errors.append(_error("natural_claim_invalid", f"invalid natural claim metadata: {path.name}"))
                continue
            try:
                parse_aware_timestamp(payload.get("claimed_at"), field="claimed_at")
            except DualEngineInputError as exc:
                errors.append(_error("natural_claim_invalid", f"{path.name}: {exc}"))
                continue
            claims[day] = payload
        return claims, errors

    def verify_observation(self, record_id: str, metadata: Mapping[str, Any]) -> dict[str, Any]:
        errors: list[dict[str, str]] = []
        base = self.store.verify_experiment(record_id)
        for item in base.get("errors", []):
            errors.append(_error(str(item.get("code") or "snapshot_invalid"), str(item.get("message") or "")))
        params = metadata.get("parameters")
        if not isinstance(params, Mapping):
            errors.append(_error("observation_invalid", "observation parameters must be an object"))
            return {"ok": False, "errors": errors, "record_id": record_id}
        if params.get("observation_format") != OBSERVATION_FORMAT:
            errors.append(_error("observation_invalid", "unexpected observation_format"))
        if params.get("observation_schema_version") != OBSERVATION_SCHEMA_VERSION:
            errors.append(_error("observation_invalid", "unexpected observation_schema_version"))
        try:
            observed_on = parse_date_text(params.get("observed_on"), field="observed_on")
        except DualEngineInputError as exc:
            errors.append(_error("observation_invalid", str(exc)))
            observed_on = None
        try:
            trigger = validate_trigger(params.get("trigger"))
        except DualEngineInputError as exc:
            errors.append(_error("observation_invalid", str(exc)))
            trigger = None
        if trigger is not None and params.get("natural") is not (trigger == "natural"):
            errors.append(_error("observation_invalid", "natural flag does not match trigger"))
        try:
            executed_at = parse_aware_timestamp(params.get("executed_at"), field="executed_at")
        except DualEngineInputError as exc:
            errors.append(_error("observation_invalid", str(exc)))
            executed_at = None

        dataset = params.get("dataset")
        dataset_ok = isinstance(dataset, Mapping)
        if not dataset_ok:
            errors.append(_error("observation_invalid", "dataset metadata must be an object"))
            dataset = {}
        for key in ("dataset_id", "content_sha256", "manifest_sha256", "path"):
            if not isinstance(dataset.get(key), str) or not dataset[key]:
                errors.append(_error("observation_invalid", f"dataset.{key} must be a non-empty string"))
        for key in ("content_sha256", "manifest_sha256"):
            if not is_digest(dataset.get(key)):
                errors.append(_error("observation_invalid", f"dataset.{key} must be a SHA-256 digest"))
        window = dataset.get("research_window")
        window_ok = isinstance(window, Mapping)
        if not window_ok:
            errors.append(_error("observation_invalid", "dataset.research_window must be an object"))
            window = {}
        try:
            window_start = parse_date_text(window.get("start"), field="dataset.research_window.start")
            window_end = parse_date_text(window.get("end"), field="dataset.research_window.end")
        except DualEngineInputError as exc:
            errors.append(_error("observation_invalid", str(exc)))
            window_start = window_end = None
        if window_start is not None and window_end is not None:
            if window_start > window_end:
                errors.append(_error("observation_invalid", "dataset research_window start is after end"))
            if observed_on is not None and window_end != observed_on:
                errors.append(_error("observation_invalid", "dataset research_window end must equal observed_on"))
        for param_key, metadata_key in (
            ("dataset_id", "dataset_id"),
            ("content_sha256", "dataset_content_sha256"),
            ("manifest_sha256", "dataset_manifest_sha256"),
        ):
            if dataset.get(param_key) != metadata.get(metadata_key):
                errors.append(_error("observation_invalid", f"dataset.{param_key} does not match snapshot metadata"))

        if trigger == "natural" and executed_at is not None and observed_on is not None:
            local = executed_at.astimezone(CST)
            if local.date() != observed_on:
                errors.append(_error("natural_wrong_day", "natural observation must execute on observed_on"))
            if local.time() < MARKET_CLOSE:
                errors.append(_error("natural_after_close_required", "natural observation must run after 15:00 CST"))
            if self.claims_dir.is_symlink() or not self.claims_dir.is_dir():
                errors.append(_error("natural_claim_missing", "natural observation lacks a natural day claim"))
            else:
                claim_path = self.claims_dir / f"{observed_on.isoformat()}.json"
                if claim_path.is_symlink() or not claim_path.is_file():
                    errors.append(_error("natural_claim_missing", "natural observation lacks a natural day claim"))
                else:
                    try:
                        claim = strict_json_loads(claim_path.read_bytes())
                        if (
                            not isinstance(claim, Mapping)
                            or claim.get("format") != "qp-research-dual-engine-natural-claim"
                            or claim.get("schema_version") != "1.0"
                            or claim.get("observed_on") != observed_on.isoformat()
                        ):
                            raise ValueError("unexpected claim metadata")
                        claimed_at = parse_aware_timestamp(claim.get("claimed_at"), field="claimed_at")
                        if claimed_at.astimezone(CST) > local:
                            raise ValueError("claim timestamp is after observation execution")
                    except Exception as exc:
                        errors.append(_error("natural_claim_invalid", f"natural day claim is invalid: {exc}"))

        status = params.get("status")
        if not isinstance(status, str) or status not in {"accepted", "failed"}:
            errors.append(_error("observation_invalid", "observation status must be accepted or failed"))
            status = None
        expected_store_status = "succeeded" if status == "accepted" else "failed"
        if status is not None and metadata.get("status") != expected_store_status:
            errors.append(_error("observation_invalid", "snapshot status does not match observation status"))
        if metadata.get("status") == "failed" and not metadata.get("error"):
            errors.append(_error("observation_invalid", "failed observation lacks snapshot error"))
        if metadata.get("status") == "succeeded" and metadata.get("error") is not None:
            errors.append(_error("observation_invalid", "accepted observation carries an error"))
        raw_errors = params.get("errors")
        if not isinstance(raw_errors, list) or any(not isinstance(item, str) for item in raw_errors):
            errors.append(_error("observation_invalid", "observation errors must be a list of strings"))
            raw_errors = []
        if status == "accepted" and raw_errors:
            errors.append(_error("observation_invalid", "accepted observation must not contain errors"))

        engine = params.get("engine")
        for problem in engine_problems(engine):
            errors.append(_error("engine_invalid", problem))
        if isinstance(engine, Mapping) and metadata.get("code_version") != engine:
            errors.append(_error("engine_invalid", "snapshot code_version does not match engine metadata"))

        reports = params.get("reports")
        if not isinstance(reports, Mapping):
            errors.append(_error("observation_invalid", "reports must be an object"))
            reports = {}
        if set(reports) != set(EXPECTED_CASES):
            errors.append(_error("observation_invalid", "reports must contain exactly c3 and c13"))
        artifacts = metadata.get("artifacts")
        if not isinstance(artifacts, Mapping):
            artifacts = {}
            errors.append(_error("observation_invalid", "snapshot artifacts metadata is invalid"))
        failed_reports = False
        for key, expected_case in EXPECTED_CASES.items():
            info = reports.get(key)
            if info is None:
                if status == "accepted":
                    errors.append(_error("report_missing", f"accepted observation lacks {key} report"))
                continue
            if not isinstance(info, Mapping):
                errors.append(_error("report_invalid", f"{key} report metadata must be an object"))
                continue
            artifact = info.get("artifact")
            artifact_info = artifacts.get(artifact) if isinstance(artifact, str) else None
            if not isinstance(artifact_info, Mapping):
                errors.append(_error("report_missing", f"{key} report artifact is not in snapshot"))
                continue
            if (
                info.get("sha256") != artifact_info.get("sha256")
                or info.get("bytes") != artifact_info.get("bytes")
                or not is_digest(info.get("sha256"))
                or not _is_int(info.get("bytes"))
            ):
                errors.append(_error("report_invalid", f"{key} report hash/size does not match snapshot artifact"))
            if info.get("case") != expected_case:
                errors.append(_error("report_invalid", f"{key} report case mismatch"))
            if not isinstance(info.get("accepted"), bool):
                errors.append(_error("report_invalid", f"{key} report accepted flag must be boolean"))
            summary_meta = info.get("summary")
            if not isinstance(summary_meta, Mapping):
                errors.append(_error("report_invalid", f"{key} report summary metadata missing"))
            directory = Path(str(metadata.get("path") or ""))
            report_file = directory / str(artifact_info.get("file") or "")
            try:
                if report_file.is_symlink() or not report_file.is_file():
                    raise OSError("not a regular file")
                raw = report_file.read_bytes()
                if sha256_file(report_file) != info.get("sha256"):
                    errors.append(_error("report_invalid", f"{key} report bytes do not match recorded hash"))
                report = strict_json_loads(raw)
            except Exception as exc:
                errors.append(_error("report_invalid", f"{key} report is unreadable or invalid: {exc}"))
                failed_reports = True
                continue
            if not isinstance(report, Mapping):
                errors.append(_error("report_invalid", f"{key} report must be a JSON object"))
                failed_reports = True
                continue
            if report.get("case") != expected_case:
                errors.append(_error("report_invalid", f"{key} report case mismatch in file"))
            report_dataset = report.get("dataset")
            if (
                not isinstance(report_dataset, Mapping)
                or any(
                    report_dataset.get(field) != dataset.get(field)
                    for field in ("dataset_id", "content_sha256", "manifest_sha256", "path")
                )
                or report_dataset.get("research_window") != window
            ):
                errors.append(_error("report_invalid", f"{key} report dataset does not match observation dataset"))
            summary = report.get("summary")
            if not isinstance(summary, Mapping):
                errors.append(_error("report_invalid", f"{key} report summary missing"))
                continue
            summary_problems = report_summary_problems(summary)
            for problem in summary_problems:
                errors.append(_error("report_invalid", f"{key} {problem}"))
            if summary_problems:
                continue
            if not isinstance(report.get("differences"), list):
                errors.append(_error("report_invalid", f"{key} report differences must be a list"))
            expected_summary = {field: summary[field] for field in REPORT_SUMMARY_FIELDS}
            metadata_problems = report_summary_problems(summary_meta)
            for problem in metadata_problems:
                errors.append(_error("report_invalid", f"{key} metadata {problem}"))
            try:
                same_summary = canonical_json_bytes(summary_meta) == canonical_json_bytes(expected_summary)
            except Exception:
                same_summary = False
            if not same_summary:
                errors.append(_error("report_invalid", f"{key} report summary metadata does not match report file"))
            if info.get("accepted") != summary.get("accepted"):
                errors.append(_error("report_invalid", f"{key} report accepted metadata mismatch"))
            if info.get("accepted") is not True:
                failed_reports = True
                if status == "accepted":
                    errors.append(_error("report_not_accepted", f"accepted observation has rejected {key} report"))
            elif status == "failed":
                # A failed snapshot may still contain one accepted report (engine isolation).
                pass
        if status == "accepted" and failed_reports:
            errors.append(_error("report_not_accepted", "accepted observation contains rejected report"))
        if status == "failed" and not raw_errors and not errors:
            errors.append(_error("observation_invalid", "failed observation must record an error"))
        return {"ok": not errors, "errors": errors, "record_id": record_id}

    def _load_metadata_safe(self, record_id: str) -> dict[str, Any]:
        try:
            metadata = self.store._load_metadata(record_id)
        except Exception as exc:
            raise ObservationIntegrityError(f"observation metadata is unreadable: {record_id}: {exc}") from exc
        if not isinstance(metadata, dict):
            raise ObservationIntegrityError(f"observation metadata is invalid: {record_id}")
        return metadata

    def load_records(self) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
        """Load all observation snapshots and verification results without crashing."""

        load_errors: list[dict[str, str]] = []
        records: list[dict[str, Any]] = []
        if self.root.is_symlink():
            return [], [_error("root_symlink", f"observation root must not be a symlink: {self.root}")]
        if not self.root.exists():
            return [], [_error("observation_root_missing", f"observation root does not exist: {self.root}")]
        if not self.root.is_dir():
            return [], [_error("observation_root_invalid", f"observation root is not a directory: {self.root}")]
        try:
            audit_entries = self.store._audit_entries()
        except Exception as exc:
            return [], [_error("audit_invalid", f"observation audit is unreadable: {exc}")]
        audit_ids: set[str] = set()
        for entry in audit_entries:
            record_id = entry.get("experiment_id")
            if not isinstance(record_id, str) or not record_id:
                load_errors.append(_error("audit_invalid", "audit entry lacks experiment_id"))
                continue
            if record_id in audit_ids:
                load_errors.append(_error("audit_invalid", f"duplicate audit entry for {record_id}"))
                continue
            audit_ids.add(record_id)
            try:
                metadata = self._load_metadata_safe(record_id)
            except ObservationIntegrityError as exc:
                load_errors.append(_error("observation_invalid", str(exc)))
                continue
            params = metadata.get("parameters")
            if not isinstance(params, Mapping) or params.get("observation_format") != OBSERVATION_FORMAT:
                load_errors.append(
                    _error("observation_invalid", f"snapshot in dual-engine root is not an observation: {record_id}")
                )
                continue
            verification = self.verify_observation(record_id, metadata)
            records.append(
                {
                    "record_id": record_id,
                    "metadata": metadata,
                    "parameters": params,
                    "verification": verification,
                }
            )
        if self.root.is_dir():
            for path in sorted(self.root.iterdir()):
                if path.name in {"experiments", "audit.jsonl", "natural_claims"}:
                    continue
                load_errors.append(
                    _error("observation_root_unexpected", f"unexpected entry in observation root: {path.name}")
                )
        if self.store.experiments_dir.is_symlink():
            load_errors.append(_error("observation_invalid", "experiments directory must not be a symlink"))
        elif self.store.experiments_dir.is_dir():
            for path in sorted(self.store.experiments_dir.iterdir()):
                if path.name.startswith("."):
                    load_errors.append(
                        _error("observation_orphan", f"hidden entry in experiments directory: {path.name}")
                    )
                    continue
                if path.name not in audit_ids:
                    load_errors.append(
                        _error("observation_orphan", f"observation snapshot is not in audit: {path.name}")
                    )
        return records, load_errors

    def verify_all(self) -> dict[str, Any]:
        records, errors = self.load_records()
        reports: list[dict[str, Any]] = []
        for record in records:
            params = record["parameters"]
            report = {
                "experiment_id": record["record_id"],
                "ok": record["verification"]["ok"],
                "observed_on": params.get("observed_on"),
                "trigger": params.get("trigger"),
                "status": params.get("status"),
                "errors": record["verification"]["errors"],
            }
            reports.append(report)
            for item in record["verification"]["errors"]:
                errors.append(
                    {
                        "code": item["code"],
                        "message": item["message"],
                        "experiment_id": record["record_id"],
                    }
                )
        claims, claim_errors = self.natural_claims()
        errors.extend(claim_errors)
        natural_days = {
            params.get("observed_on")
            for record in records
            for params in [record["parameters"]]
            if params.get("trigger") == "natural" and isinstance(params.get("observed_on"), str)
        }
        for day in sorted(claims):
            if day.isoformat() not in natural_days:
                errors.append(
                    _error(
                        "natural_claim_without_record",
                        f"natural claim has no recorded observation: {day.isoformat()}",
                    )
                )
        return {
            "ok": not errors and all(item["ok"] for item in reports),
            "count": len(records),
            "records": reports,
            "errors": errors,
        }


def verify_observations(root: Path | str) -> dict[str, Any]:
    return ObservationStore(root).verify_all()
