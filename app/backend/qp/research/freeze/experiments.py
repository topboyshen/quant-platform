"""Immutable experiment snapshots and append-only failure audit."""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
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
        if status not in {"succeeded", "failed"}:
            raise FreezeError(f"experiment status must be succeeded or failed, got {status!r}")
        if status == "failed" and not error:
            raise FreezeError("failed experiment snapshot requires an error message")
        if isinstance(dataset, (str, os.PathLike)):
            dataset_handle = open_frozen_dataset(Path(dataset))
        else:
            dataset_handle = dataset
        self.root.mkdir(parents=True, exist_ok=True)
        self.experiments_dir.mkdir(parents=True, exist_ok=True)
        created_at = dt.datetime.now(UTC).isoformat(timespec="microseconds")
        if experiment_id is None:
            stamp = dt.datetime.now(CST).strftime("%Y%m%dT%H%M%S")
            experiment_id = f"exp-{stamp}-{uuid.uuid4().hex[:8]}"
        if not experiment_id or "/" in experiment_id or "\\" in experiment_id or experiment_id in {".", ".."}:
            raise FreezeError(f"invalid experiment_id: {experiment_id!r}")
        experiment_dir = self.experiments_dir / experiment_id
        if experiment_dir.exists():
            raise FreezeImmutabilityError(f"refusing to overwrite existing experiment snapshot: {experiment_id}")
        try:
            os.mkdir(experiment_dir)
        except FileExistsError as exc:
            raise FreezeImmutabilityError(
                f"refusing to overwrite existing experiment snapshot: {experiment_id}"
            ) from exc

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
            "as_of": normalize_as_of(as_of).isoformat() if as_of is not None else None,
            "error": error,
            "results": None,
            "results_rows": 0,
            "artifacts": {},
        }
        if results is not None:
            rows = [dict(row) for row in results]
            arrow_table = pa.Table.from_pylist(rows)
            results_path = experiment_dir / "results.parquet"
            pq.write_table(arrow_table, results_path, compression="zstd")
            metadata["results"] = {
                "file": "results.parquet",
                "rows": arrow_table.num_rows,
                "bytes": results_path.stat().st_size,
                "sha256": sha256_file(results_path),
            }
            metadata["results_rows"] = arrow_table.num_rows
        if artifacts:
            artifacts_dir = experiment_dir / "artifacts"
            artifacts_dir.mkdir()
            for name_key, source_path in sorted(artifacts.items()):
                safe_name = Path(name_key).name
                if not safe_name or safe_name != name_key or safe_name in {".", ".."}:
                    raise FreezeError(f"invalid artifact name: {name_key!r}")
                source = Path(source_path)
                if not source.is_file():
                    raise FreezeError(f"artifact does not exist: {source}")
                destination = artifacts_dir / safe_name
                shutil.copyfile(source, destination)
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
        experiment_bytes = (json.dumps(metadata, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
        experiment_json = experiment_dir / "experiment.json"
        experiment_json.write_bytes(experiment_bytes)
        for item in experiment_dir.rglob("*"):
            if item.is_file():
                os.chmod(item, 0o444)
        os.chmod(experiment_dir, 0o755)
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
        with self.audit_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(audit_entry, ensure_ascii=False, sort_keys=True) + "\n")
        os.chmod(self.audit_path, 0o644)
        returned = dict(metadata)
        returned["path"] = str(experiment_dir)
        returned["record_sha256"] = record_sha
        return returned

    def _audit_entries(self) -> list[dict[str, Any]]:
        if not self.audit_path.is_file():
            return []
        entries = []
        for line in self.audit_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                entries.append(json.loads(line))
        return entries

    def _load_metadata(self, experiment_id: str) -> dict[str, Any]:
        path = self.experiments_dir / experiment_id / "experiment.json"
        metadata = json.loads(path.read_text(encoding="utf-8"))
        metadata = dict(metadata)
        metadata["path"] = str(self.experiments_dir / experiment_id)
        return metadata

    def list_experiments(self) -> list[dict[str, Any]]:
        return [self._load_metadata(entry["experiment_id"]) for entry in self._audit_entries()]

    def list_failures(self) -> list[dict[str, Any]]:
        return [item for item in self.list_experiments() if item.get("status") == "failed"]

    def verify_experiment(self, experiment_id: str) -> dict[str, Any]:
        errors: list[dict[str, Any]] = []
        experiment_dir = self.experiments_dir / experiment_id
        experiment_json = experiment_dir / "experiment.json"
        metadata: dict[str, Any] | None = None
        if not experiment_json.is_file():
            errors.append(_error("experiment_missing", f"experiment snapshot not found: {experiment_id}"))
        else:
            raw = experiment_json.read_bytes()
            actual_sha = sha256_bytes(raw)
            try:
                metadata = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                errors.append(_error("experiment_invalid", f"experiment.json is invalid: {exc}"))
            audit_matches = [entry for entry in self._audit_entries() if entry.get("experiment_id") == experiment_id]
            if not audit_matches:
                errors.append(_error("experiment_not_in_audit", "experiment is missing from audit.jsonl"))
            elif audit_matches[-1].get("record_sha256") != actual_sha:
                errors.append(
                    _error(
                        "experiment_manifest_hash_mismatch",
                        "experiment.json does not match audit record digest",
                        {"recorded": audit_matches[-1].get("record_sha256"), "actual": actual_sha},
                    )
                )
        if metadata is not None:
            for key, info in (metadata.get("artifacts") or {}).items():
                relative = str(info.get("file") or f"artifacts/{key}")
                target = experiment_dir / relative
                if not target.is_file():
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
                target = experiment_dir / str(results_info.get("file") or "results.parquet")
                if not target.is_file():
                    errors.append(_error("experiment_file_missing", "results.parquet is missing"))
                else:
                    actual = sha256_file(target)
                    if actual != results_info.get("sha256") or target.stat().st_size != results_info.get("bytes"):
                        errors.append(
                            _error(
                                "experiment_file_hash_mismatch",
                                "results.parquet hash or size mismatch",
                                {"recorded": results_info.get("sha256"), "actual": actual},
                            )
                        )
        return {
            "ok": not errors,
            "errors": errors,
            "experiment_id": experiment_id,
            "path": str(experiment_dir),
        }
