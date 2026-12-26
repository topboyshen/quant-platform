"""Immutable experiment snapshots and append-only failure audit."""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import stat
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from .errors import FreezeError, FreezeImmutabilityError
from .manifest import sha256_bytes
from .reader import FrozenDataset, open_frozen_dataset
from .schema import CST, UTC, normalize_as_of
from .source import sha256_file

EXPERIMENT_FORMAT = "qp-research-experiment"
EXPERIMENT_SCHEMA_VERSION = "1.0"


def _error(code: str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "code": code,
        "severity": "error",
        "table": "experiment",
        "message": message,
        "details": details or {},
    }


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"non-finite JSON constant not allowed: {token}")


def _strict_json_loads(raw: str | bytes) -> Any:
    text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
    return json.loads(text, parse_constant=_reject_json_constant)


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


def _copy_regular_file_no_follow(source: Path, destination: Path) -> None:
    if source.is_symlink():
        raise FreezeError(f"artifact source must not be a symlink: {source}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        source_fd = os.open(source, flags)
    except OSError as exc:
        raise FreezeError(f"artifact source is missing or unsafe: {source}: {exc}") from exc
    try:
        if not stat.S_ISREG(os.fstat(source_fd).st_mode):
            raise FreezeError(f"artifact source is not a regular file: {source}")
        dest_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        try:
            dest_fd = os.open(destination, dest_flags, 0o600)
        except OSError as exc:
            raise FreezeError(f"cannot create artifact destination safely: {destination}: {exc}") from exc
        try:
            while True:
                chunk = os.read(source_fd, 1024 * 1024)
                if not chunk:
                    break
                offset = 0
                while offset < len(chunk):
                    offset += os.write(dest_fd, chunk[offset:])
            os.fsync(dest_fd)
        finally:
            os.close(dest_fd)
    finally:
        os.close(source_fd)


def _validate_experiment_id(experiment_id: str) -> None:
    if (
        not isinstance(experiment_id, str)
        or not experiment_id
        or "/" in experiment_id
        or "\\" in experiment_id
        or experiment_id in {".", ".."}
        or any(ord(char) < 32 or ord(char) == 127 for char in experiment_id)
    ):
        raise FreezeError(f"invalid experiment_id: {experiment_id!r}")


def _safe_snapshot_path(experiment_dir: Path, relative: Any) -> Path | None:
    if not isinstance(relative, str) or not relative or "\\" in relative or "\x00" in relative:
        return None
    candidate = Path(relative)
    if candidate.is_absolute() or any(part in {"", ".", ".."} for part in relative.split("/")):
        return None
    target = experiment_dir / candidate
    try:
        target.resolve().relative_to(experiment_dir.resolve())
    except (OSError, ValueError):
        return None
    return target


def _cleanup_tree(path: Path) -> None:
    if not path.exists():
        return
    for item in sorted(path.rglob("*"), key=lambda item: len(item.parts), reverse=True):
        try:
            os.chmod(item, 0o755 if item.is_dir() else 0o644)
        except OSError:
            pass
    try:
        os.chmod(path, 0o755)
    except OSError:
        pass
    shutil.rmtree(path, ignore_errors=True)


class ExperimentStore:
    """Write-once experiment snapshots and failure audit log."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    @property
    def experiments_dir(self) -> Path:
        return self.root / "experiments"

    @property
    def audit_path(self) -> Path:
        return self.root / "audit.jsonl"

    def record(
        self,
        *,
        experiment_id: str | None = None,
        name: str,
        dataset: FrozenDataset | Path,
        status: str,
        command: Sequence[str] | str,
        parameters: Mapping[str, Any],
        code_version: Mapping[str, Any],
        results: Sequence[Mapping[str, Any]] | None = None,
        artifacts: Mapping[str, Path] | None = None,
        error: str | None = None,
        as_of: Any = None,
    ) -> dict[str, Any]:
        if not isinstance(status, str) or status not in {"succeeded", "failed"}:
            raise FreezeError(f"experiment status must be succeeded or failed, got {status!r}")
        if status == "failed" and not error:
            raise FreezeError("failed experiment snapshot requires an error message")
        if isinstance(dataset, (str, os.PathLike)):
            dataset_handle = open_frozen_dataset(Path(dataset))
        else:
            dataset_handle = dataset
        if self.root.is_symlink():
            raise FreezeError(f"experiment root must not be a symlink: {self.root}")
        if self.root.exists() and not self.root.is_dir():
            raise FreezeError(f"experiment root is not a directory: {self.root}")
        self.root.mkdir(parents=True, exist_ok=True)
        if self.experiments_dir.is_symlink():
            raise FreezeError(f"experiments directory must not be a symlink: {self.experiments_dir}")
        if self.experiments_dir.exists() and not self.experiments_dir.is_dir():
            raise FreezeError(f"experiments path is not a directory: {self.experiments_dir}")
        self.experiments_dir.mkdir(parents=True, exist_ok=True)
        if self.audit_path.is_symlink():
            raise FreezeError(f"audit.jsonl must not be a symlink: {self.audit_path}")
        if self.audit_path.exists() and not self.audit_path.is_file():
            raise FreezeError(f"audit.jsonl is not a regular file: {self.audit_path}")
        created_at = dt.datetime.now(UTC).isoformat(timespec="microseconds")
        if experiment_id is None:
            stamp = dt.datetime.now(CST).strftime("%Y%m%dT%H%M%S")
            experiment_id = f"exp-{stamp}-{uuid.uuid4().hex[:8]}"
        _validate_experiment_id(experiment_id)
        experiment_dir = self.experiments_dir / experiment_id
        if experiment_dir.exists() or experiment_dir.is_symlink():
            raise FreezeImmutabilityError(f"refusing to overwrite existing experiment snapshot: {experiment_id}")
        temporary = self.experiments_dir / f".{experiment_id}.tmp-{uuid.uuid4().hex}"
        try:
            os.mkdir(temporary)
        except FileExistsError as exc:
            raise FreezeImmutabilityError(
                f"refusing to overwrite existing experiment snapshot: {experiment_id}"
            ) from exc
        try:
            cutoff = normalize_as_of(as_of)
            if as_of is not None and cutoff is None:
                raise FreezeError("as_of must not be blank")
            metadata: dict[str, Any] = {
                "format": EXPERIMENT_FORMAT,
                "schema_version": EXPERIMENT_SCHEMA_VERSION,
                "experiment_id": experiment_id,
                "name": name,
                "created_at": created_at,
                "status": status,
                "dataset_id": dataset_handle.manifest["dataset_id"],
                "dataset_content_sha256": dataset_handle.manifest["content_sha256"],
                "dataset_manifest_sha256": dataset_handle.manifest_sha256,
                "dataset_path": str(dataset_handle.path),
                "input_hashes": {
                    table: info["sha256"] for table, info in sorted(dataset_handle.manifest["tables"].items())
                },
                "command": list(command) if not isinstance(command, str) else [command],
                "parameters": dict(parameters),
                "code_version": dict(code_version),
                "as_of": cutoff.isoformat() if cutoff is not None else None,
                "error": error,
                "results": None,
                "results_rows": 0,
                "artifacts": {},
            }
            if results is not None:
                rows = [dict(row) for row in results]
                for row in rows:
                    record_type = row.get("record_type")
                    if isinstance(record_type, str) and record_type in {"fill", "return"} and not row.get("visible_at"):
                        raise FreezeError("fill/return result rows require visible_at")
                arrow_table = pa.Table.from_pylist(rows)
                results_path = temporary / "results.parquet"
                pq.write_table(arrow_table, results_path, compression="zstd")
                metadata["results"] = {
                    "file": "results.parquet",
                    "rows": arrow_table.num_rows,
                    "bytes": results_path.stat().st_size,
                    "sha256": sha256_file(results_path),
                }
                metadata["results_rows"] = arrow_table.num_rows
            if artifacts:
                artifacts_dir = temporary / "artifacts"
                artifacts_dir.mkdir()
                for name_key, source_path in sorted(artifacts.items()):
                    safe_name = Path(name_key).name
                    if not safe_name or safe_name != name_key or safe_name in {".", ".."}:
                        raise FreezeError(f"invalid artifact name: {name_key!r}")
                    source = Path(source_path)
                    destination = artifacts_dir / safe_name
                    _copy_regular_file_no_follow(source, destination)
                    metadata["artifacts"][safe_name] = {
                        "file": f"artifacts/{safe_name}",
                        "bytes": destination.stat().st_size,
                        "sha256": sha256_file(destination),
                    }
            metadata["reproduce"] = {
                "dataset_id": metadata["dataset_id"],
                "dataset_manifest_sha256": metadata["dataset_manifest_sha256"],
                "command": metadata["command"],
                "parameters": metadata["parameters"],
                "code_version": metadata["code_version"],
            }
            experiment_bytes = (json.dumps(metadata, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode(
                "utf-8"
            )
            experiment_json = temporary / "experiment.json"
            experiment_json.write_bytes(experiment_bytes)
            for item in sorted(temporary.rglob("*"), key=lambda item: len(item.parts), reverse=True):
                if item.is_file():
                    os.chmod(item, 0o444)
            for item in sorted(temporary.rglob("*"), key=lambda item: len(item.parts), reverse=True):
                if item.is_dir():
                    os.chmod(item, 0o555)
            os.chmod(temporary, 0o555)
            if experiment_dir.exists() or experiment_dir.is_symlink():
                raise FreezeImmutabilityError(f"refusing to overwrite existing experiment snapshot: {experiment_id}")
            os.rename(temporary, experiment_dir)
        except Exception:
            _cleanup_tree(temporary)
            raise
        record_sha = sha256_bytes(experiment_bytes)
        audit_entry = {
            "experiment_id": experiment_id,
            "created_at": created_at,
            "status": status,
            "dataset_id": metadata["dataset_id"],
            "dataset_manifest_sha256": metadata["dataset_manifest_sha256"],
            "error": error,
            "record_sha256": record_sha,
        }
        audit_line = (json.dumps(audit_entry, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(self.audit_path, flags, 0o644)
        except OSError as exc:
            raise FreezeError(f"cannot append audit.jsonl safely: {exc}") from exc
        try:
            info = os.fstat(descriptor)
            if not (info.st_mode & 0o170000) == 0o100000:
                raise FreezeError(f"audit.jsonl is not a regular file: {self.audit_path}")
            offset = 0
            while offset < len(audit_line):
                offset += os.write(descriptor, audit_line[offset:])
            os.fsync(descriptor)
            os.fchmod(descriptor, 0o644)
        finally:
            os.close(descriptor)
        returned = dict(metadata)
        returned["path"] = str(experiment_dir)
        returned["record_sha256"] = record_sha
        return returned

    def _audit_entries(self) -> list[dict[str, Any]]:
        if self.root.is_symlink():
            raise FreezeError(f"experiment root must not be a symlink: {self.root}")
        if self.audit_path.is_symlink():
            raise FreezeError(f"audit.jsonl must not be a symlink: {self.audit_path}")
        if not self.audit_path.exists():
            return []
        if not self.audit_path.is_file():
            raise FreezeError(f"audit.jsonl is not a regular file: {self.audit_path}")
        entries: list[dict[str, Any]] = []
        try:
            audit_text = self.audit_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise FreezeError(f"audit.jsonl is unreadable: {exc}") from exc
        for line_number, line in enumerate(audit_text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                entry = _strict_json_loads(line)
            except Exception as exc:
                raise FreezeError(f"invalid audit.jsonl JSON on line {line_number}: {exc}") from exc
            if not isinstance(entry, dict):
                raise FreezeError(f"invalid audit.jsonl entry on line {line_number}: not an object")
            experiment_id = entry.get("experiment_id")
            try:
                _validate_experiment_id(experiment_id)  # type: ignore[arg-type]
            except FreezeError as exc:
                raise FreezeError(f"invalid audit.jsonl experiment_id on line {line_number}") from exc
            audit_status = entry.get("status")
            if not isinstance(audit_status, str) or audit_status not in {"succeeded", "failed"}:
                raise FreezeError(f"invalid audit.jsonl status on line {line_number}")
            if not _is_iso_timestamp(entry.get("created_at")):
                raise FreezeError(f"invalid audit.jsonl created_at on line {line_number}")
            if not isinstance(entry.get("dataset_id"), str) or not entry["dataset_id"]:
                raise FreezeError(f"invalid audit.jsonl dataset_id on line {line_number}")
            if not _is_digest(entry.get("dataset_manifest_sha256")) or not _is_digest(entry.get("record_sha256")):
                raise FreezeError(f"invalid audit.jsonl digest on line {line_number}")
            error = entry.get("error")
            if error is not None and not isinstance(error, str):
                raise FreezeError(f"invalid audit.jsonl error on line {line_number}")
            entries.append(entry)
        return entries

    def _load_metadata(self, experiment_id: str) -> dict[str, Any]:
        _validate_experiment_id(experiment_id)
        experiment_dir = self.experiments_dir / experiment_id
        if self.experiments_dir.is_symlink() or experiment_dir.is_symlink():
            raise FreezeError(f"experiment directory must not be a symlink: {experiment_id}")
        path = experiment_dir / "experiment.json"
        if path.is_symlink() or not path.is_file():
            raise FreezeError(f"experiment metadata missing or symlinked: {experiment_id}")
        try:
            metadata = _strict_json_loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise FreezeError(f"invalid experiment metadata JSON: {exc}") from exc
        if not isinstance(metadata, dict):
            raise FreezeError(f"invalid experiment metadata: {experiment_id}")
        metadata = dict(metadata)
        metadata["path"] = str(experiment_dir)
        return metadata

    def list_experiments(self) -> list[dict[str, Any]]:
        return [self._load_metadata(entry["experiment_id"]) for entry in self._audit_entries()]

    def list_failures(self) -> list[dict[str, Any]]:
        return [item for item in self.list_experiments() if item.get("status") == "failed"]

    def verify_experiment(self, experiment_id: str) -> dict[str, Any]:
        errors: list[dict[str, Any]] = []
        try:
            _validate_experiment_id(experiment_id)
        except FreezeError as exc:
            errors.append(_error("invalid_experiment_id", str(exc)))
            return {
                "ok": False,
                "errors": errors,
                "experiment_id": experiment_id,
                "path": None,
            }
        if self.root.is_symlink():
            errors.append(_error("experiment_root_symlink", f"experiment root is a symlink: {self.root}"))
            return {"ok": False, "errors": errors, "experiment_id": experiment_id, "path": None}
        if self.experiments_dir.is_symlink():
            errors.append(
                _error("experiments_directory_symlink", f"experiments directory is a symlink: {self.experiments_dir}")
            )
            return {"ok": False, "errors": errors, "experiment_id": experiment_id, "path": None}
        experiment_dir = self.experiments_dir / experiment_id
        if experiment_dir.is_symlink():
            errors.append(
                _error(
                    "experiment_directory_symlink",
                    f"experiment directory is a symlink: {experiment_id}",
                )
            )
            return {
                "ok": False,
                "errors": errors,
                "experiment_id": experiment_id,
                "path": str(experiment_dir),
            }
        experiment_json = experiment_dir / "experiment.json"
        metadata: dict[str, Any] | None = None
        expected_files: set[str] = set()
        if experiment_json.is_symlink():
            errors.append(_error("experiment_file_symlink", "experiment.json must not be a symlink"))
        elif not experiment_json.is_file():
            errors.append(_error("experiment_missing", f"experiment snapshot not found: {experiment_id}"))
        else:
            expected_files.add("experiment.json")
            raw = experiment_json.read_bytes()
            actual_sha = sha256_bytes(raw)
            try:
                parsed = _strict_json_loads(raw)
                if not isinstance(parsed, dict):
                    raise ValueError("metadata root is not an object")
                metadata = parsed
            except Exception as exc:
                errors.append(_error("experiment_invalid", f"experiment.json is invalid: {exc}"))
            try:
                audit_entries = self._audit_entries()
            except Exception as exc:
                errors.append(_error("audit_invalid", f"audit.jsonl is unreadable: {exc}"))
                audit_entries = []
            audit_matches = [
                entry
                for entry in audit_entries
                if isinstance(entry, dict) and entry.get("experiment_id") == experiment_id
            ]
            if not audit_matches:
                errors.append(_error("experiment_not_in_audit", "experiment is missing from audit.jsonl"))
            elif len(audit_matches) > 1:
                errors.append(
                    _error(
                        "experiment_duplicate_audit",
                        "experiment has multiple audit.jsonl records",
                        {"count": len(audit_matches)},
                    )
                )
            if audit_matches and audit_matches[-1].get("record_sha256") != actual_sha:
                errors.append(
                    _error(
                        "experiment_manifest_hash_mismatch",
                        "experiment.json does not match audit record digest",
                        {"recorded": audit_matches[-1].get("record_sha256"), "actual": actual_sha},
                    )
                )
            if metadata is not None and audit_matches:
                audit_entry = audit_matches[-1]
                if metadata.get("format") != EXPERIMENT_FORMAT:
                    errors.append(_error("experiment_invalid", "unexpected experiment format"))
                if metadata.get("schema_version") != EXPERIMENT_SCHEMA_VERSION:
                    errors.append(_error("experiment_invalid", "unexpected experiment schema_version"))
                if metadata.get("experiment_id") != experiment_id:
                    errors.append(_error("experiment_invalid", "experiment_id does not match snapshot directory"))
                metadata_status = metadata.get("status")
                if not isinstance(metadata_status, str) or metadata_status not in {"succeeded", "failed"}:
                    errors.append(_error("experiment_invalid", "experiment status is invalid"))
                if not _is_iso_timestamp(metadata.get("created_at")):
                    errors.append(_error("experiment_invalid", "experiment created_at is invalid"))
                if metadata_status == "failed" and not metadata.get("error"):
                    errors.append(_error("experiment_invalid", "failed experiment lacks error message"))
                for key in ("status", "dataset_id", "dataset_manifest_sha256", "error", "created_at"):
                    if audit_entry.get(key) != metadata.get(key):
                        errors.append(
                            _error(
                                "experiment_audit_metadata_mismatch",
                                f"audit metadata does not match experiment.json field: {key}",
                                {"audit": audit_entry.get(key), "metadata": metadata.get(key)},
                            )
                        )
        if metadata is not None:
            artifacts = metadata.get("artifacts") or {}
            if not isinstance(artifacts, Mapping):
                errors.append(_error("experiment_invalid", "artifacts metadata must be an object"))
                artifacts = {}
            for key, info in artifacts.items():
                if not isinstance(info, Mapping):
                    errors.append(_error("experiment_invalid", f"artifact metadata is invalid: {key}"))
                    continue
                relative = info.get("file")
                if relative is None and isinstance(key, str):
                    relative = f"artifacts/{key}"
                target = _safe_snapshot_path(experiment_dir, relative)
                if target is None:
                    errors.append(
                        _error(
                            "experiment_artifact_path_invalid",
                            f"artifact path escapes snapshot directory: {relative!r}",
                        )
                    )
                    continue
                expected_files.add(str(target.relative_to(experiment_dir)))
                if target.is_symlink() or not target.is_file():
                    errors.append(_error("experiment_file_missing", f"artifact missing: {relative}"))
                    continue
                actual = sha256_file(target)
                if actual != info.get("sha256") or target.stat().st_size != info.get("bytes"):
                    errors.append(
                        _error(
                            "experiment_file_hash_mismatch",
                            f"artifact hash or size mismatch: {relative}",
                            {"recorded": info.get("sha256"), "actual": actual},
                        )
                    )
            results_info = metadata.get("results")
            if results_info:
                if not isinstance(results_info, Mapping):
                    errors.append(_error("experiment_invalid", "results metadata must be an object"))
                else:
                    relative = results_info.get("file") or "results.parquet"
                    target = _safe_snapshot_path(experiment_dir, relative)
                    if target is None:
                        errors.append(
                            _error(
                                "experiment_artifact_path_invalid",
                                f"results path escapes snapshot directory: {relative!r}",
                            )
                        )
                    else:
                        expected_files.add(str(target.relative_to(experiment_dir)))
                        if target.is_symlink() or not target.is_file():
                            errors.append(_error("experiment_file_missing", "results.parquet is missing"))
                        else:
                            actual = sha256_file(target)
                            if actual != results_info.get("sha256") or target.stat().st_size != results_info.get(
                                "bytes"
                            ):
                                errors.append(
                                    _error(
                                        "experiment_file_hash_mismatch",
                                        "results.parquet hash or size mismatch",
                                        {"recorded": results_info.get("sha256"), "actual": actual},
                                    )
                                )
            expected_dirs: set[str] = set()
            for relative in expected_files:
                parent = Path(relative).parent
                while str(parent) not in {"", "."}:
                    expected_dirs.add(str(parent))
                    parent = parent.parent
            if experiment_dir.is_dir():
                for path in sorted(experiment_dir.rglob("*")):
                    relative = str(path.relative_to(experiment_dir))
                    if path.is_dir() and not path.is_symlink():
                        if relative not in expected_dirs:
                            errors.append(
                                _error(
                                    "experiment_unexpected_file",
                                    f"unexpected directory in experiment snapshot: {relative}",
                                )
                            )
                        continue
                    if relative not in expected_files:
                        errors.append(
                            _error(
                                "experiment_unexpected_file",
                                f"unexpected file in experiment snapshot: {relative}",
                            )
                        )
        return {
            "ok": not errors,
            "errors": errors,
            "experiment_id": experiment_id,
            "path": str(experiment_dir),
        }
