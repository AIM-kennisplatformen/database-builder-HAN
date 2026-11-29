from collections.abc import AsyncGenerator, Callable
from typing import cast
from unittest.mock import AsyncMock, MagicMock, create_autospec
from uuid import UUID

import httpx
import pytest

from domain.exceptions.document_ingest_errors import (
    EmbeddingRequestFailure,
    QdrantUploadFailure,
)
from domain.models.documents.content_preparation import (
    DocumentIngestionCompleted,
    DocumentProcessingCompleted,
    DocumentProcessingFailed,
    DocumentProcessingStarted,
    IngestedDocument,
    PreparedChunk,
    ProcessedContent,
    ProseSection,
    SourceFile,
)
from domain.models.documents.document_ingestion import (
    DocumentIngestRequest,
    DocumentProcessingCandidate,
    DocumentProcessingState,
    IngestionDriveSelector,
    ProcessingOutcome,
)
from domain.ports.documents.content_processor import ContentProcessor
from domain.ports.documents.document_content_source import DocumentContentSource
from domain.ports.documents.document_metadata_source import DocumentRefreshSource
from domain.ports.documents.document_store import CombinedDocumentRefreshStore
from domain.ports.documents.document_vector_store import (
    DocumentVectorStore,
    IngestedDocumentStore,
)
from domain.ports.documents.document_vectorizer import DocumentVectorizer
from domain.ports.documents.group_drive_source import GroupDriveSource
from domain.use_cases.document_ingestion import ingest_group_documents
from domain.use_cases.metadata_refresh import (
    MetadataDrivePublished,
    MetadataGroupIngestRequest,
    MetadataGroupIngestStarted,
    MetadataRefreshRunResult,
)


async def _metadata_events(
    events: tuple[object, ...],
) -> AsyncGenerator[object]:
    for event in events:
        yield event


def _candidate(
    drive_id: str,
    item_id: str,
    name: str,
    relative_path: str | None,
    *,
    state: DocumentProcessingState | None = None,
) -> DocumentProcessingCandidate:
    return DocumentProcessingCandidate(
        drive_id=drive_id,
        item_id=item_id,
        name=name,
        relative_path=relative_path,
        content_version="v1",
        state=state,
    )


def _async_method(method: object) -> AsyncMock:
    return cast(AsyncMock, method)


@pytest.fixture
def drive_source() -> MagicMock:
    return create_autospec(GroupDriveSource, instance=True, spec_set=True)


@pytest.fixture
def metadata_source() -> MagicMock:
    return create_autospec(DocumentRefreshSource, instance=True, spec_set=True)


@pytest.fixture
def store() -> MagicMock:
    return create_autospec(CombinedDocumentRefreshStore, instance=True, spec_set=True)


@pytest.fixture
def content_source() -> MagicMock:
    return create_autospec(DocumentContentSource, instance=True, spec_set=True)


@pytest.fixture
def processor() -> MagicMock:
    return create_autospec(ContentProcessor, instance=True, spec_set=True)


@pytest.fixture
def vectorizer() -> MagicMock:
    return create_autospec(DocumentVectorizer, instance=True, spec_set=True)


@pytest.fixture
def vector_store() -> MagicMock:
    return create_autospec(DocumentVectorStore, instance=True, spec_set=True)


@pytest.fixture
def ingested_store() -> MagicMock:
    return create_autospec(IngestedDocumentStore, instance=True, spec_set=True)


@pytest.fixture
def refresh_metadata(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    mock = create_autospec(
        Callable[..., AsyncGenerator[object]], instance=True, spec_set=True
    )
    monkeypatch.setattr(
        "domain.use_cases.document_ingestion.ingest_group.refresh_group_metadata_per_drive",
        mock,
    )
    return mock


@pytest.mark.anyio
async def test_exact_file_selector_scans_parent_and_selects_only_named_file(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    candidates = (
        _candidate("drive-1", "wanted", "testing.docx", "General"),
        _candidate("drive-1", "sibling", "other.docx", "General"),
        _candidate("drive-2", "same-name", "testing.docx", "General"),
    )
    metadata_drive_ids = ("drive-1", "drive-2")
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in candidates if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    refresh_request = None

    def capture_refresh_request(
        *args: object, **kwargs: object
    ) -> AsyncGenerator[object]:
        _ = kwargs
        nonlocal refresh_request
        refresh_request = args[1]
        return _metadata_events(
            (
                MetadataGroupIngestStarted(
                    UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
                ),
                MetadataDrivePublished("drive-1", UUID(int=1), 0),
                MetadataDrivePublished("drive-2", UUID(int=2), 0),
                MetadataRefreshRunResult(0, (), ()),
            )
        )

    refresh_metadata.side_effect = capture_refresh_request
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(
            IngestionDriveSelector(drive_id="drive-1", paths=("General/testing.docx",)),
        ),
    )

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            request,
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    assert refresh_request is not None
    included = refresh_request.include[0]
    assert included.drive_id == "drive-1"
    assert included.paths == ["general"]
    assert included.extensions == ["docx"]
    completed = [
        event for event in events if isinstance(event, DocumentProcessingCompleted)
    ]
    assert [(event.drive_id, event.item_id) for event in completed] == [
        ("drive-1", "wanted")
    ]
    _async_method(content_source.download).assert_awaited_once_with(
        "user-1", "drive-1", "wanted", "testing.docx"
    )
    assert isinstance(events[-1], DocumentIngestionCompleted)
    assert events[-1].selected_count == 1


@pytest.mark.anyio
async def test_folder_selector_keeps_prefix_matching_for_nested_documents(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    candidates = (
        _candidate("drive-1", "root-file", "root.docx", "General"),
        _candidate("drive-1", "nested-file", "nested.docx", "General/testing"),
        _candidate("drive-1", "outside-file", "outside.docx", "Private"),
    )
    metadata_drive_ids = ("drive-1",)
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in candidates if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(IngestionDriveSelector(drive_id="drive-1", paths=("General",)),),
    )

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            request,
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    completed = [
        event for event in events if isinstance(event, DocumentProcessingCompleted)
    ]
    assert [event.item_id for event in completed] == ["root-file"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("depth", "expected_item_ids"),
    ((1, ["direct"]), (2, ["direct", "one-level"])),
)
async def test_ingestion_depth_counts_files_below_the_selected_folder(
    depth: int,
    expected_item_ids: list[str],
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    candidates = (
        _candidate("drive-1", "direct", "direct.docx", "General; docs"),
        _candidate("drive-1", "one-level", "one.docx", "General; docs/Policies"),
        _candidate(
            "drive-1",
            "two-levels",
            "two.docx",
            "General; docs/Policies/Archive",
        ),
        _candidate("drive-1", "outside", "outside.docx", "Private"),
    )
    metadata_drive_ids = ("drive-1",)
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in candidates if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(
            IngestionDriveSelector(
                drive_id="drive-1", paths=("General; docs",), depth=depth
            ),
        ),
    )

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            request,
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    completed = [
        event for event in events if isinstance(event, DocumentProcessingCompleted)
    ]
    assert [event.item_id for event in completed] == expected_item_ids
    assert isinstance(events[-1], DocumentIngestionCompleted)
    assert events[-1].selected_count == len(expected_item_ids)


@pytest.mark.anyio
async def test_exact_file_include_is_not_limited_by_folder_depth(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    candidate = _candidate("drive-1", "target", "target.docx", "General/Policies")
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(
            IngestionDriveSelector(drive_id="drive-1", paths=("General",)),
            IngestionDriveSelector(
                drive_id="drive-1", paths=("General/Policies/target.docx",)
            ),
        ),
    )

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            request,
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    completed = [
        event for event in events if isinstance(event, DocumentProcessingCompleted)
    ]
    assert [event.item_id for event in completed] == ["target"]


@pytest.mark.anyio
async def test_exact_file_outside_folder_include_is_selected_at_depth_one(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    candidates = (
        _candidate("drive-1", "folder-file", "folder.docx", "A"),
        _candidate("drive-1", "exact-file", "file.docx", "B/deep"),
        _candidate("drive-1", "sibling", "sibling.docx", "B/deep"),
    )
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in candidates if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(
            IngestionDriveSelector(drive_id="drive-1", paths=("A",)),
            IngestionDriveSelector(drive_id="drive-1", paths=("B/deep/file.docx",)),
        ),
    )

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            request,
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    completed = [
        event for event in events if isinstance(event, DocumentProcessingCompleted)
    ]
    assert [event.item_id for event in completed] == ["folder-file", "exact-file"]


@pytest.mark.anyio
async def test_exact_file_exclusion_still_blocks_a_folder_include(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    candidates = (
        _candidate("drive-1", "folder-file", "folder.docx", "B"),
        _candidate("drive-1", "excluded-file", "file.docx", "B/deep"),
    )
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in candidates if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(IngestionDriveSelector(drive_id="drive-1", paths=("B",)),),
        exclude=(
            IngestionDriveSelector(drive_id="drive-1", paths=("B/deep/file.docx",)),
        ),
    )

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            request,
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    completed = [
        event for event in events if isinstance(event, DocumentProcessingCompleted)
    ]
    assert [event.item_id for event in completed] == ["folder-file"]


@pytest.mark.anyio
async def test_depth_limited_folder_exclusion_blocks_explicit_file_include(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    candidate = _candidate("drive-1", "exact-file", "file.docx", "B/deep")
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(
            IngestionDriveSelector(drive_id="drive-1", paths=("B/deep/file.docx",)),
        ),
        exclude=(
            IngestionDriveSelector(drive_id="drive-1", paths=("B/deep",), depth=1),
        ),
    )

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            request,
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    started = [
        event for event in events if isinstance(event, DocumentProcessingStarted)
    ]
    assert started == []
    assert isinstance(events[-1], DocumentIngestionCompleted)
    assert events[-1].selected_count == 0


@pytest.mark.anyio
async def test_excluded_folder_still_wins_over_ingestion_depth(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    candidates = (
        _candidate("drive-1", "direct", "direct.docx", "General"),
        _candidate("drive-1", "excluded", "excluded.docx", "General/Private"),
    )
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in candidates if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(
            IngestionDriveSelector(drive_id="drive-1", paths=("General",), depth=2),
        ),
        exclude=(
            IngestionDriveSelector(
                drive_id="drive-1", paths=("General/Private",), depth=1
            ),
        ),
    )

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            request,
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    completed = [
        event for event in events if isinstance(event, DocumentProcessingCompleted)
    ]
    assert [event.item_id for event in completed] == ["direct"]


@pytest.mark.anyio
async def test_include_selector_depths_are_independent(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    candidates = (
        _candidate("drive-1", "a-direct", "direct.docx", "A"),
        _candidate("drive-1", "a-nested", "nested.docx", "A/sub"),
        _candidate("drive-1", "b-direct", "direct.docx", "B"),
        _candidate("drive-1", "b-nested", "nested.docx", "B/sub"),
    )
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in candidates if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(
            IngestionDriveSelector(drive_id="drive-1", paths=("A",), depth=1),
            IngestionDriveSelector(drive_id="drive-1", paths=("B",), depth=2),
        ),
    )

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            request,
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    completed = [
        event for event in events if isinstance(event, DocumentProcessingCompleted)
    ]
    assert [event.item_id for event in completed] == [
        "a-direct",
        "b-direct",
        "b-nested",
    ]


@pytest.mark.anyio
async def test_exclusion_depth_only_excludes_files_within_its_depth(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    candidates = (
        _candidate("drive-1", "direct", "direct.docx", "A/private"),
        _candidate("drive-1", "nested", "nested.docx", "A/private/deeper"),
    )
    metadata_drive_ids = ("drive-1",)
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in candidates if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    captured_metadata_request: list[MetadataGroupIngestRequest] = []

    def capture_refresh_request(
        _user_id: str,
        request: MetadataGroupIngestRequest,
        *_args: object,
        **_kwargs: object,
    ) -> AsyncGenerator[object]:
        captured_metadata_request.append(request)
        return _metadata_events(
            (
                MetadataGroupIngestStarted(
                    UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
                ),
                MetadataDrivePublished("drive-1", UUID(int=1), 0),
                MetadataRefreshRunResult(0, (), ()),
            )
        )

    refresh_metadata.side_effect = capture_refresh_request
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(IngestionDriveSelector(drive_id="drive-1", paths=("A",), depth=3),),
        exclude=(
            IngestionDriveSelector(drive_id="drive-1", paths=("A/private",), depth=1),
        ),
    )

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            request,
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    completed = [
        event for event in events if isinstance(event, DocumentProcessingCompleted)
    ]
    assert [event.item_id for event in completed] == ["nested"]
    assert captured_metadata_request
    assert captured_metadata_request[0].exclude == []


@pytest.mark.anyio
async def test_unscoped_ingestion_depth_starts_at_the_drive_root(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    candidates = (
        _candidate("drive-1", "root", "root.docx", ""),
        _candidate("drive-1", "subfolder", "subfolder.docx", "Policies"),
    )
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in candidates if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            DocumentIngestRequest("group-1", "policy-v1"),
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    completed = [
        event for event in events if isinstance(event, DocumentProcessingCompleted)
    ]
    assert [event.item_id for event in completed] == ["root"]


@pytest.mark.anyio
async def test_unscoped_ingestion_captures_paths_and_counts_only_depth_matches(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    candidates = (
        _candidate("drive-1", "root", "root.docx", ""),
        _candidate("drive-1", "nested", "nested.docx", "Policies"),
    )
    metadata_drive_ids = ("drive-1",)
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in candidates if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    captured_kwargs: dict[str, object] = {}

    def capture_refresh_options(
        *_args: object, **kwargs: object
    ) -> AsyncGenerator[object]:
        captured_kwargs.update(kwargs)
        return _metadata_events(
            (
                MetadataGroupIngestStarted(
                    UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
                ),
                MetadataDrivePublished("drive-1", UUID(int=1), 0),
                MetadataRefreshRunResult(0, (), ()),
            )
        )

    refresh_metadata.side_effect = capture_refresh_options
    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            DocumentIngestRequest("group-1", "policy-v1"),
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    assert captured_kwargs["capture_relative_paths_for_all"] is True
    started = [
        event for event in events if isinstance(event, DocumentProcessingStarted)
    ]
    completed = [
        event for event in events if isinstance(event, DocumentProcessingCompleted)
    ]
    assert [event.item_id for event in started] == ["root"]
    assert [event.total_count for event in started] == [1]
    assert [event.item_id for event in completed] == ["root"]
    assert isinstance(events[-1], DocumentIngestionCompleted)
    assert events[-1].selected_count == 1


@pytest.mark.anyio
async def test_dotted_folder_name_keeps_folder_prefix_matching(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    candidates = (
        _candidate("drive-1", "inside", "intro.docx", "Guides.v2"),
        _candidate("drive-1", "nested", "setup.docx", "Guides.v2/Install"),
        _candidate("drive-1", "similar-prefix", "private.docx", "Guides.v2-old"),
    )
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in candidates if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(IngestionDriveSelector(drive_id="drive-1", paths=("Guides.v2",)),),
    )

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            request,
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    completed = [
        event for event in events if isinstance(event, DocumentProcessingCompleted)
    ]
    assert [event.item_id for event in completed] == ["inside"]


@pytest.mark.anyio
async def test_failed_candidate_is_retried_by_default_at_unchanged_version(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    failed_state = DocumentProcessingState(
        active_content_version="v1",
        active_policy_version="policy-v1",
        last_attempt_content_version="v1",
        last_attempt_policy_version="policy-v1",
        last_outcome=ProcessingOutcome.FAILED,
    )
    candidate = _candidate(
        "drive-1", "retry-me", "report.docx", "General", state=failed_state
    )
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            DocumentIngestRequest(
                "group-1",
                "policy-v1",
                include=(
                    IngestionDriveSelector(
                        drive_id="drive-1", paths=("General",), depth=2
                    ),
                ),
            ),
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    completed = [
        event for event in events if isinstance(event, DocumentProcessingCompleted)
    ]
    assert [event.item_id for event in completed] == ["retry-me"]
    _async_method(content_source.download).assert_awaited_once_with(
        "user-1", "drive-1", "retry-me", "report.docx"
    )


@pytest.mark.anyio
async def test_exact_file_exclusion_excludes_only_that_file(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    candidates = (
        _candidate("drive-1", "excluded", "testing.docx", "General"),
        _candidate("drive-1", "sibling", "other.docx", "General"),
    )
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in candidates if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(IngestionDriveSelector(drive_id="drive-1", paths=("General",)),),
        exclude=(
            IngestionDriveSelector(drive_id="drive-1", paths=("General/testing.docx",)),
        ),
    )

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            request,
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    completed = [
        event for event in events if isinstance(event, DocumentProcessingCompleted)
    ]
    assert [event.item_id for event in completed] == ["sibling"]
    _async_method(content_source.download).assert_awaited_once_with(
        "user-1", "drive-1", "sibling", "other.docx"
    )


@pytest.mark.anyio
async def test_candidates_are_collected_before_sequential_file_processing(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    store_mock = store
    processor_mock = processor
    vectorizer_mock = vectorizer
    vector_store_mock = vector_store
    ingested_store_mock = ingested_store
    candidates = (
        _candidate("drive-1", "item-1", "first.docx", "General"),
        _candidate("drive-1", "item-2", "second.docx", "General"),
    )
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in candidates if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    calls: list[str] = []

    async def query_candidates(
        _principal_id: str, _drive_id: str, _run_id: UUID
    ) -> tuple[DocumentProcessingCandidate, ...]:
        calls.append("collect")
        return candidates

    async def download(
        _principal_id: str, _drive_id: str, _item_id: str, _filename: str
    ) -> SourceFile:
        calls.append("download")
        return SourceFile("file.docx", b"content")

    async def process(_source: SourceFile, _max_tokens: int) -> ProcessedContent:
        calls.append("chunk")
        return ProcessedContent(
            sections=(ProseSection(filename="file.docx", markdown="Text"),),
            chunks=(PreparedChunk("Text", 1, "file.docx"),),
        )

    async def embed(_texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        calls.append("embed")
        return ((0.1, 0.2),)

    async def publish(_document: IngestedDocument) -> None:
        calls.append("qdrant")

    async def mark_ingested(_document: IngestedDocument) -> None:
        calls.append("typedb")

    async def record_selections(
        _operation_id: UUID, _selections: tuple[object, ...]
    ) -> None:
        calls.append("record-selection")

    async def record_outcome(*_args: object, **_kwargs: object) -> None:
        calls.append("record-outcome")

    _async_method(
        store_mock.query_visible_document_candidates
    ).side_effect = query_candidates
    _async_method(content_source.download).side_effect = download
    _async_method(processor_mock.process).side_effect = process
    _async_method(vectorizer_mock.vectorize).side_effect = embed
    _async_method(vector_store_mock.publish).side_effect = publish
    _async_method(ingested_store_mock.mark_ingested).side_effect = mark_ingested
    _async_method(
        store_mock.record_document_ingest_selections
    ).side_effect = record_selections
    _async_method(
        store_mock.record_document_processing_outcome
    ).side_effect = record_outcome

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            DocumentIngestRequest(
                "group-1",
                "policy-v1",
                include=(
                    IngestionDriveSelector(
                        drive_id="drive-1", paths=("General",), depth=2
                    ),
                ),
            ),
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    assert calls.index("record-selection") < calls.index("download")
    assert calls.count("collect") == 1
    assert calls.count("download") == 2
    first_download = calls.index("download")
    assert calls[first_download:] == [
        "download",
        "chunk",
        "embed",
        "qdrant",
        "typedb",
        "record-outcome",
        "download",
        "chunk",
        "embed",
        "qdrant",
        "typedb",
        "record-outcome",
    ]
    assert sum(isinstance(event, DocumentProcessingStarted) for event in events) == 2
    assert sum(isinstance(event, DocumentProcessingCompleted) for event in events) == 2
    assert isinstance(events[-1], DocumentIngestionCompleted)
    assert events[-1].succeeded_count == 2


@pytest.mark.anyio
async def test_vectorization_batches_respect_chunk_and_token_limits_in_order(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    candidate = _candidate("drive-1", "item-many", "large.docx", "General")
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    chunks = tuple(
        PreparedChunk(
            f"chunk-{index}",
            1000 if index < 64 else 100,
            "large.docx",
        )
        for index in range(130)
    )
    _async_method(processor.process).return_value = ProcessedContent(
        sections=(ProseSection(filename="large.docx", markdown="Text"),),
        chunks=chunks,
    )
    token_counts = {
        f"chunk-{index}": chunk.token_count for index, chunk in enumerate(chunks)
    }
    vector_batches: list[tuple[str, ...]] = []
    actions: list[str] = []

    async def vectorize(texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        vector_batches.append(texts)
        actions.append(f"vectorize-{len(texts)}")
        return tuple((float(int(text.removeprefix("chunk-"))),) for text in texts)

    async def publish(_document: IngestedDocument) -> None:
        actions.append("publish")

    _async_method(vectorizer.vectorize).side_effect = vectorize
    _async_method(vector_store.publish).side_effect = publish

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            DocumentIngestRequest(
                "group-1",
                "policy-v1",
                include=(
                    IngestionDriveSelector(
                        drive_id="drive-1", paths=("General",), depth=2
                    ),
                ),
            ),
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    assert [len(batch) for batch in vector_batches] == [50, 64, 16]
    assert all(len(batch) <= 64 for batch in vector_batches)
    assert all(
        sum(token_counts[text] for text in batch) <= 50_000 for batch in vector_batches
    )
    assert tuple(text for batch in vector_batches for text in batch) == tuple(
        f"chunk-{index}" for index in range(130)
    )
    assert actions == ["vectorize-50", "vectorize-64", "vectorize-16", "publish"]
    published = _async_method(vector_store.publish).await_args
    assert published is not None
    document = published.args[0]
    assert tuple(chunk.text for chunk in document.chunks) == tuple(
        f"chunk-{index}" for index in range(130)
    )
    assert tuple(chunk.vector[0] for chunk in document.chunks) == tuple(
        float(index) for index in range(130)
    )
    assert any(isinstance(event, DocumentProcessingCompleted) for event in events)


@pytest.mark.anyio
async def test_single_oversized_chunk_is_sent_alone_and_succeeds(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    candidate = _candidate("drive-1", "item-large", "large.docx", "General")
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    _async_method(processor.process).return_value = ProcessedContent(
        sections=(ProseSection(filename="large.docx", markdown="Text"),),
        chunks=(PreparedChunk("oversized table row", 50_001, "large.docx"),),
    )
    _async_method(vectorizer.vectorize).return_value = ((0.25, 0.75),)

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            DocumentIngestRequest(
                "group-1",
                "policy-v1",
                include=(
                    IngestionDriveSelector(
                        drive_id="drive-1", paths=("General",), depth=2
                    ),
                ),
            ),
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    _async_method(vectorizer.vectorize).assert_awaited_once_with(
        ("oversized table row",)
    )
    published = _async_method(vector_store.publish).await_args
    assert published is not None
    assert len(published.args[0].chunks) == 1
    assert published.args[0].chunks[0].text == "oversized table row"
    assert any(isinstance(event, DocumentProcessingCompleted) for event in events)


@pytest.mark.anyio
async def test_later_qdrant_batch_failure_persists_safe_upload_diagnostics(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    candidate = _candidate("drive-1", "item-qdrant", "large.docx", "General")
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    chunks = tuple(
        PreparedChunk(
            f"sensitive-text-{index}",
            1,
            "large.docx",
        )
        for index in range(130)
    )
    _async_method(processor.process).return_value = ProcessedContent(
        sections=(ProseSection(filename="large.docx", markdown="Text"),),
        chunks=chunks,
    )

    async def vectorize(texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        return tuple(
            (float(int(text.removeprefix("sensitive-text-"))), 0.5) for text in texts
        )

    _async_method(vectorizer.vectorize).side_effect = vectorize
    _async_method(vector_store.publish).side_effect = QdrantUploadFailure(
        total_point_count=130,
        failed_batch_index=2,
        failed_batch_point_count=64,
        completed_batch_count=1,
        cause=httpx.WriteTimeout(""),
    )

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            DocumentIngestRequest(
                "group-1",
                "policy-v1",
                include=(
                    IngestionDriveSelector(
                        drive_id="drive-1", paths=("General",), depth=2
                    ),
                ),
            ),
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    failed = [event for event in events if isinstance(event, DocumentProcessingFailed)]
    assert len(failed) == 1
    assert failed[0].stage == "vector_store"
    assert failed[0].detail
    assert "sensitive-text" not in failed[0].detail
    assert "private-qdrant-key" not in failed[0].detail
    operation_call = _async_method(store.record_document_ingest_result).await_args
    assert operation_call is not None
    assert operation_call.kwargs["vector_store"] == {
        "total_point_count": 130,
        "failed_batch_index": 2,
        "failed_batch_point_count": 64,
        "completed_batch_count": 1,
        "exception_type": "WriteTimeout",
    }
    assert "sensitive-text" not in str(operation_call.kwargs["vector_store"])
    assert "private-qdrant-key" not in str(operation_call.kwargs["vector_store"])
    _async_method(vector_store.publish).assert_awaited_once()
    publish_call = _async_method(vector_store.publish).await_args
    assert publish_call is not None
    publish_args = cast(tuple[object, ...], publish_call.args)
    assert len(publish_args) == 1
    published_document = cast(IngestedDocument, publish_args[0])
    assert published_document.generation_id
    _async_method(vector_store.discard).assert_awaited_once_with(
        "drive-1", "item-qdrant", published_document.generation_id
    )
    _async_method(ingested_store.mark_ingested).assert_not_awaited()


@pytest.mark.anyio
async def test_later_batch_rate_limit_persists_batch_and_total_diagnostics(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    candidate = _candidate("drive-1", "item-429", "large.docx", "General")
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    chunks = tuple(
        PreparedChunk(
            f"chunk-{index}",
            1000 if index < 64 else 100,
            "large.docx",
        )
        for index in range(130)
    )
    _async_method(processor.process).return_value = ProcessedContent(
        sections=(ProseSection(filename="large.docx", markdown="Text"),),
        chunks=chunks,
    )
    batch_number = 0

    async def vectorize(texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        nonlocal batch_number
        batch_number += 1
        if batch_number == 3:
            raise EmbeddingRequestFailure(
                429,
                5,
                {
                    "retry-after": "203",
                    "x-ratelimit-reset-tokens": "263s",
                },
            )
        return tuple((float(int(text.removeprefix("chunk-"))),) for text in texts)

    _async_method(vectorizer.vectorize).side_effect = vectorize

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            DocumentIngestRequest(
                "group-1",
                "policy-v1",
                include=(
                    IngestionDriveSelector(
                        drive_id="drive-1", paths=("General",), depth=2
                    ),
                ),
            ),
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    failed = [event for event in events if isinstance(event, DocumentProcessingFailed)]
    assert len(failed) == 1
    assert failed[0].stage == "vectorization"
    assert _async_method(vectorizer.vectorize).await_count == 3
    _async_method(vector_store.publish).assert_not_awaited()
    call = _async_method(store.record_document_ingest_result).await_args
    assert call is not None
    assert call.kwargs["vectorization"] == {
        "chunk_count": 130,
        "estimated_input_tokens": 70_600,
        "http_status": 429,
        "attempt_count": 5,
        "rate_limit_headers": {
            "retry-after": "203",
            "x-ratelimit-reset-tokens": "263s",
        },
        "failed_batch_index": 3,
        "failed_batch_chunk_count": 16,
        "failed_batch_estimated_input_tokens": 1600,
        "completed_batches": 2,
        "batch_count": 3,
    }


@pytest.mark.anyio
async def test_failed_typedb_publication_discards_qdrant_generation_and_continues(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    vector_store_mock = vector_store
    ingested_store_mock = ingested_store
    candidates = (
        _candidate("drive-1", "item-1", "first.docx", "General"),
        _candidate("drive-1", "item-2", "second.docx", "General"),
    )
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in candidates if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    _async_method(ingested_store_mock.mark_ingested).side_effect = [
        RuntimeError("TypeDB unavailable"),
        None,
    ]

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            DocumentIngestRequest(
                "group-1",
                "policy-v1",
                include=(
                    IngestionDriveSelector(
                        drive_id="drive-1", paths=("General",), depth=2
                    ),
                ),
            ),
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    publish_mock = _async_method(vector_store_mock.publish)
    discard_mock = _async_method(vector_store_mock.discard)
    assert publish_mock.await_count == 2
    assert discard_mock.await_count == 1
    discard_call = discard_mock.await_args
    assert discard_call is not None
    discarded = discard_call.args
    assert discarded[:2] == ("drive-1", "item-1")
    assert discarded[2] == publish_mock.await_args_list[0].args[0].generation_id
    failures = [
        event for event in events if isinstance(event, DocumentProcessingFailed)
    ]
    completed = [
        event for event in events if isinstance(event, DocumentProcessingCompleted)
    ]
    assert len(failures) == 1
    assert failures[0].item_id == "item-1"
    assert failures[0].stage == "typedb"
    assert len(completed) == 1
    assert completed[0].item_id == "item-2"
    assert isinstance(events[-1], DocumentIngestionCompleted)
    assert events[-1].failed_count == 1
    assert events[-1].succeeded_count == 1


@pytest.mark.anyio
async def test_ingested_store_receives_stable_document_identity_and_source_locations(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    ingested_store_mock = ingested_store
    vector_store_mock = vector_store
    candidate = _candidate("drive-1", "item-1", "report.docx", "General")
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    _async_method(processor.process).return_value = ProcessedContent(
        sections=(ProseSection(filename="report.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "report.docx", page_number=7),),
    )

    _ = [
        event
        async for event in ingest_group_documents(
            "user-1",
            DocumentIngestRequest(
                "group-1",
                "policy-v1",
                include=(
                    IngestionDriveSelector(
                        drive_id="drive-1", paths=("General",), depth=2
                    ),
                ),
            ),
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    mark_ingested_mock = _async_method(ingested_store_mock.mark_ingested)
    mark_ingested_mock.assert_awaited_once()
    mark_call = mark_ingested_mock.await_args
    assert mark_call is not None
    document = mark_call.args[0]
    assert isinstance(document, IngestedDocument)
    assert (document.drive_id, document.item_id, document.title) == (
        "drive-1",
        "item-1",
        "report.docx",
    )
    assert document.chunks[0].index == 0
    assert document.chunks[0].text == "Text"
    assert document.chunks[0].vector == (0.1, 0.2)
    assert document.chunks[0].page_number == 7
    _async_method(vector_store_mock.publish).assert_awaited_once_with(document)


@pytest.mark.anyio
async def test_download_failure_reports_download_stage_and_continues(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    candidate = _candidate("drive-1", "item-1", "report.docx", "General")
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    _async_method(content_source.download).side_effect = RuntimeError(
        "Graph unavailable"
    )

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            DocumentIngestRequest(
                "group-1",
                "policy-v1",
                include=(
                    IngestionDriveSelector(
                        drive_id="drive-1", paths=("General",), depth=2
                    ),
                ),
            ),
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    failures = [
        event for event in events if isinstance(event, DocumentProcessingFailed)
    ]
    assert len(failures) == 1
    assert failures[0].stage == "download"
    assert failures[0].detail == "Graph unavailable"
    record_call = _async_method(store.record_document_ingest_result).await_args
    assert record_call is not None
    assert record_call.kwargs.get("vectorization") is None
    assert _async_method(processor.process).await_count == 0
    assert _async_method(vectorizer.vectorize).await_count == 0
    assert _async_method(vector_store.publish).await_count == 0
    assert _async_method(ingested_store.mark_ingested).await_count == 0


@pytest.mark.anyio
async def test_vectorizer_failure_is_persisted_to_operation_file_run(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    candidate = _candidate("drive-1", "item-1", "report.docx", "General")
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    request = httpx.Request("POST", "https://openai.example/v1/embeddings")
    response = httpx.Response(503, request=request)
    _async_method(vectorizer.vectorize).side_effect = httpx.HTTPStatusError(
        "embedding service unavailable", request=request, response=response
    )

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            DocumentIngestRequest(
                "group-1",
                "policy-v1",
                include=(
                    IngestionDriveSelector(
                        drive_id="drive-1", paths=("General",), depth=2
                    ),
                ),
            ),
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    failed = [event for event in events if isinstance(event, DocumentProcessingFailed)]
    assert len(failed) == 1
    assert failed[0].stage == "vectorization"
    assert "503" in failed[0].detail or "unavailable" in failed[0].detail
    _async_method(store.begin_document_ingestion).assert_awaited_once_with(
        UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f"), 1
    )
    _async_method(store.record_document_ingest_result).assert_awaited_once_with(
        UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f"),
        "drive-1",
        "item-1",
        "failed",
        failure_stage="vectorization",
        failure_detail=failed[0].detail,
    )
    _async_method(store.finish_document_ingestion).assert_awaited_once_with(
        UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f"), 1, 0, 1
    )


@pytest.mark.anyio
async def test_rate_limit_failure_persists_safe_vectorization_diagnostics(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    candidate = _candidate("drive-1", "item-429", "report.docx", "General")
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    response = httpx.Response(
        429,
        headers={
            "Retry-After": "4",
            "X-RateLimit-Limit-Requests": "120",
            "X-RateLimit-Limit-Tokens": "50000",
            "X-RateLimit-Remaining-Requests": "0",
            "X-RateLimit-Remaining-Tokens": "24000",
            "X-RateLimit-Reset-Requests": "2s",
            "X-RateLimit-Reset-Tokens": "1s",
            "X-Request-Id": "private-request-id",
            "Authorization": "Bearer private-key",
        },
        request=httpx.Request("POST", "https://embeddings.example/v1/embeddings"),
    )
    _async_method(vectorizer.vectorize).side_effect = EmbeddingRequestFailure(
        response.status_code,
        5,
        {
            name.lower(): value
            for name, value in response.headers.items()
            if name.lower().startswith("x-ratelimit-") or name.lower() == "retry-after"
        },
        "embedding service returned HTTP 429",
    )

    _ = [
        event
        async for event in ingest_group_documents(
            "user-1",
            DocumentIngestRequest(
                "group-1",
                "policy-v1",
                include=(
                    IngestionDriveSelector(
                        drive_id="drive-1", paths=("General",), depth=2
                    ),
                ),
            ),
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    record_result = _async_method(store.record_document_ingest_result)
    record_result.assert_awaited_once()
    call = record_result.await_args
    assert call is not None
    assert call.kwargs["vectorization"] == {
        "chunk_count": 1,
        "estimated_input_tokens": 1,
        "http_status": 429,
        "attempt_count": 5,
        "rate_limit_headers": {
            "retry-after": "4",
            "x-ratelimit-limit-requests": "120",
            "x-ratelimit-limit-tokens": "50000",
            "x-ratelimit-remaining-requests": "0",
            "x-ratelimit-remaining-tokens": "24000",
            "x-ratelimit-reset-requests": "2s",
            "x-ratelimit-reset-tokens": "1s",
        },
        "batch_count": 1,
        "failed_batch_index": 1,
        "failed_batch_chunk_count": 1,
        "failed_batch_estimated_input_tokens": 1,
        "completed_batches": 0,
    }
    diagnostic = call.kwargs["vectorization"]
    assert "Text" not in str(diagnostic)
    assert "private-key" not in str(diagnostic)
    assert "private-request-id" not in str(diagnostic)


@pytest.mark.anyio
async def test_closing_after_failed_document_marks_operation_interrupted(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    candidate = _candidate("drive-1", "item-1", "report.docx", "General")
    operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    request = httpx.Request("POST", "https://openai.example/v1/embeddings")
    response = httpx.Response(503, request=request)
    _async_method(vectorizer.vectorize).side_effect = httpx.HTTPStatusError(
        "embedding service unavailable", request=request, response=response
    )
    events = ingest_group_documents(
        "user-1",
        DocumentIngestRequest(
            "group-1",
            "policy-v1",
            include=(
                IngestionDriveSelector(drive_id="drive-1", paths=("General",), depth=2),
            ),
        ),
        drive_source,
        metadata_source,
        store,
        content_source,
        processor,
        vectorizer,
        vector_store,
        ingested_store,
        max_tokens=128,
    )

    async for event in events:
        if isinstance(event, DocumentProcessingFailed):
            break
    await events.aclose()

    _async_method(store.record_document_ingest_result).assert_awaited_once()
    _async_method(store.fail_group_operation).assert_awaited_once_with(
        operation_id, "request_interrupted", interrupted=True
    )


@pytest.mark.anyio
async def test_empty_chunk_result_is_failed_without_embedding_or_publication(
    drive_source: MagicMock,
    metadata_source: MagicMock,
    store: MagicMock,
    content_source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
    refresh_metadata: MagicMock,
) -> None:
    content_source.download.return_value = SourceFile("file.docx", b"content")
    candidate = _candidate("drive-1", "item-1", "blank.docx", "General")
    metadata_operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    metadata_events: list[object] = [MetadataGroupIngestStarted(metadata_operation_id)]
    metadata_events.extend(
        MetadataDrivePublished(drive_id, UUID(int=index + 1), 0)
        for index, drive_id in enumerate(metadata_drive_ids)
    )
    metadata_events.append(MetadataRefreshRunResult(0, (), ()))

    def provide_metadata_events(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[object]:
        return _metadata_events(tuple(metadata_events))

    refresh_metadata.side_effect = provide_metadata_events
    store.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    _async_method(processor.process).return_value = ProcessedContent(
        sections=(ProseSection(filename="blank.docx", markdown=""),),
        chunks=(),
    )

    events = [
        event
        async for event in ingest_group_documents(
            "user-1",
            DocumentIngestRequest(
                "group-1",
                "policy-v1",
                include=(
                    IngestionDriveSelector(
                        drive_id="drive-1", paths=("General",), depth=2
                    ),
                ),
            ),
            drive_source,
            metadata_source,
            store,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ]

    failures = [
        event for event in events if isinstance(event, DocumentProcessingFailed)
    ]
    assert len(failures) == 1
    assert failures[0].stage == "chunking"
    assert "No readable text" in failures[0].detail
    assert _async_method(vectorizer.vectorize).await_count == 0
    assert _async_method(vector_store.publish).await_count == 0
    assert _async_method(ingested_store.mark_ingested).await_count == 0
