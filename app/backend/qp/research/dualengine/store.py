"""Immutable observation storage (ExperimentStore snapshots + natural claims)."""

from __future__ import annotations

import datetime as dt
import os
import secrets
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from qp.research.experiments.common import (
    ensure_no_symlink_components,
    ensure_root_dir,
    write_immutable_bytes,
)
from qp.research.freeze import ExperimentStore, open_frozen_dataset

from .common import (
    CST,
    EXPECTED_CASES,
    MARKET_CLOSE,
    OBSERVATION_FORMAT,
    OBSERVATION_SCHEMA_VERSION,
    REPORT_SUMMARY_FIELDS,
    WINDOW_FINGERPRINT,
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
    window_engine,
)
from .errors import DualEngineInputError, ObservationConflictError, ObservationIntegrityError
from .evidence import verify_report_evidence
from .provenance import schedule_provenance_problems

ROOT_IDENTITY_FILE = "root_identity.json"
ROOT_IDENTITY_FORMAT = "qp-research-observation-root-identity"
ROOT_IDENTITY_SCHEMA_VERSION = "1.0"
ANCHOR_FORMAT = "qp-research-observation-root-anchor"
ANCHOR_SCHEMA_VERSION = "1.0"
ALLOWED_ROOT_ENTRIES = {"experiments", "audit.jsonl", "natural_claims", ROOT_IDENTITY_FILE}
# Pre-provenance deployment-validation day from 0.3.157. Its accepted record and
# schema-1.0 claim are preserved unchanged and reported as legacy warnings, but
# never count toward the formal strict window that starts 2026-12-18.
LEGACY_PROVENANCE_DAY = dt.date(2026, 12, 17)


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

    def __init__(self, root: Path | str, *, anchor_path: Path | str | None = None) -> None:
        self.root = Path(root)
        self.store = ExperimentStore(self.root)
        self.anchor_path = Path(anchor_path) if anchor_path is not None else Path(f"{self.root}.anchor.json")

    @property
    def claims_dir(self) -> Path:
        return self.root / "natural_claims"

    @property
    def identity_path(self) -> Path:
        return self.root / ROOT_IDENTITY_FILE

    def _parse_identity(self, raw: bytes, *, expected_format: str, field: str) -> dict[str, Any]:
        try:
            payload = strict_json_loads(raw)
        except Exception as exc:
            raise ObservationIntegrityError(f"{field} is invalid JSON: {exc}") from exc
        if (
            not isinstance(payload, Mapping)
            or payload.get("format") != expected_format
            or payload.get("schema_version") != "1.0"
            or not isinstance(payload.get("root_id"), str)
            or not payload["root_id"]
        ):
            raise ObservationIntegrityError(f"{field} has invalid metadata")
        try:
            parse_aware_timestamp(payload.get("created_at"), field=f"{field}.created_at")
        except DualEngineInputError as exc:
            raise ObservationIntegrityError(str(exc)) from exc
        return dict(payload)

    def _identity_errors(self) -> list[dict[str, str]]:
        errors: list[dict[str, str]] = []
        marker = self.identity_path
        anchor = self.anchor_path
        marker_data: dict[str, Any] | None = None
        anchor_data: dict[str, Any] | None = None
        if marker.is_symlink() or (marker.exists() and not marker.is_file()):
            errors.append(_error("observation_root_identity_invalid", "root identity marker is not a regular file"))
        elif marker.is_file():
            try:
                marker_data = self._parse_identity(
                    marker.read_bytes(),
                    expected_format=ROOT_IDENTITY_FORMAT,
                    field="root identity",
                )
            except (OSError, ObservationIntegrityError) as exc:
                errors.append(_error("observation_root_identity_invalid", str(exc)))
        if anchor.is_symlink() or (anchor.exists() and not anchor.is_file()):
            errors.append(_error("observation_anchor_invalid", "observation root anchor is not a regular file"))
        elif anchor.is_file():
            try:
                anchor_data = self._parse_identity(
                    anchor.read_bytes(),
                    expected_format=ANCHOR_FORMAT,
                    field="observation anchor",
                )
            except (OSError, ObservationIntegrityError) as exc:
                errors.append(_error("observation_anchor_invalid", str(exc)))
        if marker_data is not None and anchor_data is not None:
            if marker_data["root_id"] != anchor_data["root_id"]:
                errors.append(
                    _error(
                        "observation_root_changed",
                        "observation root identity differs from the durable anchor: root was replaced or swapped",
                    )
                )
        elif (
            marker_data is not None
            and anchor_data is None
            and not any(item["code"] in {"observation_anchor_invalid"} for item in errors)
        ):
            errors.append(
                _error(
                    "observation_anchor_missing",
                    "observation root has an identity marker but its durable anchor is missing",
                )
            )
        elif (
            marker_data is None
            and anchor_data is not None
            and not any(item["code"] in {"observation_root_identity_invalid"} for item in errors)
        ):
            errors.append(
                _error(
                    "observation_root_changed",
                    "durable anchor exists for a previous root but the current root has no matching identity",
                )
            )
        return errors

    def ensure_root_identity(self) -> dict[str, Any]:
        """Create or verify the immutable root identity + sibling durable anchor."""

        root = ensure_root_dir(self.root)
        if root.is_symlink():
            raise ObservationIntegrityError(f"observation root must not be a symlink: {root}")
        existing_errors = self._identity_errors_for_write()
        if existing_errors:
            raise ObservationIntegrityError("; ".join(existing_errors))
        marker = self.identity_path
        if marker.is_file():
            return self._parse_identity(
                marker.read_bytes(), expected_format=ROOT_IDENTITY_FORMAT, field="root identity"
            )
        root_id = secrets.token_hex(16)
        created = dt.datetime.now(CST).isoformat()
        payload = (
            strict_json_dumps(
                {
                    "format": ROOT_IDENTITY_FORMAT,
                    "schema_version": ROOT_IDENTITY_SCHEMA_VERSION,
                    "root_id": root_id,
                    "created_at": created,
                },
                indent=2,
            )
            + "\n"
        ).encode("utf-8")
        write_immutable_bytes(marker, payload, root=root)
        anchor_payload = (
            strict_json_dumps(
                {
                    "format": ANCHOR_FORMAT,
                    "schema_version": ANCHOR_SCHEMA_VERSION,
                    "root_id": root_id,
                    "root_path": str(root),
                    "created_at": created,
                },
                indent=2,
            )
            + "\n"
        ).encode("utf-8")
        anchors_parent = self.anchor_path.parent
        if anchors_parent.is_symlink():
            raise ObservationIntegrityError("observation anchor parent must not be a symlink")
        anchors_parent.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(self.anchor_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError as exc:
            raise ObservationIntegrityError(
                "observation root changed: durable anchor already exists for another root"
            ) from exc
        except OSError as exc:
            raise ObservationIntegrityError(f"cannot create observation root anchor: {exc}") from exc
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(anchor_payload)
                handle.flush()
                os.fsync(handle.fileno())
        except Exception:
            try:
                self.anchor_path.unlink()
            except OSError:
                pass
            raise
        return {"root_id": root_id, "created_at": created}

    def _identity_errors_for_write(self) -> list[str]:
        """Stricter write-time identity check: never create an anchor over a prior one."""

        errors: list[str] = []
        marker = self.identity_path
        anchor = self.anchor_path
        marker_data: dict[str, Any] | None = None
        anchor_data: dict[str, Any] | None = None
        if marker.is_symlink() or (marker.exists() and not marker.is_file()):
            errors.append("observation root identity marker is not a regular file")
        elif marker.is_file():
            try:
                marker_data = self._parse_identity(
                    marker.read_bytes(), expected_format=ROOT_IDENTITY_FORMAT, field="root identity"
                )
            except (OSError, ObservationIntegrityError) as exc:
                errors.append(str(exc))
        if anchor.is_symlink() or (anchor.exists() and not anchor.is_file()):
            errors.append("observation root anchor is not a regular file")
        elif anchor.is_file():
            try:
                anchor_data = self._parse_identity(
                    anchor.read_bytes(), expected_format=ANCHOR_FORMAT, field="observation anchor"
                )
            except (OSError, ObservationIntegrityError) as exc:
                errors.append(str(exc))
        if marker_data is not None and anchor_data is None and not errors:
            errors.append("observation anchor is missing for an identified root")
        elif marker_data is None and anchor_data is not None:
            errors.append("observation root changed: durable anchor exists but current root identity is missing")
        elif marker_data is not None and anchor_data is not None and marker_data["root_id"] != anchor_data["root_id"]:
            errors.append("observation root changed: root identity differs from durable anchor")
        return errors

    def claim_natural_day(
        self,
        day: dt.date,
        *,
        claimed_at: dt.datetime,
        schedule_provenance: Mapping[str, Any] | None = None,
    ) -> Path:
        root = ensure_root_dir(self.root)
        day = parse_date_text(day)
        if self.claims_dir.is_symlink():
            raise DualEngineInputError(f"natural claims directory must not be a symlink: {self.claims_dir}")
        if self.claims_dir.exists() and not self.claims_dir.is_dir():
            raise DualEngineInputError(f"natural claims path is not a directory: {self.claims_dir}")
        ensure_no_symlink_components(root, self.claims_dir)
        self.ensure_root_identity()
        local = claimed_at.astimezone(CST)
        claim_payload: dict[str, Any] = {
            "format": "qp-research-dual-engine-natural-claim",
            "schema_version": "1.1" if schedule_provenance is not None else "1.0",
            "observed_on": day.isoformat(),
            "claimed_at": local.isoformat(),
        }
        if schedule_provenance is not None:
            claim_payload["schedule_provenance"] = dict(schedule_provenance)
        payload = (strict_json_dumps(claim_payload, indent=2) + "\n").encode("utf-8")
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
                or payload.get("schema_version") not in {"1.0", "1.1"}
                or payload.get("observed_on") != day.isoformat()
            ):
                errors.append(_error("natural_claim_invalid", f"invalid natural claim metadata: {path.name}"))
                continue
            if payload.get("schema_version") == "1.1" and not isinstance(payload.get("schedule_provenance"), Mapping):
                errors.append(_error("natural_claim_invalid", f"natural claim lacks schedule provenance: {path.name}"))
                continue
            try:
                parse_aware_timestamp(payload.get("claimed_at"), field="claimed_at")
            except DualEngineInputError as exc:
                errors.append(_error("natural_claim_invalid", f"{path.name}: {exc}"))
                continue
            claims[day] = dict(payload)
        return claims, errors

    def verify_observation(self, record_id: str, metadata: Mapping[str, Any]) -> dict[str, Any]:
        errors: list[dict[str, str]] = []
        legacy_warnings: list[dict[str, str]] = []
        base = self.store.verify_experiment(record_id)
        for item in base.get("errors", []):
            errors.append(_error(str(item.get("code") or "snapshot_invalid"), str(item.get("message") or "")))
        params = metadata.get("parameters")
        if not isinstance(params, Mapping):
            errors.append(_error("observation_invalid", "observation parameters must be an object"))
            return {
                "ok": False,
                "errors": errors,
                "warnings": legacy_warnings,
                "legacy_unverified": False,
                "record_id": record_id,
            }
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
        if not isinstance(dataset, Mapping):
            errors.append(_error("observation_invalid", "dataset metadata must be an object"))
            dataset = {}
        for key in ("dataset_id", "content_sha256", "manifest_sha256", "path"):
            if not isinstance(dataset.get(key), str) or not dataset[key]:
                errors.append(_error("observation_invalid", f"dataset.{key} must be a non-empty string"))
        for key in ("content_sha256", "manifest_sha256"):
            if not is_digest(dataset.get(key)):
                errors.append(_error("observation_invalid", f"dataset.{key} must be a SHA-256 digest"))
        window = dataset.get("research_window")
        if not isinstance(window, Mapping):
            errors.append(_error("observation_invalid", "dataset.research_window must be an object"))
            window = {}
        window_start: dt.date | None
        window_end: dt.date | None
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
            ("path", "dataset_path"),
            ("content_sha256", "dataset_content_sha256"),
            ("manifest_sha256", "dataset_manifest_sha256"),
        ):
            if dataset.get(param_key) != metadata.get(metadata_key):
                errors.append(_error("observation_invalid", f"dataset.{param_key} does not match snapshot metadata"))

        if trigger == "natural" and executed_at is not None and observed_on is not None:
            local = executed_at.astimezone(CST)
            legacy_day = observed_on == LEGACY_PROVENANCE_DAY
            if local.date() != observed_on:
                errors.append(_error("natural_wrong_day", "natural observation must execute on observed_on"))
            if local.time() < MARKET_CLOSE:
                errors.append(_error("natural_after_close_required", "natural observation must run after 15:00 CST"))
            provenance = params.get("schedule_provenance")
            if provenance is None:
                (legacy_warnings if legacy_day else errors).append(
                    _error(
                        "natural_schedule_provenance_missing",
                        "natural observation lacks verified systemd timer schedule provenance",
                    )
                )
            elif not isinstance(provenance, Mapping):
                errors.append(_error("natural_schedule_provenance_invalid", "schedule provenance must be an object"))
            else:
                for schedule_problem in schedule_provenance_problems(
                    provenance,
                    role="dual",
                    business_day=observed_on,
                    now=executed_at,
                ):
                    errors.append(
                        _error(
                            "natural_schedule_provenance_invalid",
                            f"{schedule_problem['code']}: {schedule_problem['message']}",
                        )
                    )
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
                            or claim.get("schema_version") not in {"1.0", "1.1"}
                            or claim.get("observed_on") != observed_on.isoformat()
                        ):
                            raise ValueError("unexpected claim metadata")
                        claimed_at = parse_aware_timestamp(claim.get("claimed_at"), field="claimed_at")
                        if claimed_at.astimezone(CST) > local:
                            raise ValueError("claim timestamp is after observation execution")
                        if claim.get("schema_version") == "1.0":
                            (legacy_warnings if legacy_day else errors).append(
                                _error(
                                    "natural_claim_provenance_missing",
                                    "natural day claim lacks schedule provenance",
                                )
                            )
                        else:
                            claim_provenance = claim.get("schedule_provenance")
                            if not isinstance(claim_provenance, Mapping):
                                raise ValueError("claim schedule provenance missing")
                            if isinstance(provenance, Mapping) and canonical_json_bytes(
                                claim_provenance
                            ) != canonical_json_bytes(provenance):
                                errors.append(
                                    _error(
                                        "natural_claim_provenance_mismatch",
                                        "claim and observation schedule provenance differ",
                                    )
                                )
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
        # Verify each dated observation even when inspecting a subwindow
        # or a single archive with no earlier record to compare against.
        wrong_window_engine = (
            trigger is not None
            and observed_on is not None
            and window_engine(observed_on, trigger)
            and (not isinstance(engine, Mapping) or engine.get("fingerprint_sha256") != WINDOW_FINGERPRINT)
        )
        if wrong_window_engine:
            errors.append(_error("engine_version_changed", "natural record differs from the pinned window engine"))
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
        frozen = None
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
            # Reject a mismatched identity without replaying the wrong engine.
            if summary["accepted"] and not wrong_window_engine:
                try:
                    if frozen is None:
                        frozen = open_frozen_dataset(Path(dataset["path"]))
                    verify_report_evidence(frozen, key, report, archived_engine=engine)
                except Exception as exc:
                    errors.append(_error("report_invalid", f"{key} evidence failed verification: {exc}"))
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
        return {
            "ok": not errors,
            "errors": errors,
            "warnings": legacy_warnings,
            "legacy_unverified": bool(legacy_warnings),
            "record_id": record_id,
        }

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
            missing_errors = [_error("observation_root_missing", f"observation root does not exist: {self.root}")]
            if self.anchor_path.exists() or self.anchor_path.is_symlink():
                missing_errors.append(
                    _error(
                        "observation_root_changed",
                        "durable anchor exists for a previous root but the current root is missing",
                    )
                )
            return [], missing_errors
        if not self.root.is_dir():
            return [], [_error("observation_root_invalid", f"observation root is not a directory: {self.root}")]
        load_errors.extend(self._identity_errors())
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
                if path.name in ALLOWED_ROOT_ENTRIES:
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
        warnings: list[dict[str, Any]] = []
        legacy_records: list[dict[str, Any]] = []
        for record in records:
            params = record["parameters"]
            warning_items = record["verification"].get("warnings", [])
            report = {
                "experiment_id": record["record_id"],
                "ok": record["verification"]["ok"],
                "observed_on": params.get("observed_on"),
                "trigger": params.get("trigger"),
                "status": params.get("status"),
                "errors": record["verification"]["errors"],
                "warnings": warning_items,
                "legacy_unverified": bool(record["verification"].get("legacy_unverified")),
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
            for item in warning_items:
                warnings.append(
                    {
                        "code": item["code"],
                        "message": item["message"],
                        "experiment_id": record["record_id"],
                    }
                )
            if report["legacy_unverified"]:
                legacy_records.append(
                    {
                        "experiment_id": record["record_id"],
                        "observed_on": params.get("observed_on"),
                        "trigger": params.get("trigger"),
                        "reason": "pre_provenance_deployment_validation",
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
        strict_ok = not errors and all(item["ok"] for item in reports)
        return {
            "ok": strict_ok,
            "strict_ok": strict_ok,
            "count": len(records),
            "records": reports,
            "errors": errors,
            "warnings": warnings,
            "legacy_unverified_records": legacy_records,
        }


def verify_observations(root: Path | str, *, anchor_path: Path | str | None = None) -> dict[str, Any]:
    return ObservationStore(root, anchor_path=anchor_path).verify_all()
