"""Only the archived error type is needed by the offline backend projection."""

from dataclasses import dataclass


@dataclass(frozen=True)
class WorkbenchContextError(Exception):
    """A bounded, user-safe failure returned by the workbench adapter."""

    code: str
    message: str
    http_status: int = 502
    retriable: bool = True

    def __str__(self) -> str:
        return self.message
