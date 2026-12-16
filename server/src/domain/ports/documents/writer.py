from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from domain.models.documents.document import Document
from domain.models.documents.ingestion.models import (
    DocumentFileIngestSelection,
    DocumentProcessingCandidate,
    ProcessingOutcome,
)
from domain.models.documents.ingestion.operation import (
    DocumentDiscoverySummary,
    FailedDriveOutcome,
    InterruptedDriveOutcome,
    PublishedDriveOutcome,
    RefreshingDriveOutcome,
    SkippedDriveOutcome,
)
from domain.models.documents.metadata_selection import MetadataSelection

DriveOutcome = (
    FailedDriveOutcome
    | InterruptedDriveOutcome
    | PublishedDriveOutcome
    | RefreshingDriveOutcome
    | SkippedDriveOutcome
)


@dataclass(frozen=True)
class MetadataDriveIngestRun:
    id: UUID
    cursor: str | None
    same_selection: bool


@dataclass(frozen=True)
class MetadataDriveRunPublication:
    run_id: UUID
    delta_link: str
    baseline: bool
    reconcile: bool


@dataclass(frozen=True)
class DocumentFileClaim:
    candidate: DocumentProcessingCandidate | None


class DocumentInventory(Protocol):
    """Persist source observations and per-principal discovery checkpoints."""

    async def begin_metadata_run(
        self,
        principal_id: str,
        drive_id: str,
        selection: MetadataSelection,
        operation_id: UUID,
        *,
        root_item_id: str = "root",
    ) -> MetadataDriveIngestRun: ...

    async def stage_document(self, run_id: UUID, document: Document) -> None: ...

    async def stage_deleted_item(self, run_id: UUID, item_id: str) -> None: ...

    async def discard_metadata_run(self, run_id: UUID) -> None: ...

    async def publish_metadata_drive(
        self,
        operation_id: UUID,
        drive_id: str,
        publication: MetadataDriveRunPublication,
        outcome: DriveOutcome,
    ) -> None: ...

    async def record_metadata_drive_outcome(
        self, operation_id: UUID, drive_id: str, outcome: DriveOutcome
    ) -> None: ...

    async def query_visible_document_candidates(
        self, principal_id: str, drive_id: str, published_run_id: UUID
    ) -> tuple[DocumentProcessingCandidate, ...]: ...


class DocumentWriter(Protocol):
    """Persist one document ingestion operation and its file outcomes."""

    @property
    def inventory(self) -> DocumentInventory: ...

    async def begin_ingestion(self, principal_id: str, group_id: str) -> UUID: ...

    async def start_processing(
        self,
        operation_id: UUID,
        selections: tuple[DocumentFileIngestSelection, ...],
        discovery_summary: DocumentDiscoverySummary,
    ) -> None: ...

    async def claim_file(
        self, operation_id: UUID, drive_id: str, item_id: str
    ) -> DocumentFileClaim | None: ...

    async def record_file_outcome(
        self,
        operation_id: UUID,
        drive_id: str,
        item_id: str,
        outcome: ProcessingOutcome,
        *,
        generation_id: str | None = None,
        chunk_count: int | None = None,
        update_processing_state: bool = True,
        failure_stage: str | None = None,
        failure_detail: str | None = None,
        vectorization: Mapping[str, object] | None = None,
        vector_store: Mapping[str, object] | None = None,
    ) -> None: ...

    async def is_generation_recorded(
        self, operation_id: UUID, drive_id: str, item_id: str, generation_id: str
    ) -> bool: ...

    async def finish_ingestion(
        self,
        operation_id: UUID,
        selected_count: int,
        succeeded_count: int,
        failed_count: int,
    ) -> None: ...

    async def abort_ingestion(
        self,
        operation_id: UUID,
        failure_code: str,
        *,
        interrupted: bool = False,
        summary: DocumentDiscoverySummary | None = None,
    ) -> None: ...
