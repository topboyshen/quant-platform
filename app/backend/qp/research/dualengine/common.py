"""Shared strict JSON, calendar, timestamp and engine-fingerprint helpers."""

from __future__ import annotations

import datetime as dt
import hashlib
import importlib
import json
import math
from collections.abc import Iterable, Mapping
from pathlib import Path
from types import ModuleType
from typing import Any
from zoneinfo import ZoneInfo

from qp.market.trading_calendar import CalendarDayStatus
from qp.signals.return_convention import RETURN_CONVENTION_VERSION

from .errors import DualEngineInputError

OBSERVATION_FORMAT = "qp-research-dual-engine-observation"
OBSERVATION_SCHEMA_VERSION = "1.0"
REQUIRED_NATURAL_DAYS = 10
CST = ZoneInfo("Asia/Shanghai")
MARKET_CLOSE = dt.time(15, 0)
EXPECTED_CASES = {"c3": "c3_t20", "c13": "c13_same_pool"}
REPORT_SUMMARY_FIELDS = (
    "n_keys",
    "n_matched_keys",
    "n_diff_keys",
    "difference_count",
    "n_explained",
    "n_unexplained",
    "field_diff_counts",
    "diff_type_counts",
    "integrity_errors",
    "accepted",
)
SUMMARY_INT_FIELDS = ("n_keys", "n_matched_keys", "n_diff_keys", "difference_count", "n_explained", "n_unexplained")


def _is_non_negative_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def report_summary_problems(summary: Any) -> list[str]:
    if not isinstance(summary, Mapping):
        return ["report summary must be an object"]
    problems: list[str] = []
    for field in REPORT_SUMMARY_FIELDS:
        if field not in summary:
            problems.append(f"report summary lacks {field}")
    if problems:
        return problems
    for field in SUMMARY_INT_FIELDS:
        if not _is_non_negative_int(summary.get(field)):
            problems.append(f"report summary.{field} must be a non-negative int")
    for field in ("field_diff_counts", "diff_type_counts"):
        counts = summary.get(field)
        if not isinstance(counts, Mapping) or any(
            not isinstance(key, str) or not _is_non_negative_int(value) for key, value in counts.items()
        ):
            problems.append(f"report summary.{field} must map strings to non-negative ints")
    integrity = summary.get("integrity_errors")
    if not isinstance(integrity, list):
        problems.append("report summary.integrity_errors must be a list")
    accepted = summary.get("accepted")
    if not isinstance(accepted, bool):
        problems.append("report summary.accepted must be boolean")
    if accepted is True:
        if summary.get("n_keys") == 0:
            problems.append("accepted report requires nonempty reconciliation events")
        if summary.get("n_unexplained") != 0:
            problems.append("accepted report summary must have n_unexplained == 0")
        if not isinstance(integrity, list) or integrity:
            problems.append("accepted report summary must have empty integrity_errors")
    return problems


def _reject_constant(token: str) -> Any:
    raise ValueError(f"non-finite JSON constant is not allowed: {token}")


def strict_json_loads(raw: bytes | str) -> Any:
    text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
    return json.loads(text, parse_constant=_reject_constant)


def validate_json_value(value: Any, *, path: str = "$") -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise DualEngineInputError(f"non-finite number at {path}")
        return value
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str) or not key:
                raise DualEngineInputError(f"JSON object key at {path} must be a non-empty string")
            out[key] = validate_json_value(item, path=f"{path}.{key}")
        return out
    if isinstance(value, (list, tuple)):
        return [validate_json_value(item, path=f"{path}[{index}]") for index, item in enumerate(value)]
    raise DualEngineInputError(f"unsupported JSON value at {path}: {type(value).__name__}")


def strict_json_dumps(value: Any, *, indent: int | None = None) -> str:
    return json.dumps(
        validate_json_value(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        indent=indent,
    )


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        validate_json_value(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_digest(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(char in "0123456789abcdef" for char in value)


def require_aware_datetime(value: Any, *, field: str = "timestamp") -> dt.datetime:
    if not isinstance(value, dt.datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise DualEngineInputError(f"{field} must be a timezone-aware datetime")
    return value


def parse_aware_timestamp(value: Any, *, field: str = "timestamp") -> dt.datetime:
    if not isinstance(value, str) or not value:
        raise DualEngineInputError(f"{field} must be an ISO-8601 timestamp string")
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise DualEngineInputError(f"invalid {field}: {value!r}") from exc
    return require_aware_datetime(parsed, field=field)


def parse_date_text(value: Any, *, field: str = "date") -> dt.date:
    if isinstance(value, dt.datetime):
        raise DualEngineInputError(f"{field} must be a date, not datetime")
    if isinstance(value, dt.date):
        return value
    if not isinstance(value, str) or not value:
        raise DualEngineInputError(f"{field} must be a YYYY-MM-DD date string")
    try:
        parsed = dt.date.fromisoformat(value)
    except ValueError as exc:
        raise DualEngineInputError(f"invalid {field}: {value!r}") from exc
    if parsed.isoformat() != value:
        raise DualEngineInputError(f"{field} must use canonical YYYY-MM-DD format: {value!r}")
    return parsed


def now_cst() -> dt.datetime:
    return dt.datetime.now(CST)


def to_cst(value: dt.datetime) -> dt.datetime:
    return require_aware_datetime(value).astimezone(CST)


def validate_trigger(trigger: Any) -> str:
    if not isinstance(trigger, str) or trigger not in {"natural", "manual"}:
        raise DualEngineInputError("trigger must be natural or manual")
    return str(trigger)


class ExplicitCalendar:
    """Tri-state calendar over explicit (date -> is_open) rows.

    Mirrors ``qp.market.trading_calendar.day_status`` without requiring a DB:
    explicit rows prove open/closed; weekends without a row are closed when any
    rows exist; a missing weekday row is unknown (never guessed open/closed).
    """

    def __init__(self, rows: Mapping[dt.date, bool] | Iterable[tuple[dt.date, bool]], *, origin: str = "explicit"):
        self.origin = origin
        self.rows: dict[dt.date, bool] = {}
        for day, is_open in rows.items() if isinstance(rows, Mapping) else rows:
            self.rows[parse_date_text(day)] = bool(is_open)

    def status(self, day: dt.date) -> CalendarDayStatus:
        day = parse_date_text(day)
        if day in self.rows:
            is_open = self.rows[day]
            return CalendarDayStatus(
                day=day,
                state="open" if is_open else "closed",
                source=f"{self.origin}_calendar",
                origin=self.origin,
            )
        if not self.rows:
            return CalendarDayStatus(
                day=day,
                state="unknown",
                source="calendar_unknown",
                origin=self.origin,
                reason="calendar_missing",
            )
        if day.weekday() >= 5:
            return CalendarDayStatus(
                day=day,
                state="closed",
                source="calendar_weekend",
                origin=self.origin,
                reason="weekend",
            )
        if day < min(self.rows) or day > max(self.rows):
            return CalendarDayStatus(
                day=day,
                state="unknown",
                source="calendar_unknown",
                origin=self.origin,
                reason="calendar_not_covered",
            )
        return CalendarDayStatus(
            day=day,
            state="unknown",
            source="calendar_unknown",
            origin=self.origin,
            reason="calendar_gap",
        )


class SessionCalendar:
    """Tri-state calendar backed by the unified production trading_calendar."""

    def __init__(self, session: Any, *, origin: str = "qp") -> None:
        self.session = session
        self.origin = origin

    def status(self, day: dt.date) -> CalendarDayStatus:
        from qp.market.trading_calendar import day_status

        return day_status(self.session, parse_date_text(day), origin=self.origin)


def calendar_from_dataset(dataset: Any) -> ExplicitCalendar:
    """Build an explicit tri-state calendar from a frozen dataset's calendar table."""

    from qp.research.freeze import open_frozen_dataset

    handle = dataset if hasattr(dataset, "read_table") else open_frozen_dataset(Path(dataset))
    rows: dict[dt.date, bool] = {}
    table = handle.read_table("calendar").to_pylist()
    for row in table:
        rows[parse_date_text(row["date"])] = bool(row["is_open"])
    return ExplicitCalendar(rows, origin="frozen")


def _backend_root() -> Path:
    return Path(__file__).resolve().parents[3]


# The installed window checker uses the no-argument API. It must keep
# reporting the engine for this protocol, even when run after the window.
WINDOW_START = dt.date(2026, 12, 23)
WINDOW_END = dt.date(2027, 1, 6)
WINDOW_FINGERPRINT = "16192f48780c9b8a25e4ec11fdcee4ac43959e5f0ec97a1e1260c4b8a52809e8"
WINDOW_PACKAGE = "qp.research.dualengine.validation_20261223"
CURRENT_PACKAGE = "qp.research.validation"


def window_engine(observed_on: dt.date, trigger: str) -> bool:
    return trigger == "natural" and WINDOW_START <= observed_on <= WINDOW_END


def validation_package(*, frozen: bool) -> ModuleType:
    """Only local, versioned packages can supply the observation implementation."""
    try:
        if frozen:
            return importlib.import_module(WINDOW_PACKAGE)
        from qp.research import validation

        return validation
    except (ImportError, SyntaxError) as exc:
        raise DualEngineInputError(f"cannot import validation package: {exc}") from exc


def engine_fingerprint(*, observed_on: dt.date = WINDOW_START, trigger: str = "natural") -> dict[str, Any]:
    """Hash the selected implementation, preserving v1's logical file names.

    The deployment checker calls without arguments for the original window.
    Writers always supply both the dataset date and the execution trigger.
    """
    frozen = window_engine(observed_on, validate_trigger(trigger))
    backend = _backend_root()
    name = WINDOW_PACKAGE if frozen else CURRENT_PACKAGE
    directory = backend.joinpath(*name.split("."))
    convention = backend / "qp" / "signals" / "return_convention.py"
    try:
        files = sorted(directory.glob("*.py"))
        if not files or not convention.is_file():
            raise DualEngineInputError("missing validation sources or return_convention.py")
        modules = {f"qp/research/validation/{path.name}": sha256_file(path) for path in files}
        modules["qp/signals/return_convention.py"] = sha256_file(convention)
        package = validation_package(frozen=frozen)
        if Path(package.__file__ or "").resolve() != directory / "__init__.py":
            raise DualEngineInputError("validation package loaded from a different installation")
        try:
            legacy = dict(package.common.engine_version_hashes())
        except package.ValidationEngineError as exc:
            raise DualEngineInputError(f"missing legacy research scripts: {exc}") from exc
    except DualEngineInputError:
        raise
    except (OSError, ValueError, AttributeError, RuntimeError) as exc:
        raise DualEngineInputError(f"cannot resolve validation sources: {exc}") from exc
    material = {
        "return_convention": RETURN_CONVENTION_VERSION,
        "modules": modules,
        "legacy_engines": legacy,
    }
    digest = sha256_bytes(canonical_json_bytes(material))
    if frozen and digest != WINDOW_FINGERPRINT:
        raise DualEngineInputError(f"natural window engine changed: {digest}, expected {WINDOW_FINGERPRINT}")
    return {**material, "fingerprint_sha256": digest}


def verify_window_imports(package: ModuleType, engine: Mapping[str, Any]) -> None:
    """Reject shadowed modules before claiming the one allowed natural attempt."""
    try:
        scripts = package.common.research_modules()
        if scripts.keys() != engine["legacy_engines"].keys():
            raise DualEngineInputError("incomplete legacy research imports")
        for name, module in scripts.items():
            if sha256_file(Path(module.__file__)) != engine["legacy_engines"][name]:
                raise DualEngineInputError(f"unexpected research script for {name}")
        directory = _backend_root().joinpath(*WINDOW_PACKAGE.split("."))
        for name in (
            "common",
            "expected",
            "parameters",
            "runner",
            "runner_c13",
            "python_engine",
            "python_c13",
            "sql_c3",
            "sql_c13",
            "compare",
        ):
            module = getattr(package, name)
            path = Path(module.__file__).resolve()
            if path != directory / f"{name}.py" or (
                sha256_file(path) != engine["modules"][f"qp/research/validation/{name}.py"]
            ):
                raise DualEngineInputError(f"unexpected source for {name}")
    except (ImportError, KeyError, OSError, TypeError, AttributeError) as exc:
        raise DualEngineInputError(f"incomplete natural window implementation: {exc}") from exc
