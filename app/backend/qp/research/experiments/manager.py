"""Managed experiment registration, immutable snapshots, failure archive and reproduction."""

from __future__ import annotations

import datetime as dt
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..freeze import open_frozen_dataset
from ..freeze.errors import FreezeError
from ..freeze.experiments import EXPERIMENT_FORMAT, ExperimentStore
from ..freeze.manifest import sha256_bytes
from ..freeze.reader import FrozenDataset
from ..freeze.source import sha256_file
from .common import (
    PLAN_FORMAT,
    PLAN_SCHEMA_VERSION,
    REGISTRY_FORMAT,
    REGISTRY_SCHEMA_VERSION,
    REPRODUCTION_FORMAT,
    REPRODUCTION_SCHEMA_VERSION,
    append_registry_event,
    capture_code_version,
    check_registry_target,
    ensure_no_symlink_components,
    ensure_root_dir,
    read_json_file,
    read_registry,
    resolve_command,
    strict_json_dumps,
    strict_json_loads,
    validate_code_version,
    validate_command_template,
    validate_identifier,
    validate_json_value,
    validate_outputs,
    validate_timeout_seconds,
    validate_working_dir,
    write_immutable_bytes,
)
from .errors import (
    ExperimentError,
    ExperimentImmutableError,
    ExperimentInputError,
    ExperimentPlanError,
    ExperimentReproductionError,
)


def _error(code: str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"code": code, "message": message, "details": details or {}}


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _utc_now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="microseconds")


def _to_bytes(value: Any) -> bytes:
    if value is None:
        return b""
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    if isinstance(value, str):
        return value.encode("utf-8")
    return bytes(value)


def _is_digest(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(char in "0123456789abcdef" for char in value)


def _is_iso_timestamp(value: Any) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None


def _safe_identifier(value: Any, kind: str) -> bool:
    try:
        validate_identifier(value, kind=kind)
    except ExperimentError:
        return False
    return True


def _validate_registry_event(entry: Mapping[str, Any], expected_event: str) -> list[str]:
    problems: list[str] = []
    if entry.get("format") != REGISTRY_FORMAT:
        problems.append("unexpected registry format")
    if entry.get("schema_version") != REGISTRY_SCHEMA_VERSION:
        problems.append("unexpected registry schema_version")
    if entry.get("event") != expected_event:
        problems.append(f"expected event {expected_event!r}")
    if not _is_iso_timestamp(entry.get("created_at")):
        problems.append("created_at must be an ISO-8601 timestamp with timezone")
    if not isinstance(entry.get("dataset_id"), str) or not entry["dataset_id"]:
        problems.append("dataset_id must be a non-empty string")
    if not _is_digest(entry.get("dataset_manifest_sha256")):
        problems.append("dataset_manifest_sha256 must be a SHA-256 digest")
    if expected_event == "plan_registered":
        if not _safe_identifier(entry.get("plan_id"), "plan"):
            problems.append("plan_id is invalid")
        if not _is_digest(entry.get("plan_sha256")):
            problems.append("plan_sha256 must be a SHA-256 digest")
        if not isinstance(entry.get("name"), str) or not entry["name"]:
            problems.append("name must be a non-empty string")
        for key in ("hypothesis", "protocol"):
            if not isinstance(entry.get(key), str):
                problems.append(f"{key} must be a string")
        tags = entry.get("tags")
        if not isinstance(tags, list) or any(not isinstance(tag, str) or not tag for tag in tags):
            problems.append("tags must be a list of non-empty strings")
        return problems
    if not _safe_identifier(entry.get("experiment_id"), "experiment"):
        problems.append("experiment_id is invalid")
    if not _safe_identifier(entry.get("plan_id"), "plan"):
        problems.append("plan_id is invalid")
    if not _is_digest(entry.get("plan_sha256")):
        problems.append("plan_sha256 must be a SHA-256 digest")
    kind = entry.get("kind")
    if not isinstance(kind, str) or kind not in {"experiment", "reproduction"}:
        problems.append("kind must be experiment or reproduction")
    status = entry.get("status")
    if not isinstance(status, str) or status not in {"succeeded", "failed"}:
        problems.append("status is invalid")
    if not _is_digest(entry.get("record_sha256")):
        problems.append("record_sha256 must be a SHA-256 digest")
    error = entry.get("error")
    if error is not None and not isinstance(error, str):
        problems.append("error must be null or string")
    if kind == "reproduction":
        if not isinstance(entry.get("matched"), bool):
            problems.append("matched must be boolean for reproduction")
        if not _safe_identifier(entry.get("source_experiment_id"), "experiment"):
            problems.append("source_experiment_id is invalid for reproduction")
    else:
        if entry.get("matched") is not None:
            problems.append("matched must be null for non-reproduction experiment")
        if entry.get("source_experiment_id") is not None:
            problems.append("source_experiment_id must be null for non-reproduction experiment")
    return problems


class ExperimentManager:
    """Plan registry with reproducible execution and failure archive snapshots.

    Plans and snapshots are immutable under ``root``.  ``registry.jsonl`` is an
    append-only ledger linking plans, snapshots, and reproduction receipts.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.store = ExperimentStore(self.root)

    @property
    def plans_dir(self) -> Path:
        return self.root / "plans"

    @property
    def registry_path(self) -> Path:
        return self.root / "registry.jsonl"

    # ------------------------------------------------------------------ plans
    def _validate_plan_dict(self, plan: Any, *, expected_plan_id: str | None = None) -> dict[str, Any]:
        if not isinstance(plan, Mapping):
            raise ExperimentPlanError("plan must be a JSON object")
        if plan.get("format") != PLAN_FORMAT:
            raise ExperimentPlanError(f"unexpected plan format: {plan.get('format')!r}")
        if plan.get("schema_version") != PLAN_SCHEMA_VERSION:
            raise ExperimentPlanError(f"unexpected plan schema_version: {plan.get('schema_version')!r}")
        plan_id = validate_identifier(plan.get("plan_id"), kind="plan")
        if expected_plan_id is not None and plan_id != expected_plan_id:
            raise ExperimentPlanError(f"plan_id mismatch: expected {expected_plan_id!r}, found {plan_id!r}")
        name = plan.get("name")
        if not isinstance(name, str) or not name.strip() or any(ord(char) < 32 or ord(char) == 127 for char in name):
            raise ExperimentPlanError("plan name must be a non-empty string without control characters")
        for key in ("hypothesis", "protocol"):
            value = plan.get(key)
            if not isinstance(value, str) or any(
                (ord(char) < 32 and char not in "\n\t") or ord(char) == 127 for char in value
            ):
                raise ExperimentPlanError(f"plan {key} must be a string")
        tags = plan.get("tags")
        if not isinstance(tags, list) or any(
            not isinstance(tag, str) or not tag or any(ord(char) < 32 or ord(char) == 127 for char in tag)
            for tag in tags
        ):
            raise ExperimentPlanError("plan tags must be a list of non-empty strings without control characters")
        if len(tags) != len(set(tags)):
            raise ExperimentPlanError("plan tags must be unique")
        dataset = plan.get("dataset")
        if not isinstance(dataset, Mapping):
            raise ExperimentPlanError("plan dataset metadata must be an object")
        for key in ("dataset_id", "content_sha256", "manifest_sha256", "path"):
            if not isinstance(dataset.get(key), str) or not dataset[key]:
                raise ExperimentPlanError(f"plan dataset.{key} must be a non-empty string")
        for key in ("content_sha256", "manifest_sha256"):
            digest = dataset.get(key)
            if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise ExperimentPlanError(f"plan dataset.{key} must be a SHA-256 hex digest")
        try:
            command = validate_command_template(plan.get("command"))
            outputs = validate_outputs(plan.get("outputs"))
            validate_json_value(plan.get("parameters"), path="$.parameters")
            code_version = validate_code_version(plan.get("code_version"))
        except ExperimentInputError as exc:
            raise ExperimentPlanError(str(exc)) from exc
        if not isinstance(plan.get("parameters"), Mapping):
            raise ExperimentPlanError("plan parameters must be an object")
        timeout = plan.get("timeout_seconds")
        try:
            validate_timeout_seconds(timeout)
        except ExperimentInputError as exc:
            raise ExperimentPlanError(str(exc)) from exc
        working_dir = plan.get("working_dir")
        if not isinstance(working_dir, str) or not working_dir or not Path(working_dir).is_absolute():
            raise ExperimentPlanError("plan working_dir must be an absolute path string")
        registered_at = plan.get("registered_at")
        if not _is_iso_timestamp(registered_at):
            raise ExperimentPlanError("plan registered_at must be an ISO-8601 timestamp with timezone")
        return {
            "format": PLAN_FORMAT,
            "schema_version": PLAN_SCHEMA_VERSION,
            "plan_id": plan_id,
            "name": name,
            "hypothesis": plan["hypothesis"],
            "protocol": plan["protocol"],
            "tags": sorted(tags),
            "dataset": {
                "dataset_id": dataset["dataset_id"],
                "content_sha256": dataset["content_sha256"],
                "manifest_sha256": dataset["manifest_sha256"],
                "path": dataset["path"],
            },
            "command": command,
            "outputs": outputs,
            "parameters": validate_json_value(dict(plan["parameters"]), path="$.parameters"),
            "timeout_seconds": timeout,
            "working_dir": working_dir,
            "code_version": code_version,
            "registered_at": registered_at,
        }

    def _open_dataset(self, value: FrozenDataset | Path | str) -> FrozenDataset:
        if isinstance(value, FrozenDataset):
            path = value.path
        elif isinstance(value, (str, os.PathLike)):
            path = Path(value)
        else:
            raise ExperimentInputError("dataset must be a frozen dataset path or FrozenDataset")
        try:
            return open_frozen_dataset(Path(path), verify=True)
        except (FreezeError, OSError, ValueError) as exc:
            raise ExperimentInputError(f"invalid frozen dataset: {exc}") from exc

    @staticmethod
    def _dataset_info(handle: FrozenDataset) -> dict[str, str]:
        manifest = handle.manifest
        return {
            "dataset_id": str(manifest["dataset_id"]),
            "content_sha256": str(manifest["content_sha256"]),
            "manifest_sha256": handle.manifest_sha256,
            "path": str(handle.path.resolve()),
        }

    def _check_dataset_matches(self, expected: Mapping[str, Any], handle: FrozenDataset) -> None:
        actual = self._dataset_info(handle)
        for field in ("dataset_id", "content_sha256", "manifest_sha256"):
            if expected.get(field) != actual[field]:
                raise ExperimentInputError(
                    f"dataset {field} mismatch: expected {expected.get(field)!r}, got {actual[field]!r}"
                )

    def register_plan(
        self,
        *,
        plan_id: str,
        name: str,
        dataset: FrozenDataset | Path | str,
        command: Sequence[str],
        outputs: Mapping[str, str],
        parameters: Mapping[str, Any] | None = None,
        hypothesis: str = "",
        protocol: str = "",
        tags: Sequence[str] = (),
        code_version: Mapping[str, Any] | None = None,
        timeout_seconds: float | int = 600,
        working_dir: Path | str | None = None,
    ) -> dict[str, Any]:
        plan_id = validate_identifier(plan_id, kind="plan")
        root = ensure_root_dir(self.root)
        if self.plans_dir.is_symlink():
            raise ExperimentInputError(f"plans directory must not be a symlink: {self.plans_dir}")
        if self.plans_dir.exists() and not self.plans_dir.is_dir():
            raise ExperimentInputError(f"plans path is not a directory: {self.plans_dir}")
        ensure_no_symlink_components(root, self.plans_dir)
        plan_path = self.plans_dir / f"{plan_id}.json"
        ensure_no_symlink_components(root, plan_path)
        if plan_path.exists() or plan_path.is_symlink():
            raise ExperimentImmutableError(f"refusing to overwrite immutable plan: {plan_id}")
        try:
            existing_events = read_registry(self.root)
        except ExperimentError as exc:
            raise ExperimentPlanError(f"registry is unreadable: {exc}") from exc
        if any(
            entry.get("event") == "plan_registered" and entry.get("plan_id") == plan_id for entry in existing_events
        ):
            raise ExperimentImmutableError(f"refusing to register plan_id more than once: {plan_id}")
        if not isinstance(name, str) or not name.strip() or any(ord(char) < 32 for char in name):
            raise ExperimentInputError("plan name must be a non-empty string without control characters")
        if not isinstance(hypothesis, str) or not isinstance(protocol, str):
            raise ExperimentInputError("hypothesis and protocol must be strings")
        for value, label in ((hypothesis, "hypothesis"), (protocol, "protocol")):
            if any(ord(char) < 32 and char not in "\t\n" for char in value):
                raise ExperimentInputError(f"plan {label} contains a control character")
        if isinstance(tags, str) or isinstance(tags, bytes) or not isinstance(tags, Sequence):
            raise ExperimentInputError("tags must be a sequence of strings")
        raw_tags: list[str] = []
        for tag in tags:
            if not isinstance(tag, str) or not tag or any(ord(char) < 32 for char in tag):
                raise ExperimentInputError("tags must be non-empty strings without control characters")
            raw_tags.append(tag)
        if len(raw_tags) != len(set(raw_tags)):
            raise ExperimentInputError("tags must be unique")
        tag_list = sorted(raw_tags)
        validated_command = validate_command_template(command)
        validated_outputs = validate_outputs(outputs)
        validated_parameters = validate_json_value(
            dict(parameters) if isinstance(parameters, Mapping) else parameters,
            path="$.parameters",
        )
        if not isinstance(validated_parameters, Mapping):
            raise ExperimentInputError("parameters must be a mapping")
        if not _is_number(timeout_seconds):
            raise ExperimentInputError("timeout_seconds must be a positive finite number")
        timeout_seconds = validate_timeout_seconds(timeout_seconds)
        resolved_working_dir = validate_working_dir(working_dir if working_dir is not None else Path.cwd())
        if code_version is None:
            validated_code_version = capture_code_version(resolved_working_dir)
        else:
            validated_code_version = validate_code_version(code_version)
        try:
            dataset_handle = self._open_dataset(dataset)
        except ExperimentInputError:
            raise
        dataset_info = self._dataset_info(dataset_handle)
        raw_plan = {
            "format": PLAN_FORMAT,
            "schema_version": PLAN_SCHEMA_VERSION,
            "plan_id": plan_id,
            "name": name,
            "hypothesis": hypothesis,
            "protocol": protocol,
            "tags": tag_list,
            "dataset": dataset_info,
            "command": validated_command,
            "outputs": validated_outputs,
            "parameters": validated_parameters,
            "timeout_seconds": timeout_seconds,
            "working_dir": resolved_working_dir,
            "code_version": validated_code_version,
            "registered_at": _utc_now(),
        }
        plan = self._validate_plan_dict(raw_plan, expected_plan_id=plan_id)
        payload = (strict_json_dumps(plan, indent=2) + "\n").encode("utf-8")
        plan_file = self.plans_dir / f"{plan_id}.json"
        write_immutable_bytes(plan_file, payload, root=self.root)
        plan_sha = sha256_bytes(payload)
        try:
            append_registry_event(
                self.root,
                {
                    "format": REGISTRY_FORMAT,
                    "schema_version": REGISTRY_SCHEMA_VERSION,
                    "event": "plan_registered",
                    "plan_id": plan_id,
                    "plan_sha256": plan_sha,
                    "name": plan["name"],
                    "dataset_id": plan["dataset"]["dataset_id"],
                    "dataset_manifest_sha256": plan["dataset"]["manifest_sha256"],
                    "tags": plan["tags"],
                    "hypothesis": plan["hypothesis"],
                    "protocol": plan["protocol"],
                    "created_at": plan["registered_at"],
                },
            )
        except Exception:
            try:
                os.chmod(plan_file, 0o644)
                plan_file.unlink()
            except OSError:
                pass
            raise
        return {**plan, "path": str(plan_file), "plan_sha256": plan_sha}

    def _read_registry_for_plan(self, plan_id: str) -> list[dict[str, Any]]:
        events = read_registry(self.root)
        matches = [
            entry for entry in events if entry.get("event") == "plan_registered" and entry.get("plan_id") == plan_id
        ]
        return matches

    def load_plan(self, plan_id: str, *, verify: bool = True) -> tuple[dict[str, Any], str]:
        plan_id = validate_identifier(plan_id, kind="plan")
        if self.root.is_symlink() or self.plans_dir.is_symlink():
            raise ExperimentPlanError("experiment root/plans directory must not be a symlink")
        plan_path = self.plans_dir / f"{plan_id}.json"
        if not plan_path.exists():
            raise ExperimentPlanError(f"plan not found: {plan_id}")
        if plan_path.is_symlink() or not plan_path.is_file():
            raise ExperimentPlanError(f"plan path is not a regular file: {plan_path}")
        try:
            raw = plan_path.read_bytes()
            parsed = strict_json_loads(raw)
        except Exception as exc:
            raise ExperimentPlanError(f"plan is not valid JSON: {exc}") from exc
        plan = self._validate_plan_dict(parsed, expected_plan_id=plan_id)
        plan_sha = sha256_bytes(raw)
        if verify:
            try:
                events = self._read_registry_for_plan(plan_id)
            except ExperimentError as exc:
                raise ExperimentPlanError(f"registry is unreadable: {exc}") from exc
            if not events:
                raise ExperimentPlanError(f"plan is not registered: {plan_id}")
            if len(events) > 1:
                raise ExperimentPlanError(f"plan has duplicate registration events: {plan_id}")
            if events[0].get("plan_sha256") != plan_sha:
                raise ExperimentPlanError(f"plan hash does not match registration: {plan_id}")
            event = events[0]
            problems = _validate_registry_event(event, "plan_registered")
            if event.get("plan_id") != plan_id:
                problems.append("plan_id mismatch")
            expected_metadata = {
                "name": plan["name"],
                "hypothesis": plan["hypothesis"],
                "protocol": plan["protocol"],
                "tags": plan["tags"],
                "dataset_id": plan["dataset"]["dataset_id"],
                "dataset_manifest_sha256": plan["dataset"]["manifest_sha256"],
                "created_at": plan["registered_at"],
            }
            for field, expected_value in expected_metadata.items():
                if event.get(field) != expected_value:
                    problems.append(f"metadata mismatch for {field}")
            if problems:
                raise ExperimentPlanError(f"plan registration event is invalid: {'; '.join(dict.fromkeys(problems))}")
        return plan, plan_sha

    def list_plans(self) -> list[dict[str, Any]]:
        if self.root.is_symlink() or self.plans_dir.is_symlink():
            raise ExperimentPlanError("experiment root/plans directory must not be a symlink")
        if not self.plans_dir.is_dir():
            return []
        summaries: list[dict[str, Any]] = []
        for path in sorted(self.plans_dir.iterdir()):
            if path.name.startswith(".") or path.suffix != ".json" or not path.is_file():
                continue
            plan_id = path.stem
            plan, plan_sha = self.load_plan(plan_id)
            summaries.append(
                {
                    "plan_id": plan["plan_id"],
                    "name": plan["name"],
                    "plan_sha256": plan_sha,
                    "path": str(path),
                    "dataset_id": plan["dataset"]["dataset_id"],
                    "tags": plan["tags"],
                    "hypothesis": plan["hypothesis"],
                    "protocol": plan["protocol"],
                    "registered_at": plan["registered_at"],
                }
            )
        summaries.sort(key=lambda item: (item["registered_at"], item["plan_id"]))
        return summaries

    def get_plan(self, plan_id: str) -> dict[str, Any]:
        plan, plan_sha = self.load_plan(plan_id)
        return {**plan, "path": str(self.plans_dir / f"{plan_id}.json"), "plan_sha256": plan_sha}

    # -------------------------------------------------------------- execution
    @staticmethod
    def _new_experiment_id(prefix: str = "exp") -> str:
        stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%S")
        return f"{prefix}-{stamp}-{uuid.uuid4().hex[:8]}"

    def _ensure_new_experiment_id(self, experiment_id: str | None, *, prefix: str = "exp") -> str:
        if experiment_id is None:
            experiment_id = self._new_experiment_id(prefix)
        experiment_id = validate_identifier(experiment_id, kind="experiment")
        experiment_dir = self.store.experiments_dir / experiment_id
        if experiment_dir.exists() or experiment_dir.is_symlink():
            raise ExperimentImmutableError(f"refusing to overwrite existing experiment snapshot: {experiment_id}")
        return experiment_id

    def _execute_plan(
        self,
        plan: Mapping[str, Any],
        *,
        plan_id: str,
        experiment_id: str,
        dataset_handle: FrozenDataset,
    ) -> tuple[list[str], dict[str, Any]]:
        root = ensure_root_dir(self.root).resolve()
        work_parent = Path(tempfile.mkdtemp(prefix=".exp-work-", dir=str(root))).resolve()
        try:
            output_dir = work_parent / "output"
            output_dir.mkdir()
            values = {
                "dataset": str(dataset_handle.path),
                "output_dir": str(output_dir),
                "plan_id": plan_id,
                "experiment_id": experiment_id,
            }
            resolved_command = resolve_command(plan["command"], values)
            working_dir = Path(plan["working_dir"])
            environment = os.environ.copy()
            environment.update(
                {
                    "QP_EXPERIMENT_ID": experiment_id,
                    "QP_PLAN_ID": plan_id,
                    "QP_DATASET_PATH": str(dataset_handle.path),
                    "QP_OUTPUT_DIR": str(output_dir),
                }
            )
            started = time.monotonic()
            stdout_bytes = b""
            stderr_bytes = b""
            exit_code: int | None = None
            timed_out = False
            failure_stage: str | None = None
            failure_error: str | None = None
            if not working_dir.is_dir():
                failure_stage = "working_dir_missing"
                failure_error = f"working_dir does not exist: {working_dir}"
            else:
                try:
                    completed = subprocess.run(
                        resolved_command,
                        cwd=str(working_dir),
                        env=environment,
                        capture_output=True,
                        timeout=float(plan["timeout_seconds"]),
                        check=False,
                    )
                except subprocess.TimeoutExpired as exc:
                    timed_out = True
                    failure_stage = "timeout"
                    failure_error = f"command timed out after {plan['timeout_seconds']} seconds"
                    stdout_bytes = _to_bytes(exc.stdout)
                    stderr_bytes = _to_bytes(exc.stderr)
                except (OSError, OverflowError, ValueError) as exc:
                    failure_stage = "execute_error"
                    failure_error = f"failed to execute command: {exc}"
                else:
                    stdout_bytes = _to_bytes(completed.stdout)
                    stderr_bytes = _to_bytes(completed.stderr)
                    exit_code = completed.returncode
                    if exit_code != 0:
                        failure_stage = "command_failed"
                        failure_error = f"command exited with code {exit_code}"
            duration_seconds = round(time.monotonic() - started, 6)
            collected: dict[str, dict[str, Any]] = {}
            missing_outputs: list[str] = []
            invalid_outputs: list[str] = []
            output_dir_valid = False
            try:
                output_dir_valid = (
                    not output_dir.is_symlink() and output_dir.is_dir() and output_dir.resolve() == output_dir
                )
            except OSError:
                output_dir_valid = False
            if not output_dir_valid:
                invalid_outputs = sorted(plan["outputs"])
                if failure_stage is None:
                    failure_stage = "output_invalid"
                    failure_error = "output directory is missing, replaced or symlinked"
            else:
                for name, relative in sorted(plan["outputs"].items()):
                    candidate = output_dir
                    escaped = False
                    for part in relative.split("/"):
                        candidate = candidate / part
                        try:
                            if candidate.is_symlink():
                                escaped = True
                                break
                        except OSError:
                            escaped = True
                            break
                    if escaped:
                        invalid_outputs.append(name)
                        continue
                    try:
                        if not candidate.exists():
                            missing_outputs.append(name)
                            continue
                        if not candidate.is_file():
                            invalid_outputs.append(name)
                            continue
                        resolved_candidate = candidate.resolve(strict=True)
                        resolved_candidate.relative_to(output_dir)
                        stat_info = candidate.stat()
                        if stat_info.st_nlink != 1:
                            invalid_outputs.append(name)
                            continue
                        collected[name] = {
                            "path": candidate,
                            "bytes": stat_info.st_size,
                            "sha256": sha256_file(candidate),
                        }
                    except (OSError, ValueError):
                        invalid_outputs.append(name)
            if failure_stage is None:
                if missing_outputs:
                    failure_stage = "output_missing"
                    failure_error = f"declared outputs missing: {', '.join(missing_outputs)}"
                elif invalid_outputs:
                    failure_stage = "output_invalid"
                    failure_error = f"declared outputs invalid: {', '.join(invalid_outputs)}"
            success = failure_stage is None
            result = {
                "work_parent": work_parent,
                "output_dir": output_dir,
                "resolved_command": resolved_command,
                "stdout_bytes": stdout_bytes,
                "stderr_bytes": stderr_bytes,
                "exit_code": exit_code,
                "timed_out": timed_out,
                "duration_seconds": duration_seconds,
                "failure_stage": failure_stage,
                "failure_error": failure_error,
                "collected": collected,
                "missing_outputs": missing_outputs,
                "invalid_outputs": invalid_outputs,
                "success": success,
            }
            return resolved_command, result
        except Exception:
            shutil.rmtree(work_parent, ignore_errors=True)
            raise

    def _record_execution(
        self,
        *,
        plan: Mapping[str, Any],
        plan_id: str,
        plan_sha: str,
        plan_artifact: Path,
        dataset_handle: FrozenDataset,
        experiment_id: str,
        code_version: Mapping[str, Any],
        kind: str,
        result: Mapping[str, Any],
        reproduction: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        plan_artifact = Path(plan_artifact)
        if plan_artifact.is_symlink() or not plan_artifact.is_file():
            raise ExperimentPlanError("plan artifact is missing or symlinked before snapshot record")
        if sha256_file(plan_artifact) != plan_sha:
            raise ExperimentPlanError("plan artifact changed before snapshot record")
        check_registry_target(self.root)
        meta_dir = Path(tempfile.mkdtemp(prefix=".exp-meta-", dir=str(self.root)))
        try:
            artifacts: dict[str, Path] = {"plan.json": plan_artifact}
            stdout_file = meta_dir / "stdout.log"
            stdout_file.write_bytes(_to_bytes(result["stdout_bytes"]))
            stderr_file = meta_dir / "stderr.log"
            stderr_file.write_bytes(_to_bytes(result["stderr_bytes"]))
            artifacts["stdout.log"] = stdout_file
            artifacts["stderr.log"] = stderr_file
            for name, info in sorted(result["collected"].items()):
                artifacts[name] = info["path"]
            mismatch_report = reproduction if reproduction is not None and not reproduction["matched"] else None
            command_failed = not result["success"]
            final_error: str | None = None
            if mismatch_report is not None:
                mismatches = mismatch_report.get("mismatches", [])
                summary = "; ".join(
                    f"{item.get('field')}: expected {item.get('expected')!r}, got {item.get('actual')!r}"
                    for item in mismatches
                )
                final_error = f"reproduction_mismatch: {summary or 'source and reproduction differ'}"
            elif command_failed:
                final_error = str(result["failure_error"] or "experiment failed")
            status = "succeeded" if final_error is None else "failed"
            recorded_failure_stage = "reproduction_mismatch" if mismatch_report is not None else result["failure_stage"]
            if reproduction is not None:
                reproduction = {**reproduction, "reproduced_status": status}
                repro_file = meta_dir / "reproduction.json"
                repro_file.write_bytes((strict_json_dumps(reproduction, indent=2) + "\n").encode("utf-8"))
                artifacts["reproduction.json"] = repro_file
            if final_error is not None:
                failure_payload: dict[str, Any] = {
                    "format": "qp-research-experiment-failure",
                    "schema_version": "1.0",
                    "failure_stage": recorded_failure_stage,
                    "error": final_error,
                    "exit_code": result["exit_code"],
                    "timed_out": result["timed_out"],
                    "command": result["resolved_command"],
                    "working_dir": plan["working_dir"],
                    "duration_seconds": result["duration_seconds"],
                    "expected_outputs": sorted(plan["outputs"]),
                    "collected_outputs": {
                        name: {"bytes": info["bytes"], "sha256": info["sha256"]}
                        for name, info in sorted(result["collected"].items())
                    },
                    "missing_outputs": sorted(result["missing_outputs"]),
                    "invalid_outputs": sorted(result["invalid_outputs"]),
                }
                if mismatch_report is not None:
                    failure_payload["reproduction_mismatches"] = mismatch_report.get("mismatches", [])
                    failure_payload["underlying_failure_stage"] = result["failure_stage"]
                failure_file = meta_dir / "failure.json"
                failure_file.write_bytes((strict_json_dumps(failure_payload, indent=2) + "\n").encode("utf-8"))
                artifacts["failure.json"] = failure_file
            parameters = dict(plan["parameters"])
            parameters.update(
                {
                    "plan_id": plan_id,
                    "plan_sha256": plan_sha,
                    "kind": kind,
                    "hypothesis": plan["hypothesis"],
                    "protocol": plan["protocol"],
                    "tags": list(plan["tags"]),
                    "exit_code": result["exit_code"],
                    "duration_seconds": result["duration_seconds"],
                    "failure_stage": recorded_failure_stage,
                    "command_template": list(plan["command"]),
                    "working_dir": plan["working_dir"],
                    "outputs": {
                        name: {"bytes": info["bytes"], "sha256": info["sha256"]}
                        for name, info in sorted(result["collected"].items())
                    },
                    "missing_outputs": list(result["missing_outputs"]),
                }
            )
            if reproduction is not None:
                parameters.update(
                    {
                        "source_experiment_id": reproduction["source_experiment_id"],
                        "matched": reproduction["matched"],
                        "code_version_match": reproduction["code_version_match"],
                    }
                )
            recorded = self.store.record(
                experiment_id=experiment_id,
                name=plan["name"],
                dataset=dataset_handle,
                status=status,
                command=result["resolved_command"],
                parameters=parameters,
                code_version=dict(code_version),
                artifacts=artifacts,
                error=final_error,
            )
            append_registry_event(
                self.root,
                {
                    "format": REGISTRY_FORMAT,
                    "schema_version": REGISTRY_SCHEMA_VERSION,
                    "event": "experiment_recorded",
                    "experiment_id": experiment_id,
                    "plan_id": plan_id,
                    "plan_sha256": plan_sha,
                    "kind": kind,
                    "status": status,
                    "error": final_error,
                    "matched": None if reproduction is None else reproduction["matched"],
                    "source_experiment_id": (None if reproduction is None else reproduction["source_experiment_id"]),
                    "dataset_id": dataset_handle.manifest["dataset_id"],
                    "dataset_manifest_sha256": dataset_handle.manifest_sha256,
                    "record_sha256": recorded["record_sha256"],
                    "created_at": recorded["created_at"],
                },
            )
            return recorded
        finally:
            shutil.rmtree(meta_dir, ignore_errors=True)

    def run_plan(
        self,
        plan_id: str,
        *,
        experiment_id: str | None = None,
        dataset: FrozenDataset | Path | str | None = None,
        code_version: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        plan, plan_sha = self.load_plan(plan_id, verify=True)
        if code_version is None:
            current_code_version = capture_code_version(plan["working_dir"])
        else:
            current_code_version = validate_code_version(code_version)
        if current_code_version != plan["code_version"]:
            raise ExperimentPlanError(
                "code_version differs from registered plan: "
                f"plan={plan['code_version']!r}, current={current_code_version!r}"
            )
        if dataset is None:
            dataset_handle = self._open_dataset(plan["dataset"]["path"])
        else:
            dataset_handle = self._open_dataset(dataset)
        self._check_dataset_matches(plan["dataset"], dataset_handle)
        experiment_id = self._ensure_new_experiment_id(experiment_id)
        resolved_command, result = self._execute_plan(
            plan,
            plan_id=plan["plan_id"],
            experiment_id=experiment_id,
            dataset_handle=dataset_handle,
        )
        try:
            return self._record_execution(
                plan=plan,
                plan_id=plan["plan_id"],
                plan_sha=plan_sha,
                plan_artifact=self.plans_dir / f"{plan['plan_id']}.json",
                dataset_handle=dataset_handle,
                experiment_id=experiment_id,
                code_version=current_code_version,
                kind="experiment",
                result=result,
            )
        finally:
            shutil.rmtree(result["work_parent"], ignore_errors=True)

    # ------------------------------------------------------------ reproduction
    def _read_original_metadata(self, experiment_id: str) -> dict[str, Any]:
        experiment_id = validate_identifier(experiment_id, kind="experiment")
        path = self.store.experiments_dir / experiment_id / "experiment.json"
        try:
            metadata, _, _ = read_json_file(path)
        except ExperimentError as exc:
            raise ExperimentReproductionError(f"source experiment is unreadable: {exc}") from exc
        if not isinstance(metadata, dict) or metadata.get("format") != EXPERIMENT_FORMAT:
            raise ExperimentReproductionError("source experiment metadata has an unexpected format")
        return metadata

    def reproduce(
        self,
        experiment_id: str,
        *,
        new_experiment_id: str | None = None,
        dataset: FrozenDataset | Path | str | None = None,
        code_version: Mapping[str, Any] | None = None,
        allow_code_version_mismatch: bool = False,
    ) -> dict[str, Any]:
        experiment_id = validate_identifier(experiment_id, kind="experiment")
        source_report = self.verify_experiment(experiment_id)
        if not source_report["ok"]:
            raise ExperimentReproductionError(f"source experiment verification failed: {source_report['errors']!r}")
        original = self._read_original_metadata(experiment_id)
        original_parameters = original.get("parameters")
        if not isinstance(original_parameters, Mapping):
            raise ExperimentReproductionError("source experiment parameters are missing")
        plan_artifact = self.store.experiments_dir / experiment_id / "artifacts" / "plan.json"
        if plan_artifact.is_symlink() or not plan_artifact.is_file():
            raise ExperimentReproductionError("source experiment has no reproducible plan artifact")
        plan_raw = plan_artifact.read_bytes()
        plan_sha = sha256_bytes(plan_raw)
        try:
            plan_parsed = strict_json_loads(plan_raw)
        except Exception as exc:
            raise ExperimentReproductionError(f"source plan artifact is invalid JSON: {exc}") from exc
        plan_id = plan_parsed.get("plan_id") if isinstance(plan_parsed, Mapping) else None
        try:
            plan = self._validate_plan_dict(plan_parsed, expected_plan_id=plan_id)
        except ExperimentError as exc:
            raise ExperimentReproductionError(f"source plan artifact is invalid: {exc}") from exc
        if original_parameters.get("plan_id") != plan["plan_id"]:
            raise ExperimentReproductionError("source plan_id does not match snapshot parameters")
        if original_parameters.get("plan_sha256") != plan_sha:
            raise ExperimentReproductionError("source plan artifact hash does not match snapshot parameters")
        if dataset is None:
            source_path = original.get("dataset_path")
            if not isinstance(source_path, str) or not source_path.strip():
                raise ExperimentReproductionError("source snapshot has no valid dataset_path")
            dataset_handle = self._open_dataset(source_path)
        else:
            dataset_handle = self._open_dataset(dataset)
        for metadata_key, manifest_key in (
            ("dataset_id", "dataset_id"),
            ("dataset_content_sha256", "content_sha256"),
            ("dataset_manifest_sha256", "manifest_sha256"),
        ):
            expected_value = original.get(metadata_key)
            actual_value = (
                dataset_handle.manifest_sha256
                if metadata_key == "dataset_manifest_sha256"
                else dataset_handle.manifest.get(manifest_key)
            )
            if expected_value != actual_value:
                raise ExperimentInputError(f"reproduction dataset {manifest_key} does not match source experiment")
        if code_version is None:
            current_code_version = capture_code_version(plan["working_dir"])
        else:
            current_code_version = validate_code_version(code_version)
        original_code_version = original.get("code_version")
        code_version_match = current_code_version == original_code_version
        if not code_version_match and not allow_code_version_mismatch:
            raise ExperimentReproductionError(
                "code_version differs from source experiment: "
                f"source={original_code_version!r}, current={current_code_version!r}"
            )
        new_experiment_id = self._ensure_new_experiment_id(new_experiment_id, prefix="repro")
        resolved_command, result = self._execute_plan(
            plan,
            plan_id=plan["plan_id"],
            experiment_id=new_experiment_id,
            dataset_handle=dataset_handle,
        )
        try:
            original_status = original.get("status")
            expected_outputs: dict[str, str | None] = {}
            actual_outputs: dict[str, str | None] = {}
            mismatches: list[dict[str, Any]] = []
            if not code_version_match:
                mismatches.append(
                    {
                        "field": "code_version",
                        "expected": original_code_version,
                        "actual": current_code_version,
                    }
                )
            original_artifacts = original["artifacts"] if isinstance(original.get("artifacts"), Mapping) else {}
            for name in sorted(plan["outputs"]):
                info = original_artifacts.get(name)
                expected_sha = info.get("sha256") if isinstance(info, Mapping) else None
                expected_outputs[name] = expected_sha
                actual = result["collected"].get(name)
                actual_sha = actual["sha256"] if actual else None
                actual_outputs[name] = actual_sha
                if expected_sha is None and original_status == "failed":
                    if actual_sha is not None:
                        mismatches.append(
                            {
                                "field": f"output.{name}",
                                "expected": "absent-in-source-failed-run",
                                "actual": actual_sha,
                            }
                        )
                    continue
                if expected_sha is None:
                    mismatches.append(
                        {
                            "field": f"original_output.{name}",
                            "expected": "present",
                            "actual": "missing-in-source-snapshot",
                        }
                    )
                elif actual_sha is None:
                    mismatches.append(
                        {
                            "field": f"output.{name}",
                            "expected": expected_sha,
                            "actual": "missing",
                        }
                    )
                elif actual_sha != expected_sha:
                    mismatches.append(
                        {
                            "field": f"output.{name}",
                            "expected": expected_sha,
                            "actual": actual_sha,
                        }
                    )
            if original_status == "succeeded":
                if not result["success"]:
                    mismatches.append(
                        {
                            "field": "exit_status",
                            "expected": 0,
                            "actual": result["exit_code"],
                            "failure_stage": result["failure_stage"],
                        }
                    )
            elif original_status == "failed":
                if result["success"]:
                    mismatches.append(
                        {
                            "field": "exit_status",
                            "expected": "failed",
                            "actual": 0,
                        }
                    )
                else:
                    expected_stage = original_parameters.get("failure_stage")
                    if result["failure_stage"] != expected_stage:
                        mismatches.append(
                            {
                                "field": "failure_stage",
                                "expected": expected_stage,
                                "actual": result["failure_stage"],
                            }
                        )
                    if original_parameters.get("exit_code") != result["exit_code"]:
                        mismatches.append(
                            {
                                "field": "exit_code",
                                "expected": original_parameters.get("exit_code"),
                                "actual": result["exit_code"],
                            }
                        )
                    expected_missing = sorted(original_parameters.get("missing_outputs") or [])
                    actual_missing = sorted(result["missing_outputs"])
                    if expected_missing != actual_missing:
                        mismatches.append(
                            {
                                "field": "missing_outputs",
                                "expected": expected_missing,
                                "actual": actual_missing,
                            }
                        )
            else:
                mismatches.append({"field": "source_status", "expected": "succeeded|failed", "actual": original_status})
            matched = not mismatches and code_version_match
            reproduction = {
                "format": REPRODUCTION_FORMAT,
                "schema_version": REPRODUCTION_SCHEMA_VERSION,
                "source_experiment_id": experiment_id,
                "source_experiment_sha256": sha256_file(self.store.experiments_dir / experiment_id / "experiment.json"),
                "source_status": original_status,
                "plan_id": plan["plan_id"],
                "plan_sha256": plan_sha,
                "dataset_id": original.get("dataset_id"),
                "code_version_original": original_code_version,
                "code_version_current": current_code_version,
                "code_version_match": code_version_match,
                "matched": matched,
                "expected_outputs": expected_outputs,
                "actual_outputs": actual_outputs,
                "mismatches": mismatches,
                "reproduced_status": "succeeded" if result["success"] and matched else "failed",
            }
            recorded = self._record_execution(
                plan=plan,
                plan_id=plan["plan_id"],
                plan_sha=plan_sha,
                plan_artifact=plan_artifact,
                dataset_handle=dataset_handle,
                experiment_id=new_experiment_id,
                code_version=current_code_version,
                kind="reproduction",
                result=result,
                reproduction=reproduction,
            )
            return {**recorded, "reproduction": reproduction}
        finally:
            shutil.rmtree(result["work_parent"], ignore_errors=True)

    # ------------------------------------------------------------ inspection
    def list_experiments(
        self,
        *,
        status: str | None = None,
        plan_id: str | None = None,
        tag: str | None = None,
    ) -> list[dict[str, Any]]:
        if status is not None and (not isinstance(status, str) or status not in {"succeeded", "failed"}):
            raise ExperimentInputError(f"invalid status filter: {status!r}")
        if plan_id is not None:
            plan_id = validate_identifier(plan_id, kind="plan")
        try:
            items = self.store.list_experiments()
        except FreezeError as exc:
            raise ExperimentError(f"experiment metadata is unreadable: {exc}") from exc
        filtered: list[dict[str, Any]] = []
        for item in items:
            parameters = item["parameters"] if isinstance(item.get("parameters"), Mapping) else {}
            if status is not None and item.get("status") != status:
                continue
            if plan_id is not None and parameters.get("plan_id") != plan_id:
                continue
            if tag is not None:
                tags = parameters.get("tags")
                if not isinstance(tags, list) or tag not in tags:
                    continue
            filtered.append(item)
        return filtered

    def list_failures(
        self,
        *,
        plan_id: str | None = None,
        tag: str | None = None,
    ) -> list[dict[str, Any]]:
        return self.list_experiments(status="failed", plan_id=plan_id, tag=tag)

    def get_experiment(self, experiment_id: str) -> dict[str, Any]:
        experiment_id = validate_identifier(experiment_id, kind="experiment")
        experiment_dir = self.store.experiments_dir / experiment_id
        if self.root.is_symlink():
            raise ExperimentError(f"experiment root must not be a symlink: {self.root}")
        if self.store.experiments_dir.is_symlink() or experiment_dir.is_symlink():
            raise ExperimentError(f"experiment path must not be a symlink: {experiment_id}")
        path = experiment_dir / "experiment.json"
        if path.is_symlink() or not path.is_file():
            raise ExperimentError(f"experiment not found: {experiment_id}")
        try:
            metadata, _, _ = read_json_file(path)
        except ExperimentError:
            raise
        if not isinstance(metadata, dict):
            raise ExperimentError(f"experiment metadata is invalid: {experiment_id}")
        metadata = dict(metadata)
        metadata["path"] = str(experiment_dir)
        return metadata

    # ------------------------------------------------------------ verification
    def verify_plan(self, plan_id: str) -> dict[str, Any]:
        errors: list[dict[str, Any]] = []
        try:
            plan_id = validate_identifier(plan_id, kind="plan")
        except ExperimentError as exc:
            return {
                "ok": False,
                "plan_id": plan_id,
                "plan_sha256": None,
                "path": None,
                "errors": [_error("invalid_plan_id", str(exc))],
            }
        path = self.plans_dir / f"{plan_id}.json"
        plan_sha: str | None = None
        validated_plan: dict[str, Any] | None = None
        if self.root.is_symlink():
            errors.append(_error("root_symlink", f"experiment root must not be a symlink: {self.root}"))
        elif self.plans_dir.is_symlink():
            errors.append(_error("plans_directory_symlink", f"plans directory must not be a symlink: {self.plans_dir}"))
        elif path.is_symlink():
            errors.append(_error("plan_symlink", f"plan file must not be a symlink: {plan_id}"))
        elif not path.is_file():
            errors.append(_error("plan_missing", f"plan file missing: {plan_id}"))
        else:
            try:
                raw = path.read_bytes()
                parsed = strict_json_loads(raw)
                validated_plan = self._validate_plan_dict(parsed, expected_plan_id=plan_id)
                plan_sha = sha256_bytes(raw)
            except Exception as exc:
                errors.append(_error("plan_invalid", f"plan file is invalid: {exc}"))
        try:
            events = self._read_registry_for_plan(plan_id)
        except ExperimentError as exc:
            errors.append(_error("plan_registry_invalid", f"registry is unreadable: {exc}"))
            events = []
        if not events:
            errors.append(_error("plan_not_registered", f"plan is not registered in registry.jsonl: {plan_id}"))
        elif len(events) > 1:
            errors.append(_error("plan_duplicate_registration", f"duplicate plan registration events: {plan_id}"))
        elif plan_sha is not None:
            event = events[0]
            if event.get("plan_id") != plan_id:
                errors.append(_error("registry_event_invalid", "plan_registered event plan_id mismatch"))
            for problem in _validate_registry_event(event, "plan_registered"):
                errors.append(_error("registry_event_invalid", problem))
            if event.get("plan_sha256") != plan_sha:
                errors.append(
                    _error(
                        "plan_hash_mismatch",
                        f"plan file hash does not match registration: {plan_id}",
                        details={"recorded": event.get("plan_sha256"), "actual": plan_sha},
                    )
                )
            if validated_plan is not None and event.get("plan_sha256") == plan_sha:
                expected_metadata = {
                    "name": validated_plan["name"],
                    "hypothesis": validated_plan["hypothesis"],
                    "protocol": validated_plan["protocol"],
                    "tags": validated_plan["tags"],
                    "dataset_id": validated_plan["dataset"]["dataset_id"],
                    "dataset_manifest_sha256": validated_plan["dataset"]["manifest_sha256"],
                    "created_at": validated_plan["registered_at"],
                }
                for field, expected_value in expected_metadata.items():
                    if event.get(field) != expected_value:
                        errors.append(
                            _error(
                                "plan_registry_metadata_mismatch",
                                f"plan registration metadata mismatch for field: {field}",
                                {"recorded": event.get(field), "plan": expected_value},
                            )
                        )
        return {
            "ok": not errors,
            "plan_id": plan_id,
            "plan_sha256": plan_sha,
            "path": str(path) if path.exists() else None,
            "errors": errors,
        }

    def verify_experiment(self, experiment_id: str) -> dict[str, Any]:
        base_report = self.store.verify_experiment(experiment_id)
        errors = list(base_report.get("errors", []))
        try:
            experiment_id = validate_identifier(experiment_id, kind="experiment")
        except ExperimentError as exc:
            if base_report.get("ok"):
                errors.append(_error("invalid_experiment_id", str(exc)))
            return {**base_report, "ok": False, "errors": errors}
        if self.root.is_symlink() or self.store.experiments_dir.is_symlink():
            return {**base_report, "ok": False, "errors": errors}
        experiment_dir = self.store.experiments_dir / experiment_id
        if experiment_dir.is_symlink():
            return {**base_report, "ok": False, "errors": errors}
        metadata_path = experiment_dir / "experiment.json"
        metadata: dict[str, Any] | None = None
        metadata_readable = False
        if metadata_path.is_symlink():
            if not any(item.get("code") == "experiment_file_symlink" for item in errors):
                errors.append(_error("experiment_file_symlink", "experiment.json must not be a symlink"))
        elif metadata_path.is_file():
            try:
                parsed = strict_json_loads(metadata_path.read_text(encoding="utf-8"))
            except Exception:
                parsed = None
            if isinstance(parsed, dict):
                metadata = parsed
                metadata_readable = True
        parameters = metadata.get("parameters") if isinstance(metadata, Mapping) else {}
        if not isinstance(parameters, Mapping):
            parameters = {}
        artifacts_meta = metadata.get("artifacts") if isinstance(metadata, Mapping) else {}
        if not isinstance(artifacts_meta, Mapping):
            artifacts_meta = {}
        markers = (
            "plan_id" in parameters
            or "plan_sha256" in parameters
            or "plan.json" in artifacts_meta
            or "reproduction.json" in artifacts_meta
        )
        registry_events: list[dict[str, Any]] = []
        registry_ok = True
        try:
            registry_events = read_registry(self.root)
        except ExperimentError as exc:
            errors.append(_error("registry_invalid", f"registry is unreadable: {exc}"))
            registry_ok = False
        recorded_events = [
            entry
            for entry in registry_events
            if entry.get("event") == "experiment_recorded" and entry.get("experiment_id") == experiment_id
        ]
        managed = bool(markers) or bool(recorded_events)
        if managed:
            if not markers:
                errors.append(
                    _error(
                        "managed_metadata_invalid",
                        "snapshot has managed artifacts/registry event but lacks managed parameters",
                    )
                )
            plan_id: str | None = None
            plan_sha: str | None = None
            if isinstance(parameters.get("plan_id"), str):
                try:
                    plan_id = validate_identifier(parameters["plan_id"], kind="plan")
                except ExperimentError as exc:
                    errors.append(_error("managed_metadata_invalid", str(exc)))
            elif "plan_id" in parameters:
                errors.append(_error("managed_metadata_invalid", "plan_id must be a string"))
            if isinstance(parameters.get("plan_sha256"), str) and _is_digest(parameters.get("plan_sha256")):
                plan_sha = parameters["plan_sha256"]
            elif "plan_sha256" in parameters:
                errors.append(_error("managed_metadata_invalid", "plan_sha256 must be a SHA-256 digest"))
            expected_kind = parameters.get("kind")
            if not isinstance(expected_kind, str) or expected_kind not in {"experiment", "reproduction"}:
                errors.append(_error("managed_metadata_invalid", "managed kind must be experiment or reproduction"))
            if markers and (plan_id is None or plan_sha is None):
                errors.append(_error("managed_metadata_invalid", "managed experiment lacks valid plan_id/plan_sha256"))
            if plan_id is not None and plan_sha is not None and metadata is not None:
                plan_artifact = experiment_dir / "artifacts" / "plan.json"
                if plan_artifact.is_symlink():
                    errors.append(_error("plan_artifact_symlink", "snapshot plan.json artifact must not be a symlink"))
                elif not plan_artifact.is_file():
                    errors.append(_error("plan_artifact_missing", "managed snapshot lacks plan.json artifact"))
                else:
                    actual_plan_artifact_sha = sha256_file(plan_artifact)
                    if actual_plan_artifact_sha != plan_sha:
                        errors.append(
                            _error(
                                "plan_artifact_hash_mismatch",
                                "snapshot plan.json artifact does not match parameters.plan_sha256",
                                {"recorded": plan_sha, "actual": actual_plan_artifact_sha},
                            )
                        )
                registered_plan = self.plans_dir / f"{plan_id}.json"
                if self.plans_dir.is_symlink() or registered_plan.is_symlink():
                    errors.append(_error("plans_directory_symlink", "plans directory/plan file must not be a symlink"))
                elif not registered_plan.is_file():
                    errors.append(_error("plan_missing", f"registered plan file missing: {plan_id}"))
                else:
                    actual_plan_sha = sha256_file(registered_plan)
                    if actual_plan_sha != plan_sha:
                        errors.append(
                            _error(
                                "plan_hash_mismatch",
                                f"registered plan file does not match snapshot plan hash: {plan_id}",
                                {"recorded": plan_sha, "actual": actual_plan_sha},
                            )
                        )
                plan_report = self.verify_plan(plan_id)
                if not plan_report["ok"]:
                    for item in plan_report["errors"]:
                        errors.append({**item, "scope": "registered_plan"})
            if recorded_events:
                if len(recorded_events) > 1:
                    errors.append(
                        _error("experiment_duplicate_registry", "managed experiment has duplicate registry events")
                    )
                for registry_event in recorded_events:
                    for problem in _validate_registry_event(registry_event, "experiment_recorded"):
                        errors.append(_error("registry_event_invalid", problem))
                registry_event = recorded_events[0]
                if metadata is None or not metadata_readable:
                    errors.append(
                        _error("registry_event_without_snapshot", "registry event has no readable snapshot metadata")
                    )
                else:
                    actual_record_sha = None if metadata_path.is_symlink() else sha256_file(metadata_path)
                    if actual_record_sha is not None and registry_event.get("record_sha256") != actual_record_sha:
                        errors.append(
                            _error(
                                "registry_record_hash_mismatch",
                                "experiment.json does not match registry record digest",
                                {"recorded": registry_event.get("record_sha256"), "actual": actual_record_sha},
                            )
                        )
                    for field, labels in (
                        ("plan_id", "plan_id"),
                        ("plan_sha256", "plan_sha256"),
                    ):
                        if registry_event.get(field) != parameters.get(field):
                            errors.append(_error(f"registry_{field}_mismatch", f"registry {labels} mismatch"))
                    if registry_event.get("status") != metadata.get("status"):
                        errors.append(_error("registry_status_mismatch", "registry status mismatch"))
                    if registry_event.get("error") != metadata.get("error"):
                        errors.append(_error("registry_status_mismatch", "registry error mismatch"))
                    if registry_event.get("created_at") != metadata.get("created_at"):
                        errors.append(_error("registry_created_at_mismatch", "registry created_at mismatch"))
                    if registry_event.get("dataset_id") != metadata.get("dataset_id"):
                        errors.append(_error("registry_dataset_mismatch", "registry dataset_id mismatch"))
                    if registry_event.get("dataset_manifest_sha256") != metadata.get("dataset_manifest_sha256"):
                        errors.append(_error("registry_dataset_mismatch", "registry dataset_manifest_sha256 mismatch"))
                    if registry_event.get("kind") != expected_kind:
                        errors.append(_error("registry_kind_mismatch", "registry kind mismatch"))
                    if expected_kind == "reproduction":
                        if registry_event.get("source_experiment_id") != parameters.get("source_experiment_id"):
                            errors.append(_error("registry_source_mismatch", "registry source_experiment_id mismatch"))
                        if registry_event.get("matched") != parameters.get("matched"):
                            errors.append(_error("registry_source_mismatch", "registry matched mismatch"))
                    elif (
                        registry_event.get("matched") is not None
                        or registry_event.get("source_experiment_id") is not None
                    ):
                        errors.append(_error("registry_source_mismatch", "non-reproduction registry source mismatch"))
            elif markers and registry_ok:
                errors.append(_error("experiment_not_in_registry", "managed experiment is missing from registry.jsonl"))
            if expected_kind == "reproduction" and metadata is not None:
                receipt_path = experiment_dir / "artifacts" / "reproduction.json"
                if receipt_path.is_symlink():
                    errors.append(_error("reproduction_receipt_invalid", "reproduction receipt must not be symlink"))
                elif not receipt_path.is_file():
                    errors.append(_error("reproduction_receipt_missing", "reproduction snapshot lacks receipt"))
                else:
                    try:
                        receipt = strict_json_loads(receipt_path.read_text(encoding="utf-8"))
                    except Exception as exc:
                        errors.append(_error("reproduction_receipt_invalid", f"invalid receipt JSON: {exc}"))
                    else:
                        if not isinstance(receipt, dict) or receipt.get("format") != REPRODUCTION_FORMAT:
                            errors.append(_error("reproduction_receipt_invalid", "unexpected reproduction receipt"))
                        else:
                            if receipt.get("schema_version") != REPRODUCTION_SCHEMA_VERSION:
                                errors.append(_error("reproduction_receipt_invalid", "receipt schema_version mismatch"))
                            for key, expected_value in (
                                ("source_experiment_id", parameters.get("source_experiment_id")),
                                ("matched", parameters.get("matched")),
                                ("code_version_match", parameters.get("code_version_match")),
                                ("plan_id", plan_id),
                                ("plan_sha256", plan_sha),
                                ("dataset_id", metadata.get("dataset_id")),
                                ("reproduced_status", metadata.get("status")),
                            ):
                                if receipt.get(key) != expected_value:
                                    errors.append(
                                        _error(
                                            "reproduction_receipt_invalid",
                                            f"receipt {key} mismatch",
                                        )
                                    )
                            if parameters.get("matched") is True:
                                if receipt.get("source_status") != metadata.get("status"):
                                    errors.append(
                                        _error(
                                            "reproduction_receipt_invalid",
                                            "receipt source_status mismatch for matched reproduction",
                                        )
                                    )
                            else:
                                receipt_source_status = receipt.get("source_status")
                                if not isinstance(receipt_source_status, str) or receipt_source_status not in {
                                    "succeeded",
                                    "failed",
                                }:
                                    errors.append(
                                        _error(
                                            "reproduction_receipt_invalid",
                                            "receipt source_status is invalid",
                                        )
                                    )
                            if not isinstance(receipt.get("mismatches"), list):
                                errors.append(
                                    _error("reproduction_receipt_invalid", "receipt mismatches must be a list")
                                )
                            elif receipt.get("matched") is True and receipt["mismatches"]:
                                errors.append(
                                    _error(
                                        "reproduction_receipt_invalid",
                                        "matched receipt must not contain mismatches",
                                    )
                                )
                            elif receipt.get("matched") is False and not receipt["mismatches"]:
                                errors.append(
                                    _error(
                                        "reproduction_receipt_invalid",
                                        "unmatched receipt must contain mismatches",
                                    )
                                )
                            if not isinstance(receipt.get("expected_outputs"), Mapping) or not isinstance(
                                receipt.get("actual_outputs"), Mapping
                            ):
                                errors.append(
                                    _error("reproduction_receipt_invalid", "receipt outputs must be mappings")
                                )
                            elif (
                                receipt.get("matched") is True
                                and receipt["expected_outputs"] != receipt["actual_outputs"]
                            ):
                                errors.append(
                                    _error(
                                        "reproduction_receipt_invalid",
                                        "matched receipt expected/actual outputs differ",
                                    )
                                )
        return {
            "ok": not errors,
            "errors": errors,
            "experiment_id": experiment_id,
            "path": base_report.get("path"),
        }

    def verify_inventory(self) -> dict[str, Any]:
        errors: list[dict[str, Any]] = []
        plans: list[str] = []
        experiments: dict[str, dict[str, Any]] = {}
        root_usable = False
        if self.root.is_symlink():
            errors.append(_error("root_symlink", f"experiment root must not be a symlink: {self.root}"))
        elif not self.root.exists():
            errors.append(_error("root_missing", f"experiment root does not exist: {self.root}"))
        elif not self.root.is_dir():
            errors.append(_error("root_not_directory", f"experiment root is not a directory: {self.root}"))
        else:
            root_usable = True
            for path in sorted(self.root.iterdir()):
                if path.name.startswith("."):
                    continue
                if path.name in {"registry.jsonl", "audit.jsonl", "experiments", "plans"}:
                    if path.is_symlink():
                        errors.append(
                            _error(
                                "root_symlink_entry",
                                f"symlink entry is not allowed in experiment root: {path.name}",
                                details={"entry": path.name},
                            )
                        )
                    elif path.name in {"registry.jsonl", "audit.jsonl"} and not path.is_file():
                        errors.append(
                            _error(
                                "root_unexpected_entry",
                                f"expected regular file in experiment root: {path.name}",
                                details={"entry": path.name},
                            )
                        )
                    elif path.name in {"experiments", "plans"} and not path.is_dir():
                        errors.append(
                            _error(
                                "root_unexpected_entry",
                                f"expected directory in experiment root: {path.name}",
                                details={"entry": path.name},
                            )
                        )
                    continue
                errors.append(
                    _error(
                        "root_unexpected_entry",
                        f"unexpected entry in experiment root: {path.name}",
                        details={"entry": path.name},
                    )
                )
        try:
            registry_events = read_registry(self.root) if root_usable else []
        except ExperimentError as exc:
            errors.append(_error("registry_invalid", f"registry is unreadable: {exc}"))
            registry_events = []
        plan_events: dict[str, list[dict[str, Any]]] = {}
        experiment_events: dict[str, list[dict[str, Any]]] = {}
        for entry in registry_events:
            event = entry.get("event")
            if event == "plan_registered":
                plan_id = entry.get("plan_id")
                if not isinstance(plan_id, str):
                    errors.append(_error("plan_registry_invalid", "plan_registered event lacks plan_id"))
                    continue
                plan_events.setdefault(plan_id, []).append(entry)
            elif event == "experiment_recorded":
                experiment_id = entry.get("experiment_id")
                if not isinstance(experiment_id, str):
                    errors.append(_error("experiment_registry_invalid", "experiment_recorded event lacks id"))
                    continue
                experiment_events.setdefault(experiment_id, []).append(entry)
            else:
                errors.append(_error("registry_invalid", f"unknown registry event: {event!r}"))
        plan_files: set[str] = set()
        if root_usable and self.plans_dir.is_symlink():
            if not any(item.get("code") == "root_symlink_entry" for item in errors):
                errors.append(_error("plans_directory_symlink", "plans directory must not be a symlink"))
        elif root_usable and self.plans_dir.is_dir():
            for path in sorted(self.plans_dir.iterdir()):
                if path.name.startswith("."):
                    continue
                if path.suffix != ".json" or path.is_symlink() or not path.is_file():
                    errors.append(
                        _error(
                            "plan_unexpected_file",
                            f"unexpected entry in plans directory: {path.name}",
                            details={"entry": path.name},
                        )
                    )
                    continue
                plan_id = path.stem
                plan_files.add(plan_id)
                report = self.verify_plan(plan_id)
                if not report["ok"]:
                    for item in report["errors"]:
                        errors.append({**item, "plan_id": plan_id})
                else:
                    plans.append(plan_id)
        for plan_id in sorted(plan_events):
            for event in plan_events[plan_id]:
                for problem in _validate_registry_event(event, "plan_registered"):
                    errors.append(_error("registry_event_invalid", problem, details={"plan_id": plan_id}))
            if plan_id not in plan_files:
                errors.append(
                    _error("plan_missing", f"registered plan file is missing: {plan_id}", details={"plan_id": plan_id})
                )
            if len(plan_events[plan_id]) > 1:
                errors.append(
                    _error(
                        "plan_duplicate_registration",
                        f"duplicate registration events for plan: {plan_id}",
                        details={"plan_id": plan_id},
                    )
                )
        audit_entries: list[dict[str, Any]] = []
        audit_ids: set[str] = set()
        if root_usable:
            try:
                audit_entries = self.store._audit_entries()
            except Exception as exc:
                errors.append(_error("audit_invalid", f"audit.jsonl is unreadable: {exc}"))
            for entry in audit_entries:
                experiment_id = entry.get("experiment_id") if isinstance(entry, dict) else None
                if isinstance(experiment_id, str):
                    audit_ids.add(experiment_id)
        experiment_ids: set[str] = set()
        if root_usable and self.store.experiments_dir.is_symlink():
            if not any(item.get("code") == "root_symlink_entry" for item in errors):
                errors.append(_error("experiments_directory_symlink", "experiments directory must not be a symlink"))
        elif root_usable and self.store.experiments_dir.is_dir():
            for path in sorted(self.store.experiments_dir.iterdir()):
                if path.name.startswith("."):
                    errors.append(
                        _error(
                            "experiment_unexpected_entry",
                            f"hidden entry in experiments directory is not allowed: {path.name}",
                            details={"entry": path.name},
                        )
                    )
                    continue
                experiment_ids.add(path.name)
                if path.name not in audit_ids:
                    errors.append(
                        _error(
                            "experiment_orphan_directory",
                            f"experiment directory is not present in audit.jsonl: {path.name}",
                            details={"experiment_id": path.name},
                        )
                    )
        for experiment_id in sorted(audit_ids | experiment_ids | set(experiment_events)):
            report = self.verify_experiment(experiment_id)
            status = None
            try:
                metadata = self.get_experiment(experiment_id)
                status = metadata.get("status")
            except ExperimentError:
                pass
            experiments[experiment_id] = {
                "ok": report["ok"],
                "status": status,
                "errors": report["errors"],
            }
            if not report["ok"]:
                for item in report["errors"]:
                    errors.append({**item, "experiment_id": experiment_id})
        failures = sorted(
            experiment_id for experiment_id, report in experiments.items() if report.get("status") == "failed"
        )
        return {
            "ok": not errors,
            "plans": sorted(plans),
            "experiments": experiments,
            "failures": failures,
            "registry_events": len(registry_events),
            "errors": errors,
        }
