"""Read-only verification and access for frozen research datasets."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import re
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .errors import FreezeIntegrityError, Issue
from .manifest import content_hash, sha256_bytes
from .schema import (
    FORMAT_VERSION,
    LEGACY_SCHEMA_VERSION,
    LEGACY_TABLE_SCHEMAS,
    SCHEMA_VERSION,
    TABLE_ORDER,
    TABLE_SCHEMAS,
    field_definitions,
    normalize_as_of,
)
from .source import sha256_file

_FORBIDDEN_SQL = re.compile(
    r"^\s*(copy|attach|detach|export|import|install|load|"
    r"drop\s+view|alter\s+view|create\s+(?:or\s+replace\s+)?(?:temp(?:orary)?\s+)?view)\b",
    re.IGNORECASE,
)


def _error(code: str, message: str, table: str = "dataset", details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "code": code,
        "severity": "error",
        "table": table,
        "message": message,
        "details": details or {},
    }


def _path_escapes(root: Path, relative: str) -> bool:
    try:
        (root / relative).resolve().relative_to(root.resolve())
    except (ValueError, OSError):
        return True
    return False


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
            parsed = json.loads(manifest_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            errors.append(_error("manifest_invalid", f"manifest.json is not valid JSON: {exc}"))
        else:
            if not isinstance(parsed, dict):
                errors.append(
                    _error(
                        "manifest_invalid",
                        "manifest.json must be a JSON object",
                        details={"actual_type": type(parsed).__name__},
                    )
                )
            else:
                manifest = parsed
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
        if manifest.get("format") != FORMAT_VERSION:
            errors.append(
                _error(
                    "manifest_format_mismatch",
                    f"manifest format must be {FORMAT_VERSION}",
                    details={"recorded": manifest.get("format")},
                )
            )
        version = manifest.get("schema_version")
        schemas = LEGACY_TABLE_SCHEMAS if version == LEGACY_SCHEMA_VERSION else TABLE_SCHEMAS
        if version not in (LEGACY_SCHEMA_VERSION, SCHEMA_VERSION):
            errors.append(
                _error(
                    "manifest_schema_version_mismatch",
                    f"manifest schema_version must be {LEGACY_SCHEMA_VERSION} or {SCHEMA_VERSION}",
                    details={"recorded": manifest.get("schema_version")},
                )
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
            expected_defs = field_definitions(schemas)
            defined_defs = manifest.get("field_definitions")
            if not isinstance(defined_defs, dict):
                errors.append(
                    _error(
                        "manifest_field_definitions_invalid",
                        "field_definitions must be an object keyed by table name",
                        details={"actual_type": type(defined_defs).__name__},
                    )
                )
            else:
                missing_defs = [name for name in TABLE_ORDER if name not in defined_defs]
                if missing_defs:
                    errors.append(
                        _error(
                            "manifest_field_definitions_missing",
                            f"field definitions missing for tables: {', '.join(missing_defs)}",
                            details={"missing": missing_defs},
                        )
                    )
                extra_defs = sorted(set(defined_defs) - set(TABLE_ORDER))
                if extra_defs:
                    errors.append(
                        _error(
                            "manifest_field_definitions_unexpected",
                            f"unexpected field definitions for tables: {', '.join(extra_defs)}",
                            details={"unexpected": extra_defs},
                        )
                    )
                if defined_defs != expected_defs:
                    mismatched_tables = sorted(
                        name for name in TABLE_ORDER if defined_defs.get(name) != expected_defs.get(name)
                    )
                    errors.append(
                        _error(
                            "manifest_field_definitions_mismatch",
                            "field_definitions do not match the frozen schema definition",
                            details={"tables": mismatched_tables, "unexpected": extra_defs},
                        )
                    )
            tables_raw = manifest.get("tables")
            if not isinstance(tables_raw, dict):
                errors.append(
                    _error(
                        "manifest_invalid",
                        "manifest tables must be an object keyed by table name",
                        details={"actual_type": type(tables_raw).__name__},
                    )
                )
                tables: dict[str, Any] = {}
            else:
                tables = tables_raw
            unknown_tables = sorted(set(tables) - set(TABLE_ORDER))
            for name in unknown_tables:
                entry = tables.get(name)
                relative = entry.get("file") if isinstance(entry, dict) else None
                details: dict[str, Any] = {"table": name}
                if isinstance(relative, str) and _path_escapes(root, relative):
                    errors.append(
                        _error(
                            "invalid_table_path",
                            f"table path escapes dataset directory: {relative}",
                            name,
                            {"file": relative},
                        )
                    )
                errors.append(
                    _error(
                        "unknown_table_entry",
                        f"manifest contains an unexpected table entry: {name}",
                        name,
                        details,
                    )
                )
            for table_name in TABLE_ORDER:
                entry = tables.get(table_name)
                if not isinstance(entry, dict):
                    errors.append(_error("missing_table_entry", f"manifest has no entry for {table_name}", table_name))
                    continue
                relative_value = entry.get("file")
                if not isinstance(relative_value, str) or not relative_value:
                    errors.append(
                        _error(
                            "manifest_invalid",
                            f"table {table_name} has no valid file entry",
                            table_name,
                        )
                    )
                    continue
                relative = relative_value
                if _path_escapes(root, relative):
                    errors.append(
                        _error("invalid_table_path", f"table path escapes dataset directory: {relative}", table_name)
                    )
                    continue
                table_path = (root / relative).resolve()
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
                    expected_schema = schemas[table_name].arrow_schema()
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
                    expected_pk = list(schemas[table_name].primary_key)
                    if list(entry.get("primary_key") or []) != expected_pk:
                        errors.append(
                            _error(
                                "table_primary_key_mismatch",
                                f"table primary_key metadata mismatch for {table_name}",
                                table_name,
                                {"recorded": entry.get("primary_key"), "expected": expected_pk},
                            )
                        )
                except Exception as exc:
                    errors.append(
                        _error("table_unreadable", f"cannot read parquet table {table_name}: {exc}", table_name)
                    )
            allowed_files = {"manifest.json", "manifest.sha256"}
            for table_name in TABLE_ORDER:
                entry = tables.get(table_name)
                if isinstance(entry, dict) and isinstance(entry.get("file"), str):
                    allowed_files.add(entry["file"])
            for item in root.rglob("*"):
                if item.is_file() or item.is_symlink():
                    relative = item.relative_to(root).as_posix()
                    if relative not in allowed_files:
                        errors.append(
                            _error(
                                "unlisted_file",
                                f"unlisted file in frozen dataset: {relative}",
                                "dataset",
                                {"file": relative},
                            )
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

    def execute(self, *args: Any, **kwargs: Any) -> duckdb.DuckDBPyConnection:
        sql = args[0] if args else kwargs.get("sql") or kwargs.get("query")
        if isinstance(sql, str) and _FORBIDDEN_SQL.match(sql):
            permission_error = getattr(duckdb, "PermissionException", duckdb.Error)
            raise permission_error("frozen dataset connection is read-only")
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
        tables = manifest.get("tables")
        if not isinstance(tables, dict):
            tables = {}
        for name in TABLE_ORDER:
            entry = tables.get(name)
            if not isinstance(entry, dict):
                continue
            relative = str(entry.get("file") or "")
            if not relative or _path_escapes(self.path, relative):
                raise FreezeIntegrityError(
                    f"frozen table path is invalid for {name}: {relative}",
                    issues=[Issue("invalid_table_path", "error", name, f"invalid table path: {relative}")],
                )
            self.tables[name] = TableInfo(
                name=name,
                file=relative,
                path=(self.path / relative).resolve(),
                rows=int(entry["rows"]),
                sha256=str(entry["sha256"]),
                bytes=int(entry["bytes"]),
                primary_key=tuple(entry.get("primary_key") or ()),
            )
        self._table_cache: dict[str, pa.Table] = {}

    def verify(self) -> dict[str, Any]:
        return verify_frozen_dataset(self.path)

    def _verified_table(self, name: str) -> pa.Table:
        cached = self._table_cache.get(name)
        if cached is not None:
            return cached
        info = self.tables[name]
        if not info.path.is_file():
            raise FreezeIntegrityError(
                f"frozen table file disappeared: {name}",
                issues=[Issue("missing_table_file", "error", name, f"missing table file: {info.file}")],
            )
        actual_bytes = info.path.stat().st_size
        actual_sha = sha256_file(info.path)
        if actual_bytes != info.bytes or actual_sha != info.sha256:
            raise FreezeIntegrityError(
                f"frozen table content changed after verification: {name}",
                issues=[
                    Issue(
                        "table_hash_mismatch",
                        "error",
                        name,
                        f"table hash or size mismatch for {name}",
                        {"expected": info.sha256, "actual": actual_sha, "bytes": actual_bytes},
                    )
                ],
            )
        try:
            table = pq.read_table(info.path)
        except Exception as exc:
            raise FreezeIntegrityError(
                f"cannot read frozen table {name}: {exc}",
                issues=[Issue("table_unreadable", "error", name, str(exc))],
            ) from exc
        self._table_cache[name] = table
        return table

    @staticmethod
    def _filter_as_of(table: pa.Table, cutoff: dt.datetime | None) -> pa.Table:
        if cutoff is None or "visible_at" not in table.column_names:
            return table
        field = "effective_visible_at" if "effective_visible_at" in table.column_names else "visible_at"
        timestamp_type = table.schema.field(field).type
        mask = pc.less_equal(table[field], pa.scalar(cutoff, type=timestamp_type))
        return table.filter(mask)

    def read_table(self, name: str, *, as_of: Any = None) -> pa.Table:
        if name not in TABLE_ORDER or name not in self.tables:
            raise KeyError(f"unknown frozen table: {name}")
        cutoff = normalize_as_of(as_of)
        return self._filter_as_of(self._verified_table(name), cutoff)

    def connect(self, *, as_of: Any = None) -> _ConnectionProxy:
        """Return an in-memory DuckDB connection exposing frozen tables as read-only views."""

        cutoff = normalize_as_of(as_of)
        connection = duckdb.connect(
            ":memory:",
            config={
                "enable_external_access": False,
                "autoinstall_known_extensions": False,
                "autoload_known_extensions": False,
            },
        )
        try:
            for name in TABLE_ORDER:
                if name not in self.tables:
                    continue
                table = self._filter_as_of(self._verified_table(name), cutoff)
                source_name = f"__frozen_source_{name}"
                connection.register(source_name, table)
                connection.execute(f'CREATE VIEW "{name}" AS SELECT * FROM "{source_name}"')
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
    if not isinstance(manifest, dict) or manifest_sha is None:
        raise FreezeIntegrityError(
            "manifest.json must be a JSON object",
            issues=[Issue("manifest_invalid", "error", "dataset", "manifest.json must be a JSON object")],
        )
    return FrozenDataset(root, manifest, manifest_sha)
