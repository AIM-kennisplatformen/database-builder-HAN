"""Values exchanged during document content preparation."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class SourceFile:
    filename: str
    content: bytes
    content_type: str | None = None


@dataclass(frozen=True)
class MarkdownSection:
    filename: str
    page_number: int | None = None
    sheet_name: str | None = None
    headings: tuple[str, ...] = ()


@dataclass(frozen=True, kw_only=True)
class ProseSection(MarkdownSection):
    markdown: str


@dataclass(frozen=True, kw_only=True)
class TableSection(MarkdownSection):
    table_headers: tuple[str, ...]
    table_rows: tuple[tuple[str, ...], ...]


DocumentSection = ProseSection | TableSection


@dataclass(frozen=True)
class PreparedChunk:
    markdown: str
    token_count: int
    filename: str
    page_number: int | None = None
    sheet_name: str | None = None
    metadata: dict[str, str | int | float | bool | None] = field(default_factory=dict)


@dataclass(frozen=True)
class ProcessedContent:
    """Normalized sections and the chunks produced from the same source order."""

    sections: tuple[DocumentSection, ...]
    chunks: tuple[PreparedChunk, ...]


@dataclass(frozen=True)
class EmbeddedChunk:
    index: int
    text: str
    vector: tuple[float, ...]
    page_number: int | None = None
    sheet_name: str | None = None


@dataclass(frozen=True)
class IngestedDocument:
    drive_id: str
    item_id: str
    title: str
    generation_id: str
    chunks: tuple[EmbeddedChunk, ...]
    content_version: str | None = None
    processing_policy_version: str | None = None


@dataclass(frozen=True)
class PublishedDocumentGeneration:
    generation_id: str
    content_version: str | None
    processing_policy_version: str
    chunk_count: int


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
