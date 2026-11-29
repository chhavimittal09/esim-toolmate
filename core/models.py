"""Small shared data types."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional


class OperationStatus(str, Enum):
    SUCCESS = "success"
    DRY_RUN = "dry-run"
    ALREADY_INSTALLED = "already-installed"
    UP_TO_DATE = "up-to-date"
    NOT_INSTALLED = "not-installed"
    CANCELLED = "cancelled"
    UNSUPPORTED = "unsupported"
    UNAVAILABLE = "check-unavailable"
    BLOCKED_BY_POLICY = "blocked-by-policy"
    FAILED = "failed"
    VERIFICATION_FAILED = "verification-failed"


@dataclass(frozen=True)
class OperationResult:
    """Result of an install or update request."""

    status: OperationStatus
    tool: str
    message: str
    command: Optional[tuple[str, ...]] = None

    @property
    def succeeded(self) -> bool:
        return self.status in (OperationStatus.SUCCESS, OperationStatus.DRY_RUN,
                               OperationStatus.ALREADY_INSTALLED, OperationStatus.UP_TO_DATE)
