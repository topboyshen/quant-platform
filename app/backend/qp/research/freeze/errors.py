"""Exceptions and structured integrity issues for the research freeze layer."""

from __future__ import annotations

import dataclasses
from typing import Any


@dataclasses.dataclass(frozen=True)
class Issue:
    code: str
    severity: str
    table: str
    message: str
    details: dict[str, Any] = dataclasses.field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "table": self.table,
            "message": self.message,
            "details": self.details,
        }


class FreezeError(Exception):
    """Base error for the research freeze layer."""

    def __init__(self, message: str, *, issues: tuple[Issue, ...] | list[Issue] = ()) -> None:
        super().__init__(message)
        self.issues = tuple(issues)

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(issue.code for issue in self.issues)


class FreezeSourceError(FreezeError):
    """The source snapshot/event files cannot be read with the expected schema."""


class FreezeIntegrityError(FreezeError):
    """The frozen dataset failed an integrity, alignment or visibility check."""


class FreezeImmutabilityError(FreezeError):
    """An immutable build or experiment snapshot already exists."""


class FreezeManifestError(FreezeIntegrityError):
    """The manifest or its digest sidecar is missing or malformed."""
