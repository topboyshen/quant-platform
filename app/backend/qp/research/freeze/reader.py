"""Read-only verification and access for frozen research datasets."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .errors import FreezeIntegrityError, Issue
from .manifest import content_hash, sha256_bytes
from .schema import TABLE_ORDER, TABLE_SCHEMAS, normalize_as_of
from .source import sha256_file


def _error(code: str, message: str, table: str = "dataset", details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "code": code,
        "severity": "error",
        "table": table,
        "message": message,
        "details": details or {},
    }


def verify_frozen_dataset(path: Path) -> dict[str, Any]:
    """Verify manifest digest, metadata, table hashes, sizes, schemas and row counts."""

    root = Path(path)
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    manifest_sha: str | None = None
    manifest: dict[str, Any] | None = None
    if not root.is_dir():
        errors.append(_error("dataset_not_found", f"frozen dataset directory does not exist: {root}"))
        return {
            "ok": False,
            "errors": errors,
            "warnings": warnings,
            "manifest_sha256": None,
            "dataset_path": str(root),
            "manifest": None,
        }
    manifest_path = root / "manifest.json"
    sidecar_path = root / "manifest.sha256"
    if not manifest_path.is_file():
        errors.append(_error("manifest_missing", "manifest.json does not exist"))
    else:
        manifest_bytes = manifest_path.read_bytes()
        manifest_sha = sha256_bytes(manifest_bytes)
        try:
            manifest = json.loads(manifest_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            errors.append(_error("manifest_invalid", f"manifest.json is not valid JSON: {exc}"))
        if not sidecar_path.is_file():
            errors.append(_error("manifest_sha256_missing", "manifest.sha256 does not exist"))
        else:
            sidecar = sidecar_path.read_text(encoding="utf-8").strip().split()
            recorded = sidecar[0] if sidecar else ""
            if recorded != manifest_sha:
                errors.append(
                    _error(
                        "manifest_hash_mismatch",
                        "manifest.json does not match manifest.sha256",
                        details={"recorded": recorded, "actual": manifest_sha},
                    )
                )

    if isinstance(manifest, dict):
        required_keys = (
            "format",
            "schema_version",
            "dataset_id",
            "content_sha256",
            "parameters",
            "price_basis",
            "visibility_policy",
            "field_definitions",
            "tables",
            "checks",
            "source",
        )
        missing_keys = [key for key in required_keys if key not in manifest]
        if missing_keys:
            errors.append(
                _error(
                    "manifest_incomplete",
                    f"manifest.json is missing required keys: {', '.join(missing_keys)}",
                    details={"missing": missing_keys},
                )
            )
        else:
            try:
                computed_content = content_hash(manifest)
            except Exception as exc:
                errors.append(_error("manifest_invalid", f"cannot compute content hash: {exc}"))
            else:
                if computed_content != manifest.get("content_sha256"):
                    errors.append(
                        _error(
                            "content_hash_mismatch",
                            "manifest content_sha256 does not match frozen tables and policies",
                            details={"recorded": manifest.get("content_sha256"), "actual": computed_content},
                        )
                    )
            defined_tables = set(manifest.get("field_definitions", {}))
            missing_defs = [name for name in TABLE_ORDER if name not in defined_tables]
            if missing_defs:
                errors.append(
                    _error(
                        "manifest_field_definitions_missing",
                        f"field definitions missing for tables: {', '.join(missing_defs)}",
                        details={"missing": missing_defs},
                    )
                )
            tables = manifest.get("tables") or {}
            for table_name in TABLE_ORDER:
                entry = tables.get(table_name)
                if not isinstance(entry, dict):
                    errors.append(_error("missing_table_entry", f"manifest has no entry for {table_name}", table_name))
                    continue
                relative = str(entry.get("file") or "")
                table_path = (root / relative).resolve()
                try:
                    table_path.relative_to(root.resolve())
                except ValueError:
                    errors.append(
                        _error("invalid_table_path", f"table path escapes dataset directory: {relative}", table_name)
                    )
                    continue
                if not table_path.is_file():
                    errors.append(_error("missing_table_file", f"table file is missing: {relative}", table_name))
                    continue
                actual_bytes = table_path.stat().st_size
                if actual_bytes != entry.get("bytes"):
                    errors.append(
                        _error(
                            "table_size_mismatch",
                            f"table byte size mismatch for {table_name}",
                            table_name,
                            {"recorded": entry.get("bytes"), "actual": actual_bytes},
                        )
                    )
                actual_sha = sha256_file(table_path)
                if actual_sha != entry.get("sha256"):
                    errors.append(
                        _error(
                            "table_hash_mismatch",
                            f"table SHA-256 mismatch for {table_name}",
                            table_name,
                            {"recorded": entry.get("sha256"), "actual": actual_sha},
                        )
                    )
                try:
                    parquet_file = pq.ParquetFile(table_path)
                    schema = parquet_file.schema_arrow
                    expected_schema = TABLE_SCHEMAS[table_name].arrow_schema()
                    if schema.names != expected_schema.names or any(
                        schema.field(name).type != expected_schema.field(name).type for name in expected_schema.names
                    ):
                        errors.append(
                            _error(
                                "table_schema_mismatch",
                                f"table schema mismatch for {table_name}",
                                table_name,
                                {"actual": str(schema), "expected": str(expected_schema)},
                            )
                        )
                    actual_rows = parquet_file.metadata.num_rows
                    if actual_rows != entry.get("rows"):
                        errors.append(
                            _error(
                                "table_row_count_mismatch",
                                f"table row count mismatch for {table_name}",
                                table_name,
                                {"recorded": entry.get("rows"), "actual": actual_rows},
                            )
                        )
                except Exception as exc:
                    errors.append(
                        _error("table_unreadable", f"cannot read parquet table {table_name}: {exc}", table_name)
                    )
        # Warn about unlisted files (excluding manifest artifacts).
        allowed_files = {"manifest.json", "manifest.sha256"}
        for entry in (manifest.get("tables") or {}).values():
            if isinstance(entry, dict) and entry.get("file"):
                allowed_files.add(str(entry["file"]))
        for item in root.rglob("*"):
            if item.is_file():
                relative = item.relative_to(root).as_posix()
                if relative not in allowed_files:
                    warnings.append(
                        {
                            "code": "unlisted_file",
                            "severity": "warning",
                            "table": "dataset",
                            "message": f"unlisted file in frozen dataset: {relative}",
                            "details": {"file": relative},
                        }
                    )

    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "manifest_sha256": manifest_sha,
        "dataset_path": str(root),
        "manifest": manifest,
    }


@dataclasses.dataclass(frozen=True)
class TableInfo:
    name: str
    file: str
    path: Path
    rows: int
    sha256: str
    bytes: int
    primary_key: tuple[str, ...]


class _ConnectionProxy:
    def __init__(self, connection: duckdb.DuckDBPyConnection) -> None:
        self._connection = connection

    def execute(self, *args, **kwargs):
        return self._connection.execute(*args, **kwargs)

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> _ConnectionProxy:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._connection, name)


class FrozenDataset:
    """Read-only handle to a verified frozen dataset."""

    def __init__(self, path: Path, manifest: dict[str, Any], manifest_sha256: str) -> None:
        self.path = Path(path)
        self.manifest = manifest
        self.manifest_sha256 = manifest_sha256
        self.tables: dict[str, TableInfo] = {}
        for name, entry in manifest["tables"].items():
            self.tables[name] = TableInfo(
                name=name,
                file=str(entry["file"]),
                path=self.path / str(entry["file"]),
                rows=int(entry["rows"]),
                sha256=str(entry["sha256"]),
                bytes=int(entry["bytes"]),
                primary_key=tuple(entry.get("primary_key") or ()),
            )

    def verify(self) -> dict[str, Any]:
        return verify_frozen_dataset(self.path)

    def read_table(self, name: str, *, as_of: Any = None) -> pa.Table:
        if name not in self.tables:
            raise KeyError(f"unknown frozen table: {name}")
        table = pq.read_table(self.tables[name].path)
        cutoff = normalize_as_of(as_of)
        if cutoff is not None and "visible_at" in table.column_names:
            timestamp_type = table.schema.field("visible_at").type
            mask = pc.less_equal(table["visible_at"], pa.scalar(cutoff, type=timestamp_type))
            table = table.filter(mask)
        return table

    def connect(self, *, as_of: Any = None) -> _ConnectionProxy:
        """Return an in-memory DuckDB connection exposing frozen tables as views."""

        cutoff = normalize_as_of(as_of)
        connection = duckdb.connect(":memory:")
        try:
            for name, info in self.tables.items():
                path_literal = str(info.path.resolve()).replace("'", "''")
                has_visible = "visible_at" in self.manifest["field_definitions"][name]["columns"]
                sql = f"CREATE VIEW \"{name}\" AS SELECT * FROM read_parquet('{path_literal}')"
                if cutoff is not None and has_visible:
                    stamp = cutoff.astimezone(dt.UTC).strftime("%Y-%m-%d %H:%M:%S.%f+00:00")
                    sql += f" WHERE visible_at <= CAST('{stamp}' AS TIMESTAMPTZ)"
                connection.execute(sql)
        except Exception:
            connection.close()
            raise
        return _ConnectionProxy(connection)


def open_frozen_dataset(path: Path, *, verify: bool = True) -> FrozenDataset:
    root = Path(path)
    if verify:
        report = verify_frozen_dataset(root)
        if not report["ok"]:
            issues = [
                Issue(
                    str(item.get("code") or "verification_failed"),
                    "error",
                    str(item.get("table") or "dataset"),
                    str(item.get("message") or "frozen dataset verification failed"),
                    dict(item.get("details") or {}),
                )
                for item in report["errors"]
            ]
            raise FreezeIntegrityError(
                "frozen dataset verification failed: " + ", ".join(issue.code for issue in issues[:5]),
                issues=issues,
            )
        manifest = report["manifest"]
        manifest_sha = report["manifest_sha256"]
    else:
        manifest_bytes = (root / "manifest.json").read_bytes()
        manifest = json.loads(manifest_bytes.decode("utf-8"))
        manifest_sha = sha256_bytes(manifest_bytes)
    assert isinstance(manifest, dict) and manifest_sha is not None
    return FrozenDataset(root, manifest, manifest_sha)
