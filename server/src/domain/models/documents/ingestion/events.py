"""Progress and outcome events emitted by document ingestion."""

from dataclasses import dataclass


@dataclass(frozen=True)
class IngestionStarted:
    group_id: str
    operation_id: str


@dataclass(frozen=True)
class DocumentProcessingStarted:
    group_id: str
    drive_id: str
    item_id: str
    title: str
    path: str
    processed_count: int
    total_count: int


@dataclass(frozen=True)
class DocumentProcessingCompleted:
    group_id: str
    drive_id: str
    item_id: str
    title: str
    path: str
    processed_count: int
    total_count: int
    chunk_count: int


@dataclass(frozen=True)
class DocumentProcessingFailed:
    group_id: str
    drive_id: str
    item_id: str
    title: str
    path: str
    processed_count: int
    total_count: int
    stage: str
    detail: str


@dataclass(frozen=True)
class DocumentIngestionCompleted:
    group_id: str
    operation_id: str
    selected_count: int
    succeeded_count: int
    failed_count: int
    skipped_drive_ids: tuple[str, ...] = ()
