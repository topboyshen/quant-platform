"""Build immutable, versioned research freeze bundles."""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from .checks import validate_rows
from .errors import FreezeError, FreezeImmutabilityError, FreezeIntegrityError
from .manifest import content_hash, sha256_bytes
from .reader import open_frozen_dataset
from .schema import (
    CST,
    EVENT_SET_DESCRIPTIONS,
    FORMAT_VERSION,
    PRICE_BASIS,
    SCHEMA_VERSION,
    TABLE_ORDER,
    TABLE_SCHEMAS,
    VISIBILITY_POLICY,
    field_definitions,
)
from .source import read_source, sha256_file


def _sort_key(row: dict[str, Any], primary_key: tuple[str, ...]) -> tuple[Any, ...]:
    values: list[Any] = []
    for field in primary_key:
        value = row.get(field)
        if value is None:
            values.append((1, ""))
        elif hasattr(value, "isoformat"):
            values.append((0, value.isoformat()))
        else:
            values.append((0, str(value)))
    return tuple(values)


def _table_to_arrow(table_name: str, rows: list[dict[str, Any]]) -> pa.Table:
    schema = TABLE_SCHEMAS[table_name]
    ordered = sorted(rows, key=lambda row: _sort_key(row, schema.primary_key))
    arrays = [pa.array([row.get(column.name) for row in ordered], type=column.arrow_type) for column in schema.columns]
    return pa.Table.from_arrays(arrays, schema=schema.arrow_schema())


def _make_files_readonly(root: Path) -> None:
    for item in sorted(root.rglob("*"), key=lambda path: len(path.parts), reverse=True):
        if item.is_file():
            os.chmod(item, 0o444)
    for item in sorted(root.rglob("*"), key=lambda path: len(path.parts), reverse=True):
        if item.is_dir():
            os.chmod(item, 0o755)
    os.chmod(root, 0o755)


def _cleanup(path: Path) -> None:
    if not path.exists():
        return
    for item in [path, *path.rglob("*")]:
        try:
            os.chmod(item, 0o755 if item.is_dir() else 0o644)
        except OSError:
            pass
    shutil.rmtree(path, ignore_errors=True)


def build_frozen_dataset(
    *,
    snapshot: Path,
    weekly_events: Path | None = None,
    daily_events: Path | None = None,
    calendar_file: Path | None = None,
    out_dir: Path,
    research_start: dt.date = dt.date(2020, 1, 2),
    research_end: dt.date = dt.date(2026, 11, 13),
    dataset_name: str = "research",
    code_version: dict[str, Any] | None = None,
    created_at: str | None = None,
) -> Any:
    """Read approved sources, validate them and write an immutable freeze bundle.

    The destination directory must not exist: frozen bundles are never
    overwritten.  Raw data is read read-only and is not copied outside the
    approved research environment by this code.
    """

    if not isinstance(research_start, dt.date) or not isinstance(research_end, dt.date):
        raise FreezeError("research_start and research_end must be dates")
    if research_start > research_end:
        raise FreezeError("research_start must not be after research_end")
    out_dir = Path(out_dir)
    if out_dir.exists() or out_dir.is_symlink():
        raise FreezeImmutabilityError(f"refusing to overwrite existing frozen dataset: {out_dir}")

    bundle = read_source(
        snapshot=Path(snapshot),
        weekly_events=Path(weekly_events) if weekly_events is not None else None,
        daily_events=Path(daily_events) if daily_events is not None else None,
        calendar_file=Path(calendar_file) if calendar_file is not None else None,
        research_start=research_start,
        research_end=research_end,
    )
    validate_rows(bundle)
    errors = [issue for issue in bundle.issues if issue.severity == "error"]
    warnings = [issue for issue in bundle.issues if issue.severity != "error"]
    if errors:
        summary = "; ".join(f"{issue.code}: {issue.message}" for issue in errors[:5])
        raise FreezeIntegrityError(
            f"frozen dataset failed {len(errors)} integrity check(s): {summary}",
            issues=bundle.issues,
        )

    out_dir.parent.mkdir(parents=True, exist_ok=True)
    temporary = out_dir.parent / f".{out_dir.name}.tmp-{uuid.uuid4().hex}"
    temporary.mkdir(parents=True)
    try:
        tables_dir = temporary / "tables"
        tables_dir.mkdir()
        table_infos: dict[str, dict[str, Any]] = {}
        for table_name in TABLE_ORDER:
            schema = TABLE_SCHEMAS[table_name]
            arrow_table = _table_to_arrow(table_name, bundle.rows[table_name])
            table_path = tables_dir / f"{table_name}.parquet"
            pq.write_table(arrow_table, table_path, compression="zstd")
            relative = table_path.relative_to(temporary).as_posix()
            table_infos[table_name] = {
                "file": relative,
                "sha256": sha256_file(table_path),
                "bytes": table_path.stat().st_size,
                "rows": arrow_table.num_rows,
                "primary_key": list(schema.primary_key),
            }

        manifest: dict[str, Any] = {
            "format": FORMAT_VERSION,
            "schema_version": SCHEMA_VERSION,
            "created_at": created_at or dt.datetime.now(CST).isoformat(timespec="seconds"),
            "dataset_id": "",
            "content_sha256": "",
            "code_version": code_version or {"freeze_layer": f"qp-research-freeze/{SCHEMA_VERSION}"},
            "source": bundle.source,
            "parameters": {
                "research_window": {
                    "start": research_start.isoformat(),
                    "end": research_end.isoformat(),
                },
                "event_sets": sorted(bundle.source["event_sources"]),
                "dataset_name": dataset_name,
            },
            "event_sets": EVENT_SET_DESCRIPTIONS,
            "price_basis": PRICE_BASIS,
            "visibility_policy": VISIBILITY_POLICY,
            "field_definitions": field_definitions(),
            "tables": table_infos,
            "checks": {
                "passed": True,
                "errors": [],
                "warnings": [issue.to_dict() for issue in warnings],
            },
        }
        manifest["content_sha256"] = content_hash(manifest)
        manifest["dataset_id"] = f"{dataset_name}-{manifest['content_sha256'][:12]}"
        manifest_text = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        manifest_bytes = manifest_text.encode("utf-8")
        manifest_sha = sha256_bytes(manifest_bytes)
        (temporary / "manifest.json").write_bytes(manifest_bytes)
        (temporary / "manifest.sha256").write_text(f"{manifest_sha}  manifest.json\n", encoding="utf-8")
        _make_files_readonly(temporary)
        if out_dir.exists() or out_dir.is_symlink():
            raise FreezeImmutabilityError(f"refusing to overwrite existing frozen dataset: {out_dir}")
        os.rename(temporary, out_dir)
    except Exception:
        _cleanup(temporary)
        raise

    return open_frozen_dataset(out_dir)
