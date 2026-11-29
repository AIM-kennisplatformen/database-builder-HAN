"""Operation records for document ingestion discovery."""

from dataclasses import dataclass
from typing import ClassVar, Literal

from domain.models.base import PersistedRecord


@dataclass(frozen=True)
class DocumentDiscoverySummary(PersistedRecord):
    omit_none_fields: ClassVar[frozenset[str]] = frozenset(
        {
            "skipped_drive_ids",
            "failed_drive_ids",
            "source_status",
            "reason",
            "failed_drive_id",
            "failure_stage",
        }
    )
    processed_count: int
    skipped_drive_ids: tuple[str, ...] | None = None
    failed_drive_ids: tuple[str, ...] | None = None
    source_status: int | None = None
    reason: str | None = None
    failed_drive_id: str | None = None
    failure_stage: str | None = None


@dataclass(frozen=True)
class DocumentIngestionDomainIds(PersistedRecord):
    group_id: str
    drive_run_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class RefreshingDriveOutcome(PersistedRecord):
    processed_count: int
    status: Literal["refreshing"] = "refreshing"


@dataclass(frozen=True)
class PublishedDriveOutcome(PersistedRecord):
    metadata_run_id: str
    processed_count: int
    status: Literal["published"] = "published"


@dataclass(frozen=True)
class FailedDriveOutcome(PersistedRecord):
    omit_none_fields: ClassVar[frozenset[str]] = frozenset({"detail"})
    failure_code: str
    processed_count: int
    detail: str | None = None
    status: Literal["failed"] = "failed"


@dataclass(frozen=True)
class SkippedDriveOutcome(PersistedRecord):
    failure_code: str
    processed_count: int
    detail: str
    status: Literal["skipped"] = "skipped"


@dataclass(frozen=True)
class InterruptedDriveOutcome(PersistedRecord):
    failure_code: str
    processed_count: int
    status: Literal["interrupted"] = "interrupted"
