"""Shared validation, hashing and immutable file helpers for experiment management."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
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
MAX_TIMEOUT_SECONDS = 365 * 24 * 3600

PLACEHOLDERS = frozenset({"dataset", "output_dir", "plan_id", "experiment_id"})
RESERVED_ARTIFACTS = frozenset({"plan.json", "stdout.log", "stderr.log", "failure.json", "reproduction.json"})
_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"non-finite JSON constant not allowed: {token}")


def strict_json_loads(raw: bytes | str) -> Any:
    text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
    return json.loads(text, parse_constant=_reject_json_constant)


def validate_timeout_seconds(value: Any) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ExperimentInputError("timeout_seconds must be a positive finite number")
    try:
        as_float = float(value)
    except OverflowError as exc:
        raise ExperimentInputError("timeout_seconds is too large") from exc
    if not math.isfinite(as_float) or as_float <= 0:
        raise ExperimentInputError("timeout_seconds must be a positive finite number")
    if as_float > MAX_TIMEOUT_SECONDS:
        raise ExperimentInputError(f"timeout_seconds exceeds maximum of {MAX_TIMEOUT_SECONDS} seconds")
    return value


def ensure_root_dir(root: Path) -> Path:
    root = Path(root)
    absolute_root = Path(os.path.abspath(root))
    for ancestor in (absolute_root, *absolute_root.parents):
        if ancestor.is_symlink():
            raise ExperimentInputError(f"experiment root path must not contain a symlink: {ancestor}")
    if root.exists() and not root.is_dir():
        raise ExperimentInputError(f"experiment root is not a directory: {root}")
    root.mkdir(parents=True, exist_ok=True)
    if root.is_symlink() or not root.is_dir():
        raise ExperimentInputError(f"experiment root is not a real directory: {root}")
    return root


def ensure_no_symlink_components(root: Path, target: Path) -> None:
    root_abs = Path(os.path.abspath(root))
    target_abs = Path(os.path.abspath(target))
    try:
        relative = target_abs.relative_to(root_abs)
    except ValueError as exc:
        raise ExperimentInputError(f"path escapes experiment root: {target}") from exc
    if root_abs.is_symlink() or not root_abs.is_dir():
        raise ExperimentInputError(f"experiment root must be a real directory: {root_abs}")
    current = root_abs
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ExperimentInputError(f"symlink path component is not allowed: {current}")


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
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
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
    ensure_root_dir(root)
    ensure_no_symlink_components(root, path)
    if path.parent.exists() and (path.parent.is_symlink() or not path.parent.is_dir()):
        raise ExperimentImmutableError(f"immutable parent is not a real directory: {path.parent}")
    path.parent.mkdir(parents=True, exist_ok=True)
    ensure_no_symlink_components(root, path)
    if path.exists() or path.is_symlink():
        raise ExperimentImmutableError(f"refusing to overwrite immutable file: {path}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags, 0o644)
    except FileExistsError as exc:
        raise ExperimentImmutableError(f"refusing to overwrite immutable file: {path}") from exc
    except OSError as exc:
        raise ExperimentImmutableError(f"cannot create immutable file {path}: {exc}") from exc
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise ExperimentImmutableError(f"immutable target is not a regular file: {path}")
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
            os.fchmod(handle.fileno(), 0o444)
    except Exception:
        if "descriptor" in locals():
            try:
                os.close(descriptor)
            except OSError:
                pass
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
        parsed = strict_json_loads(raw)
    except Exception as exc:
        raise ExperimentError(f"invalid JSON in {path}: {exc}") from exc
    return parsed, raw, digest


def check_registry_target(root: Path) -> Path:
    root = ensure_root_dir(Path(root))
    registry = root / "registry.jsonl"
    ensure_no_symlink_components(root, registry)
    if registry.is_symlink():
        raise ExperimentImmutableError(f"registry.jsonl must not be a symlink: {registry}")
    if registry.exists() and not registry.is_file():
        raise ExperimentImmutableError(f"registry.jsonl is not a regular file: {registry}")
    return registry


def append_registry_event(root: Path, event: Mapping[str, Any]) -> None:
    root = ensure_root_dir(Path(root))
    normalized = validate_json_value(dict(event), path="$.registry_event")
    line = (strict_json_dumps(normalized) + "\n").encode("utf-8")
    registry = check_registry_target(root)
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(registry, flags, 0o644)
    except OSError as exc:
        raise ExperimentImmutableError(f"cannot append registry.jsonl safely: {exc}") from exc
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise ExperimentImmutableError(f"registry.jsonl is not a regular file: {registry}")
        offset = 0
        while offset < len(line):
            offset += os.write(descriptor, line[offset:])
        os.fsync(descriptor)
        os.fchmod(descriptor, 0o644)
    finally:
        os.close(descriptor)


def read_registry(root: Path) -> list[dict[str, Any]]:
    root = Path(root)
    if root.is_symlink():
        raise ExperimentError(f"experiment root must not be a symlink: {root}")
    path = root / "registry.jsonl"
    if path.is_symlink():
        raise ExperimentError(f"registry.jsonl must not be a symlink: {path}")
    if not path.exists():
        return []
    if not path.is_file():
        raise ExperimentError(f"invalid registry path: {path}")
    entries: list[dict[str, Any]] = []
    try:
        registry_text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ExperimentError(f"registry.jsonl is unreadable: {exc}") from exc
    for line_number, line in enumerate(registry_text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            entry = strict_json_loads(line)
        except Exception as exc:
            raise ExperimentError(f"invalid registry JSON on line {line_number}: {exc}") from exc
        if not isinstance(entry, dict) or not isinstance(entry.get("event"), str):
            raise ExperimentError(f"registry line {line_number} is not an event mapping")
        if entry.get("format") != REGISTRY_FORMAT:
            raise ExperimentError(f"registry line {line_number} has unexpected format")
        if entry.get("schema_version") != REGISTRY_SCHEMA_VERSION:
            raise ExperimentError(f"registry line {line_number} has unexpected schema_version")
        event_name = entry.get("event")
        if event_name not in {"plan_registered", "experiment_recorded"}:
            raise ExperimentError(f"registry line {line_number} has unknown event")
        entries.append(entry)
    return entries
