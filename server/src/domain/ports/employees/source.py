from collections.abc import AsyncGenerator
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, Protocol

from domain.models.employee import Employee


class EmployeeSyncPhase(StrEnum):
    STARTING = "starting"
    LISTING_MEMBERS = "listing_members"
    FETCHING_PROFILES = "fetching_profiles"
    RETRYING_PROFILES = "retrying_profiles"
    PROFILE_FAILED = "profile_failed"
    STAGING = "staging"
    PUBLISHING = "publishing"


@dataclass(frozen=True)
class EmployeeSyncActivity:
    phase: EmployeeSyncPhase
    batch_size: int | None = None
    retry_attempt: int | None = None
    retry_delay_seconds: float | None = None
    http_statuses: tuple[int, ...] = ()
    reason: Literal["remote_protocol_error", "retryable_http_status"] | None = None
    retry_deadline_seconds: float | None = None  # Monotonic event-loop time.


@dataclass(frozen=True)
class EmployeeStreamItem:
    """Pair an employee record with the source's total and available counts."""

    employee: Employee
    total: int
    available: int


class EmployeeSource(Protocol):
    """Stream employee records and source counts for a synchronization."""

    def stream_employees(
        self, limit: int | None
    ) -> AsyncGenerator[EmployeeStreamItem | EmployeeSyncActivity]:
        """Stream employee records with source counts and source activity.

        Args:
            limit: Maximum number of employees to yield, or ``None`` for no limit.

        Returns:
            An async iterator that yields records and activity updates.
        """
        ...
