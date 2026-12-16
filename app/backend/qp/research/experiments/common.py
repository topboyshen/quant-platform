"""Shared validation, hashing and immutable file helpers for experiment management."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import string
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .errors import ExperimentError, ExperimentImmutableError, ExperimentInputError

PLAN_FORMAT = "qp-research-experiment-plan"
PLAN_SCHEMA_VERSION = "1.0"
REPRODUCTION_FORMAT = "qp-research-experiment-reproduction"
REPRODUCTION_SCHEMA_VERSION = "1.0"
REGISTRY_FORMAT = "qp-research-experiment-registry"
REGISTRY_SCHEMA_VERSION = "1.0"

PLACEHOLDERS = frozenset({"dataset", "output_dir", "plan_id", "experiment_id"})
RESERVED_ARTIFACTS = frozenset({"plan.json", "stdout.log", "stderr.log", "failure.json", "reproduction.json"})
_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def validate_identifier(value: Any, *, kind: str = "experiment") -> str:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ExperimentInputError(f"invalid {kind} identifier: {value!r}")
    return value


def validate_json_value(value: Any, *, path: str = "$") -> Any:
    """Return a plain JSON value, rejecting non-finite floats and unsupported types."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ExperimentInputError(f"non-finite number at {path}")
        return value
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str) or not key:
                raise ExperimentInputError(f"JSON object key at {path} must be a non-empty string")
            if any(ord(char) < 32 for char in key):
                raise ExperimentInputError(f"control character in JSON object key at {path}")
            result[key] = validate_json_value(item, path=f"{path}.{key}")
        return result
    if isinstance(value, (list, tuple)):
        return [validate_json_value(item, path=f"{path}[{index}]") for index, item in enumerate(value)]
    raise ExperimentInputError(f"unsupported JSON value at {path}: {type(value).__name__}")


def strict_json_dumps(value: Any, *, indent: int | None = None) -> str:
    return json.dumps(
        validate_json_value(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        indent=indent,
    )


def validate_code_version(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping) or not value:
        raise ExperimentInputError("code_version must be a non-empty mapping")
    normalized = validate_json_value(dict(value), path="$.code_version")
    if not isinstance(normalized.get("vcs"), str) or not normalized["vcs"]:
        raise ExperimentInputError("code_version.vcs must be a non-empty string")
    return normalized


def capture_code_version(working_dir: Path | str | None = None) -> dict[str, Any]:
    """Capture the current git revision of a working directory, or a non-git marker."""
    cwd = Path(working_dir) if working_dir is not None else Path.cwd()
    try:
        revision = subprocess.run(
            ["git", "-C", str(cwd), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if revision.returncode != 0 or not revision.stdout.strip():
            return {"vcs": "none"}
        status = subprocess.run(
            ["git", "-C", str(cwd), "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if status.returncode != 0:
            return {"vcs": "none"}
        return {
            "vcs": "git",
            "revision": revision.stdout.strip(),
            "dirty": bool(status.stdout.strip()),
        }
    except (OSError, subprocess.SubprocessError):
        return {"vcs": "none"}


def validate_command_template(command: Any) -> list[str]:
    if not isinstance(command, Sequence) or isinstance(command, (str, bytes)) or not command:
        raise ExperimentInputError("command must be a non-empty list of argument strings")
    formatter = string.Formatter()
    validated: list[str] = []
    for index, token in enumerate(command):
        if not isinstance(token, str) or not token or "\x00" in token:
            raise ExperimentInputError(f"command[{index}] must be a non-empty string without NUL")
        if any(ord(char) < 32 and char not in "\t\r\n" for char in token):
            raise ExperimentInputError(f"command[{index}] contains a control character")
        try:
            parsed = list(formatter.parse(token))
        except ValueError as exc:
            raise ExperimentInputError(f"invalid format string in command[{index}]: {exc}") from exc
        for _, field_name, format_spec, conversion in parsed:
            if field_name is None:
                continue
            if field_name not in PLACEHOLDERS:
                raise ExperimentInputError(f"unknown or unsupported placeholder {field_name!r} in command[{index}]")
            if format_spec:
                raise ExperimentInputError(f"format specifications are not allowed in command[{index}]")
            if conversion is not None:
                raise ExperimentInputError(f"conversions are not allowed in command[{index}]")
        validated.append(token)
    return validated


def resolve_command(command: Sequence[str], values: Mapping[str, str]) -> list[str]:
    validate_command_template(list(command))
    missing = PLACEHOLDERS.difference(values)
    if missing:
        raise ExperimentInputError(f"missing placeholder values: {sorted(missing)}")
    resolved: list[str] = []
    for token in command:
        try:
            resolved.append(token.format_map({key: str(values[key]) for key in PLACEHOLDERS}))
        except (KeyError, ValueError, IndexError) as exc:
            raise ExperimentInputError(f"failed to resolve command template: {exc}") from exc
    return resolved


def validate_relative_output_path(value: Any, *, field: str = "output") -> str:
    if not isinstance(value, str) or not value or "\x00" in value or "\\" in value:
        raise ExperimentInputError(f"{field} path must be a non-empty forward-slash relative path")
    if any(ord(char) < 32 for char in value):
        raise ExperimentInputError(f"{field} path contains a control character")
    if value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        raise ExperimentInputError(f"{field} path must be relative: {value!r}")
    parts = value.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ExperimentInputError(f"{field} path contains an unsafe segment: {value!r}")
    return value


def validate_outputs(outputs: Any) -> dict[str, str]:
    if not isinstance(outputs, Mapping) or not outputs:
        raise ExperimentInputError("outputs must be a non-empty mapping of artifact name to relative path")
    validated: dict[str, str] = {}
    for raw_name, raw_path in outputs.items():
        if not isinstance(raw_name, str) or not raw_name:
            raise ExperimentInputError("output artifact name must be a non-empty string")
        if (
            raw_name in RESERVED_ARTIFACTS
            or "/" in raw_name
            or "\\" in raw_name
            or raw_name in {".", ".."}
            or any(ord(char) < 32 for char in raw_name)
            or raw_name != raw_name.strip()
        ):
            raise ExperimentInputError(f"invalid output artifact name: {raw_name!r}")
        validated[raw_name] = validate_relative_output_path(raw_path, field=f"outputs[{raw_name!r}]")
    return validated


def validate_working_dir(value: Any) -> str:
    if not isinstance(value, (str, os.PathLike)):
        raise ExperimentInputError("working_dir must be a path")
    path = Path(value)
    if not path.exists() or not path.is_dir():
        raise ExperimentInputError(f"working_dir does not exist or is not a directory: {path}")
    return str(path.resolve())


def write_immutable_bytes(path: Path, payload: bytes, *, root: Path) -> None:
    path = Path(path)
    root = Path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise ExperimentInputError(f"immutable path escapes root: {path}") from exc
    if path.exists() or path.is_symlink():
        raise ExperimentImmutableError(f"refusing to overwrite immutable file: {path}")
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError as exc:
        raise ExperimentImmutableError(f"refusing to overwrite immutable file: {path}") from exc
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(path, 0o444)
    except Exception:
        try:
            path.unlink()
        except OSError:
            pass
        raise


def read_json_file(path: Path) -> tuple[Any, bytes, str]:
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ExperimentError(f"file is missing or not a regular file: {path}")
    raw = path.read_bytes()
    digest = sha256_bytes(raw)
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise ExperimentError(f"invalid JSON in {path}: {exc}") from exc
    return parsed, raw, digest


def append_registry_event(root: Path, event: Mapping[str, Any]) -> None:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    normalized = validate_json_value(dict(event), path="$.registry_event")
    line = (strict_json_dumps(normalized) + "\n").encode("utf-8")
    registry = root / "registry.jsonl"
    descriptor = os.open(registry, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        offset = 0
        while offset < len(line):
            offset += os.write(descriptor, line[offset:])
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    os.chmod(registry, 0o644)


def read_registry(root: Path) -> list[dict[str, Any]]:
    path = Path(root) / "registry.jsonl"
    if not path.exists():
        return []
    if path.is_symlink() or not path.is_file():
        raise ExperimentError(f"invalid registry path: {path}")
    entries: list[dict[str, Any]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except Exception as exc:
            raise ExperimentError(f"invalid registry JSON on line {line_number}: {exc}") from exc
        if not isinstance(entry, dict) or not isinstance(entry.get("event"), str):
            raise ExperimentError(f"registry line {line_number} is not an event mapping")
        entries.append(entry)
    return entries
