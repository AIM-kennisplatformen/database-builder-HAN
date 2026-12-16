from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import replace
from functools import partial
from typing import cast
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import anyio
import httpx
import pytest

from domain.exceptions.document_ingest_errors import (
    EmbeddingRequestFailure,
    QdrantUploadFailure,
)
from domain.exceptions.metadata_ingest_errors import MetadataSourceError
from domain.models.documents.content_preparation import (
    IngestedDocument,
    PreparedChunk,
    ProcessedContent,
    ProseSection,
    SourceFile,
)
from domain.models.documents.ingestion.events import (
    DocumentIngestionCompleted,
    DocumentProcessingCompleted,
    DocumentProcessingFailed,
    DocumentProcessingStarted,
    IngestionStarted,
)
from domain.models.documents.ingestion.models import (
    DocumentIngestRequest,
    DocumentProcessingCandidate,
    DocumentProcessingState,
    IngestionDriveSelector,
    ProcessingOutcome,
    ProcessingStatus,
)
from domain.models.documents.ingestion.operation import DocumentDiscoverySummary
from domain.ports.documents.group_drive_source import GroupDriveLocation
from domain.ports.documents.writer import DocumentFileClaim
from domain.use_cases.document_ingestion.ingest import ingest_documents
from infrastructure.shared.async_operations import AsyncOperationsAnyIO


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


async def _locations(
    drive_ids: tuple[str, ...], _group_id: str
) -> AsyncGenerator[GroupDriveLocation]:
    for drive_id in drive_ids:
        yield GroupDriveLocation(drive_id)


@pytest.mark.anyio
async def test_exact_file_selector_scans_parent_and_selects_only_named_file(
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    source.download.return_value = SourceFile("file.docx", b"content")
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
    source.stream_group_drive_locations.side_effect = partial(
        _locations, metadata_drive_ids
    )
    writer.inventory.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in candidates if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    writer.claim_file.side_effect = partial(_claim, candidates)
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(
            IngestionDriveSelector(drive_id="drive-1", paths=("General/testing.docx",)),
        ),
    )
    async with aclosing(
        ingest_documents(
            AsyncOperationsAnyIO(),
            "user-1",
            request,
            source,
            writer,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ) as ingestion_events:
        events = [event async for event in ingestion_events]
    included = source.scan_metadata.await_args_list[0].args[1].include_rules[0]
    assert source.scan_metadata.await_args_list[0].args[0] == "drive-1"
    assert included.path == "general"
    assert included.extensions == ("docx",)
    completed = [
        event for event in events if isinstance(event, DocumentProcessingCompleted)
    ]
    assert [(event.drive_id, event.item_id) for event in completed] == [
        ("drive-1", "wanted")
    ]
    _async_method(source.download).assert_awaited_once_with(
        "user-1", "drive-1", "wanted", "testing.docx"
    )
    assert isinstance(events[-1], DocumentIngestionCompleted)
    assert events[-1].selected_count == 1


@pytest.mark.anyio
async def test_unscoped_ingestion_captures_paths_and_counts_only_depth_matches(
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    source.download.return_value = SourceFile("file.docx", b"content")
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
    source.stream_group_drive_locations.side_effect = partial(
        _locations, metadata_drive_ids
    )
    writer.inventory.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in candidates if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    writer.claim_file.side_effect = partial(_claim, candidates)
    async with aclosing(
        ingest_documents(
            AsyncOperationsAnyIO(),
            "user-1",
            DocumentIngestRequest("group-1", "policy-v1"),
            source,
            writer,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ) as ingestion_events:
        events = [event async for event in ingestion_events]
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
async def test_failed_candidate_is_retried_by_default_at_unchanged_version(
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    source.download.return_value = SourceFile("file.docx", b"content")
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
    metadata_drive_ids = ("drive-1",)
    source.stream_group_drive_locations.side_effect = partial(
        _locations, metadata_drive_ids
    )
    writer.inventory.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    writer.claim_file.side_effect = partial(_claim, (candidate,))
    async with aclosing(
        ingest_documents(
            AsyncOperationsAnyIO(),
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
            source,
            writer,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ) as ingestion_events:
        events = [event async for event in ingestion_events]
    completed = [
        event for event in events if isinstance(event, DocumentProcessingCompleted)
    ]
    assert [event.item_id for event in completed] == ["retry-me"]
    _async_method(source.download).assert_awaited_once_with(
        "user-1", "drive-1", "retry-me", "report.docx"
    )


@pytest.mark.anyio
async def test_candidates_are_collected_before_sequential_file_processing(
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    store_mock = writer
    processor_mock = processor
    vectorizer_mock = vectorizer
    vector_store_mock = vector_store
    ingested_store_mock = ingested_store
    candidates = (
        _candidate("drive-1", "item-1", "first.docx", "General"),
        _candidate("drive-1", "item-2", "second.docx", "General"),
    )
    metadata_drive_ids = ("drive-1",)
    source.stream_group_drive_locations.side_effect = partial(
        _locations, metadata_drive_ids
    )
    writer.inventory.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in candidates if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    writer.claim_file.side_effect = partial(_claim, candidates)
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
        _operation_id: UUID,
        _selections: tuple[object, ...],
        _summary: DocumentDiscoverySummary,
    ) -> None:
        calls.append("record-selection")

    async def record_outcome(*_args: object, **_kwargs: object) -> None:
        calls.append("record-outcome")

    _async_method(
        store_mock.inventory.query_visible_document_candidates
    ).side_effect = query_candidates
    _async_method(source.download).side_effect = download
    _async_method(processor_mock.process).side_effect = process
    _async_method(vectorizer_mock.vectorize).side_effect = embed
    _async_method(vector_store_mock.publish).side_effect = publish
    _async_method(ingested_store_mock.mark_ingested).side_effect = mark_ingested
    _async_method(store_mock.start_processing).side_effect = record_selections
    _async_method(store_mock.record_file_outcome).side_effect = record_outcome
    async with aclosing(
        ingest_documents(
            AsyncOperationsAnyIO(),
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
            source,
            writer,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ) as ingestion_events:
        events = [event async for event in ingestion_events]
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
async def test_later_qdrant_batch_failure_persists_safe_upload_diagnostics(
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    source.download.return_value = SourceFile("file.docx", b"content")
    candidate = _candidate("drive-1", "item-qdrant", "large.docx", "General")
    metadata_drive_ids = ("drive-1",)
    source.stream_group_drive_locations.side_effect = partial(
        _locations, metadata_drive_ids
    )
    writer.inventory.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    writer.claim_file.side_effect = partial(_claim, (candidate,))
    chunks = tuple(
        PreparedChunk(f"sensitive-text-{index}", 1, "large.docx")
        for index in range(130)
    )
    _async_method(processor.process).return_value = ProcessedContent(
        sections=(ProseSection(filename="large.docx", markdown="Text"),), chunks=chunks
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
    async with aclosing(
        ingest_documents(
            AsyncOperationsAnyIO(),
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
            source,
            writer,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ) as ingestion_events:
        events = [event async for event in ingestion_events]
    failed = [event for event in events if isinstance(event, DocumentProcessingFailed)]
    assert len(failed) == 1
    assert failed[0].stage == "vector_store"
    assert failed[0].detail
    assert "sensitive-text" not in failed[0].detail
    assert "private-qdrant-key" not in failed[0].detail
    operation_call = _async_method(writer.record_file_outcome).await_args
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
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    source.download.return_value = SourceFile("file.docx", b"content")
    candidate = _candidate("drive-1", "item-429", "large.docx", "General")
    metadata_drive_ids = ("drive-1",)
    source.stream_group_drive_locations.side_effect = partial(
        _locations, metadata_drive_ids
    )
    writer.inventory.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    writer.claim_file.side_effect = partial(_claim, (candidate,))
    chunks = tuple(
        PreparedChunk(f"chunk-{index}", 1000 if index < 64 else 100, "large.docx")
        for index in range(130)
    )
    _async_method(processor.process).return_value = ProcessedContent(
        sections=(ProseSection(filename="large.docx", markdown="Text"),), chunks=chunks
    )
    batch_number = 0

    async def vectorize(texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        nonlocal batch_number
        batch_number += 1
        if batch_number == 3:
            raise EmbeddingRequestFailure(
                429, 5, {"retry-after": "203", "x-ratelimit-reset-tokens": "263s"}
            )
        return tuple((float(int(text.removeprefix("chunk-"))),) for text in texts)

    _async_method(vectorizer.vectorize).side_effect = vectorize
    async with aclosing(
        ingest_documents(
            AsyncOperationsAnyIO(),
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
            source,
            writer,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ) as ingestion_events:
        events = [event async for event in ingestion_events]
    failed = [event for event in events if isinstance(event, DocumentProcessingFailed)]
    assert len(failed) == 1
    assert failed[0].stage == "vectorization"
    assert _async_method(vectorizer.vectorize).await_count == 3
    _async_method(vector_store.publish).assert_not_awaited()
    call = _async_method(writer.record_file_outcome).await_args
    assert call is not None
    assert call.kwargs["vectorization"] == {
        "chunk_count": 130,
        "estimated_input_tokens": 70600,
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
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    source.download.return_value = SourceFile("file.docx", b"content")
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
    metadata_drive_ids = ("drive-1",)
    source.stream_group_drive_locations.side_effect = partial(
        _locations, metadata_drive_ids
    )
    writer.inventory.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in candidates if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    writer.claim_file.side_effect = partial(_claim, candidates)
    _async_method(ingested_store_mock.mark_ingested).side_effect = [
        RuntimeError("TypeDB unavailable"),
        None,
    ]
    async with aclosing(
        ingest_documents(
            AsyncOperationsAnyIO(),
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
            source,
            writer,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ) as ingestion_events:
        events = [event async for event in ingestion_events]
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
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    source.download.return_value = SourceFile("file.docx", b"content")
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    ingested_store_mock = ingested_store
    vector_store_mock = vector_store
    candidate = _candidate("drive-1", "item-1", "report.docx", "General")
    metadata_drive_ids = ("drive-1",)
    source.stream_group_drive_locations.side_effect = partial(
        _locations, metadata_drive_ids
    )
    writer.inventory.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    writer.claim_file.side_effect = partial(_claim, (candidate,))
    _async_method(processor.process).return_value = ProcessedContent(
        sections=(ProseSection(filename="report.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "report.docx", page_number=7),),
    )
    async with aclosing(
        ingest_documents(
            AsyncOperationsAnyIO(),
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
            source,
            writer,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ) as ingestion_events:
        _ = [event async for event in ingestion_events]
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
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    candidate = _candidate("drive-1", "item-1", "report.docx", "General")
    metadata_drive_ids = ("drive-1",)
    source.stream_group_drive_locations.side_effect = partial(
        _locations, metadata_drive_ids
    )
    writer.inventory.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    writer.claim_file.side_effect = partial(_claim, (candidate,))
    _async_method(source.download).side_effect = RuntimeError("Graph unavailable")
    async with aclosing(
        ingest_documents(
            AsyncOperationsAnyIO(),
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
            source,
            writer,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ) as ingestion_events:
        events = [event async for event in ingestion_events]
    failures = [
        event for event in events if isinstance(event, DocumentProcessingFailed)
    ]
    assert len(failures) == 1
    assert failures[0].stage == "download"
    assert failures[0].detail == "Graph unavailable"
    record_call = _async_method(writer.record_file_outcome).await_args
    assert record_call is not None
    assert record_call.kwargs.get("vectorization") is None
    assert _async_method(processor.process).await_count == 0
    assert _async_method(vectorizer.vectorize).await_count == 0
    assert _async_method(vector_store.publish).await_count == 0
    assert _async_method(ingested_store.mark_ingested).await_count == 0


@pytest.mark.anyio
async def test_vectorizer_failure_is_persisted_to_operation_file_run(
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    candidate = _candidate("drive-1", "item-1", "report.docx", "General")
    metadata_drive_ids = ("drive-1",)
    source.stream_group_drive_locations.side_effect = partial(
        _locations, metadata_drive_ids
    )
    writer.inventory.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    writer.claim_file.side_effect = partial(_claim, (candidate,))
    request = httpx.Request("POST", "https://openai.example/v1/embeddings")
    response = httpx.Response(503, request=request)
    _async_method(vectorizer.vectorize).side_effect = httpx.HTTPStatusError(
        "embedding service unavailable", request=request, response=response
    )
    async with aclosing(
        ingest_documents(
            AsyncOperationsAnyIO(),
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
            source,
            writer,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ) as ingestion_events:
        events = [event async for event in ingestion_events]
    failed = [event for event in events if isinstance(event, DocumentProcessingFailed)]
    assert len(failed) == 1
    assert failed[0].stage == "vectorization"
    assert "503" in failed[0].detail or "unavailable" in failed[0].detail
    started = _async_method(writer.start_processing).await_args
    assert started is not None
    assert started.args[0] == UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    assert [(item.drive_id, item.item_id) for item in started.args[1]] == [
        ("drive-1", "item-1")
    ]
    _async_method(writer.record_file_outcome).assert_awaited_once_with(
        UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f"),
        "drive-1",
        "item-1",
        "failed",
        failure_stage="vectorization",
        failure_detail=failed[0].detail,
        vectorization=None,
        vector_store=None,
        update_processing_state=True,
    )
    _async_method(writer.finish_ingestion).assert_awaited_once_with(
        UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f"), 1, 0, 1
    )


@pytest.mark.anyio
async def test_rate_limit_failure_persists_safe_vectorization_diagnostics(
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    candidate = _candidate("drive-1", "item-429", "report.docx", "General")
    metadata_drive_ids = ("drive-1",)
    source.stream_group_drive_locations.side_effect = partial(
        _locations, metadata_drive_ids
    )
    writer.inventory.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    writer.claim_file.side_effect = partial(_claim, (candidate,))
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
    async with aclosing(
        ingest_documents(
            AsyncOperationsAnyIO(),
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
            source,
            writer,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ) as ingestion_events:
        _ = [event async for event in ingestion_events]
    record_result = _async_method(writer.record_file_outcome)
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
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    source.download.return_value = SourceFile("file.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="file.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "file.docx", page_number=2),),
    )
    candidate = _candidate("drive-1", "item-1", "report.docx", "General")
    operation_id = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    metadata_drive_ids = ("drive-1",)
    source.stream_group_drive_locations.side_effect = partial(
        _locations, metadata_drive_ids
    )
    writer.inventory.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    writer.claim_file.side_effect = partial(_claim, (candidate,))
    request = httpx.Request("POST", "https://openai.example/v1/embeddings")
    response = httpx.Response(503, request=request)
    _async_method(vectorizer.vectorize).side_effect = httpx.HTTPStatusError(
        "embedding service unavailable", request=request, response=response
    )
    events = ingest_documents(
        AsyncOperationsAnyIO(),
        "user-1",
        DocumentIngestRequest(
            "group-1",
            "policy-v1",
            include=(
                IngestionDriveSelector(drive_id="drive-1", paths=("General",), depth=2),
            ),
        ),
        source,
        writer,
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
    _async_method(writer.record_file_outcome).assert_awaited_once()
    _async_method(writer.abort_ingestion).assert_awaited_once_with(
        operation_id,
        "request_interrupted",
        interrupted=True,
        summary=DocumentDiscoverySummary(0, (), ()),
    )


@pytest.mark.anyio
async def test_empty_chunk_result_is_failed_without_embedding_or_publication(
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    source.download.return_value = SourceFile("file.docx", b"content")
    candidate = _candidate("drive-1", "item-1", "blank.docx", "General")
    metadata_drive_ids = ("drive-1",)
    source.stream_group_drive_locations.side_effect = partial(
        _locations, metadata_drive_ids
    )
    writer.inventory.query_visible_document_candidates.side_effect = [
        tuple(candidate for candidate in (candidate,) if candidate.drive_id == drive_id)
        for drive_id in metadata_drive_ids
    ]
    writer.claim_file.side_effect = partial(_claim, (candidate,))
    _async_method(processor.process).return_value = ProcessedContent(
        sections=(ProseSection(filename="blank.docx", markdown=""),), chunks=()
    )
    async with aclosing(
        ingest_documents(
            AsyncOperationsAnyIO(),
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
            source,
            writer,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ) as ingestion_events:
        events = [event async for event in ingestion_events]
    failures = [
        event for event in events if isinstance(event, DocumentProcessingFailed)
    ]
    assert len(failures) == 1
    assert failures[0].stage == "chunking"
    assert "No readable text" in failures[0].detail
    assert _async_method(vectorizer.vectorize).await_count == 0
    assert _async_method(vector_store.publish).await_count == 0
    assert _async_method(ingested_store.mark_ingested).await_count == 0


@pytest.mark.anyio
async def test_closing_after_started_aborts_before_discovery(
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    async with aclosing(
        ingest_documents(
            AsyncOperationsAnyIO(),
            "user-1",
            DocumentIngestRequest("group-1", "policy-v1"),
            source,
            writer,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ) as events:
        assert isinstance(await anext(events), IngestionStarted)
    source.stream_user_groups.assert_not_called()
    writer.start_processing.assert_not_awaited()
    writer.abort_ingestion.assert_awaited_once_with(
        UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f"),
        "request_interrupted",
        interrupted=True,
        summary=None,
    )


@pytest.mark.anyio
async def test_cancelling_discovery_discards_staging_and_aborts(
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    scanning = anyio.Event()
    source.stream_group_drive_locations.side_effect = partial(_locations, ("drive-1",))

    async def scan(*_args: object, **_kwargs: object) -> None:
        scanning.set()
        await anyio.sleep_forever()

    source.scan_metadata.side_effect = scan

    async def consume() -> None:
        async with aclosing(
            ingest_documents(
                AsyncOperationsAnyIO(),
                "user-1",
                DocumentIngestRequest("group-1", "policy-v1"),
                source,
                writer,
                processor,
                vectorizer,
                vector_store,
                ingested_store,
                max_tokens=128,
            )
        ) as events:
            async for _ in events:
                pass

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(consume)
        await scanning.wait()
        tasks.cancel_scope.cancel()
    writer.inventory.discard_metadata_run.assert_awaited_once_with(UUID(int=1))
    writer.inventory.publish_metadata_drive.assert_not_awaited()
    writer.start_processing.assert_not_awaited()
    writer.abort_ingestion.assert_awaited_once_with(
        UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f"),
        "request_interrupted",
        interrupted=True,
        summary=None,
    )


@pytest.mark.anyio
async def test_retry_prepares_new_generation_after_uncommitted_postgres_failure(
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    candidate = _candidate("drive-1", "item-1", "guide.docx", "")
    source.stream_group_drive_locations.side_effect = partial(_locations, ("drive-1",))
    writer.inventory.query_visible_document_candidates.return_value = (candidate,)
    writer.claim_file.side_effect = partial(_claim, (candidate,))
    source.download.return_value = SourceFile("guide.docx", b"content")
    processor.process.return_value = ProcessedContent(
        (ProseSection(filename="guide.docx", markdown="Text"),),
        (PreparedChunk("Text", 1, "guide.docx"),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    writer.record_file_outcome.side_effect = [
        RuntimeError("PostgreSQL unavailable"),
        None,
    ]
    request = DocumentIngestRequest("group-1", "policy-v1")
    async with aclosing(
        ingest_documents(
            AsyncOperationsAnyIO(),
            "user-1",
            request,
            source,
            writer,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ) as events:
        assert isinstance(await anext(events), IngestionStarted)
        assert isinstance(await anext(events), DocumentProcessingStarted)
        with pytest.raises(RuntimeError, match="PostgreSQL unavailable"):
            await anext(events)
    published = ingested_store.mark_ingested.await_args.args[0]
    async with aclosing(
        ingest_documents(
            AsyncOperationsAnyIO(),
            "user-1",
            request,
            source,
            writer,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ) as events:
        results = [event async for event in events]
    assert isinstance(results[-1], DocumentIngestionCompleted)
    assert results[-1].succeeded_count == 1
    assert source.download.await_count == 2
    assert processor.process.await_count == 2
    assert vectorizer.vectorize.await_count == 2
    assert vector_store.publish.await_count == 2
    vector_store.discard.assert_awaited_once_with(
        "drive-1", "item-1", published.generation_id
    )
    replacement = ingested_store.mark_ingested.await_args.args[0]
    assert replacement.generation_id != published.generation_id
    assert ingested_store.mark_ingested.await_count == 2
    writer.abort_ingestion.assert_awaited_once()
    assert writer.record_file_outcome.await_count == 2
    assert writer.record_file_outcome.await_args.args[3] == ProcessingOutcome.SUCCEEDED
    assert (
        writer.record_file_outcome.await_args.kwargs["generation_id"]
        == replacement.generation_id
    )


def _claim(
    candidates: tuple[DocumentProcessingCandidate, ...],
    _operation_id: UUID,
    drive_id: str,
    item_id: str,
) -> DocumentFileClaim:
    return DocumentFileClaim(
        next(
            candidate
            for candidate in candidates
            if candidate.drive_id == drive_id and candidate.item_id == item_id
        )
    )


@pytest.mark.anyio
async def test_already_processed_after_discovery_completes_without_expensive_work(
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    discovered = _candidate("drive-1", "item-1", "guide.docx", "")
    fresh = replace(
        discovered,
        state=DocumentProcessingState(
            active_content_version="v1",
            active_policy_version="policy-v1",
            active_generation_id="generation-other",
            last_outcome=ProcessingOutcome.SUCCEEDED,
        ),
    )
    source.stream_group_drive_locations.side_effect = partial(_locations, ("drive-1",))
    writer.inventory.query_visible_document_candidates.return_value = (discovered,)
    writer.claim_file.return_value = DocumentFileClaim(fresh)
    async with aclosing(
        ingest_documents(
            AsyncOperationsAnyIO(),
            "user-1",
            DocumentIngestRequest("group-1", "policy-v1"),
            source,
            writer,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ) as events:
        results = [event async for event in events]
    completed = [
        event for event in results if isinstance(event, DocumentProcessingCompleted)
    ]
    assert len(completed) == 1
    assert completed[0].chunk_count == 0
    assert isinstance(results[-1], DocumentIngestionCompleted)
    assert results[-1].succeeded_count == 1
    source.get_content_version.assert_not_awaited()
    source.download.assert_not_awaited()
    processor.process.assert_not_awaited()
    vectorizer.vectorize.assert_not_awaited()
    vector_store.publish.assert_not_awaited()
    writer.record_file_outcome.assert_awaited_once_with(
        UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f"),
        "drive-1",
        "item-1",
        ProcessingOutcome.SUCCEEDED,
        update_processing_state=False,
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("stale_at_claim", "live_version", "response_status", "active_version"),
    [
        (True, None, None, None),
        (False, "content-v2", None, None),
        (False, None, None, None),
        (False, None, 404, None),
        (False, None, 403, None),
        (False, "content-v2", None, "content-v2"),
    ],
)
async def test_stale_source_preserves_processing_state_and_never_publishes(
    stale_at_claim: bool,
    live_version: str | None,
    response_status: int | None,
    active_version: str | None,
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    candidate = _candidate("drive-1", "item-1", "guide.docx", "")
    source.stream_group_drive_locations.side_effect = partial(_locations, ("drive-1",))
    writer.inventory.query_visible_document_candidates.return_value = (candidate,)
    writer.claim_file.return_value = DocumentFileClaim(
        None if stale_at_claim else candidate
    )
    source.get_content_version.return_value = live_version
    if active_version is not None:
        candidate = replace(
            candidate,
            state=DocumentProcessingState(
                active_content_version=active_version,
                active_policy_version="policy-v1",
                active_generation_id="generation-newer",
            ),
        )
        writer.claim_file.return_value = DocumentFileClaim(candidate)
    if response_status is not None:
        source.get_content_version.side_effect = MetadataSourceError(
            response_status, "File no longer accessible"
        )
    source.download.return_value = SourceFile("guide.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="guide.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "guide.docx"),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    async with aclosing(
        ingest_documents(
            AsyncOperationsAnyIO(),
            "user-1",
            DocumentIngestRequest("group-1", "policy-v1"),
            source,
            writer,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ) as events:
        results = [event async for event in events]
    failed = [event for event in results if isinstance(event, DocumentProcessingFailed)]
    assert len(failed) == 1
    assert failed[0].stage == "source_changed"
    vector_store.publish.assert_not_awaited()
    ingested_store.mark_ingested.assert_not_awaited()
    assert (
        writer.record_file_outcome.await_args.kwargs["update_processing_state"] is False
    )
    if stale_at_claim:
        source.download.assert_not_awaited()
        source.get_content_version.assert_not_awaited()
    else:
        source.get_content_version.assert_awaited_once_with("drive-1", "item-1")
    if active_version is not None:
        source.download.assert_not_awaited()
        processor.process.assert_not_awaited()
        vectorizer.vectorize.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "force_mode", ["exact", "unchanged", "failed", "failed_status"]
)
async def test_claim_reselection_preserves_forced_processing_and_failed_retry(
    force_mode: str,
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    state = DocumentProcessingState(
        active_content_version="v1",
        active_policy_version="policy-v1",
        active_generation_id="generation-existing",
        last_outcome=ProcessingOutcome.FAILED
        if force_mode in {"failed", "failed_status"}
        else ProcessingOutcome.SUCCEEDED,
    )
    candidate = _candidate("drive-1", "item-1", "guide.docx", "", state=state)
    include = ()
    if force_mode == "exact":
        include = (IngestionDriveSelector("drive-1", paths=("guide.docx",)),)
    elif force_mode == "failed_status":
        include = (
            IngestionDriveSelector("drive-1", statuses=(ProcessingStatus.FAILED,)),
        )
    elif force_mode == "unchanged":
        include = (
            IngestionDriveSelector("drive-1", statuses=(ProcessingStatus.UNCHANGED,)),
        )
    source.stream_group_drive_locations.side_effect = partial(_locations, ("drive-1",))
    writer.inventory.query_visible_document_candidates.return_value = (candidate,)
    writer.claim_file.return_value = DocumentFileClaim(candidate)
    source.download.return_value = SourceFile("guide.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="guide.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "guide.docx"),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    async with aclosing(
        ingest_documents(
            AsyncOperationsAnyIO(),
            "user-1",
            DocumentIngestRequest("group-1", "policy-v1", include=include),
            source,
            writer,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ) as events:
        results = [event async for event in events]
    assert isinstance(results[-1], DocumentIngestionCompleted)
    assert results[-1].succeeded_count == 1
    source.download.assert_awaited_once()
    source.get_content_version.assert_awaited_once_with("drive-1", "item-1")
    vector_store.publish.assert_awaited_once()
    ingested_store.mark_ingested.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize("committed", [False, True])
async def test_cancelling_outcome_recording_checks_postgres_before_cleanup(
    committed: bool,
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    candidate = _candidate("drive-1", "item-1", "guide.docx", "")
    source.stream_group_drive_locations.side_effect = partial(_locations, ("drive-1",))
    writer.inventory.query_visible_document_candidates.return_value = (candidate,)
    writer.claim_file.return_value = DocumentFileClaim(candidate)
    source.download.return_value = SourceFile("guide.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="guide.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "guide.docx"),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)

    async def record(*_args: object, **_kwargs: object) -> None:
        cancellation.cancel()
        await anyio.lowlevel.checkpoint()

    writer.record_file_outcome.side_effect = record
    writer.is_generation_recorded.return_value = committed
    with anyio.CancelScope() as cancellation:
        async with aclosing(
            ingest_documents(
                AsyncOperationsAnyIO(),
                "user-1",
                DocumentIngestRequest("group-1", "policy-v1"),
                source,
                writer,
                processor,
                vectorizer,
                vector_store,
                ingested_store,
                max_tokens=128,
            )
        ) as events:
            async for _ in events:
                pass
    assert cancellation.cancelled_caught
    ingested_store.mark_ingested.assert_awaited_once()
    writer.record_file_outcome.assert_awaited_once()
    generation = vector_store.publish.await_args.args[0].generation_id
    writer.is_generation_recorded.assert_awaited_once_with(
        UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f"), "drive-1", "item-1", generation
    )
    if committed:
        vector_store.discard.assert_not_awaited()
    else:
        vector_store.discard.assert_awaited_once_with("drive-1", "item-1", generation)
    writer.abort_ingestion.assert_awaited_once()
    assert writer.abort_ingestion.await_args.kwargs["interrupted"] is True


@pytest.mark.anyio
@pytest.mark.parametrize("receipt", ["committed", "missing", "unavailable"])
async def test_uncertain_postgres_commit_preserves_only_potentially_active_points(
    receipt: str,
    source: MagicMock,
    writer: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    candidate = _candidate("drive-1", "item-1", "guide.docx", "")
    source.stream_group_drive_locations.side_effect = partial(_locations, ("drive-1",))
    writer.inventory.query_visible_document_candidates.return_value = (candidate,)
    writer.claim_file.return_value = DocumentFileClaim(candidate)
    source.download.return_value = SourceFile("guide.docx", b"content")
    processor.process.return_value = ProcessedContent(
        (ProseSection(filename="guide.docx", markdown="Text"),),
        (PreparedChunk("Text", 1, "guide.docx"),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)
    writer.record_file_outcome.side_effect = RuntimeError("Commit response lost")
    writer.is_generation_recorded.return_value = receipt == "committed"
    if receipt == "unavailable":
        writer.is_generation_recorded.side_effect = RuntimeError(
            "PostgreSQL unavailable"
        )
    async with aclosing(
        ingest_documents(
            AsyncOperationsAnyIO(),
            "user-1",
            DocumentIngestRequest("group-1", "policy-v1"),
            source,
            writer,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
        )
    ) as events:
        assert isinstance(await anext(events), IngestionStarted)
        assert isinstance(await anext(events), DocumentProcessingStarted)
        if receipt == "committed":
            assert isinstance(await anext(events), DocumentProcessingCompleted)
            assert isinstance(await anext(events), DocumentIngestionCompleted)
        else:
            with pytest.raises(RuntimeError, match="Commit response lost"):
                await anext(events)
    generation_id = vector_store.publish.await_args.args[0].generation_id
    writer.is_generation_recorded.assert_awaited_once_with(
        UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f"),
        "drive-1",
        "item-1",
        generation_id,
    )
    assert writer.record_file_outcome.await_args.kwargs["chunk_count"] == 1
    if receipt == "missing":
        vector_store.discard.assert_awaited_once_with(
            "drive-1", "item-1", generation_id
        )
    else:
        vector_store.discard.assert_not_awaited()
    if receipt == "committed":
        writer.abort_ingestion.assert_not_awaited()
    else:
        writer.abort_ingestion.assert_awaited_once()
