"""Collect refreshed candidates, then ingest their content one file at a time."""

from collections.abc import AsyncGenerator, Mapping
from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath
from typing import TypedDict
from uuid import UUID, uuid4

import anyio

from domain.exceptions.document_ingest_errors import (
    EmbeddingRequestFailure,
    QdrantUploadFailure,
)
from domain.models.documents.content_preparation import (
    DocumentIngestionCompleted,
    DocumentProcessingCompleted,
    DocumentProcessingFailed,
    DocumentProcessingStarted,
    EmbeddedChunk,
    IngestedDocument,
    IngestionStarted,
    PreparedChunk,
    SourceFile,
)
from domain.models.documents.document_ingestion import (
    DocumentFileIngestSelection,
    DocumentIngestRequest,
    DocumentProcessingCandidate,
    IngestionDriveSelector,
    ProcessingOutcome,
    ProcessingStatus,
    derive_processing_statuses,
    is_ingest_file_excluded,
    select_ingest_file,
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
from domain.use_cases.document_ingestion._selectors import (
    build_metadata_refresh_request,
    select_path_capture_drive_ids,
)
from domain.use_cases.document_ingestion.prepare_chunks import prepare_chunks
from domain.use_cases.metadata_refresh import (
    MetadataDrivePublished,
    MetadataDriveRefreshFailure,
    MetadataGroupIngestStarted,
    MetadataRefreshRunResult,
    refresh_group_metadata_per_drive,
)

_MAX_EMBEDDING_BATCH_CHUNKS = 64
_MAX_EMBEDDING_BATCH_TOKENS = 50_000


class _IngestFailureDiagnostics(TypedDict, total=False):
    vectorization: Mapping[str, object]
    vector_store: Mapping[str, object]


def _exact_file_path(path: str) -> bool:
    suffix = PurePosixPath(path.replace("\\", "/")).suffix.removeprefix(".")
    return suffix.casefold() in {"xlsx", "docx", "pdf", "md", "txt"}


def _normalized_path(path: str) -> str:
    return "/".join(
        part for part in path.replace("\\", "/").split("/") if part
    ).casefold()


def _candidate_path(candidate: DocumentProcessingCandidate) -> str:
    return "/".join(
        part for part in ((candidate.relative_path or ""), candidate.name) if part
    )


def _exact_matches(
    candidate: DocumentProcessingCandidate, drive_id: str, selected_path: str
) -> bool:
    return candidate.drive_id == drive_id and _normalized_path(
        _candidate_path(candidate)
    ) == _normalized_path(selected_path)


def _refresh_exact_path_selector(
    selector: IngestionDriveSelector, path: str
) -> IngestionDriveSelector:
    normalized = path.replace("\\", "/").strip("/")
    parent = str(PurePosixPath(normalized).parent)
    suffix = PurePosixPath(normalized).suffix.removeprefix(".").lower()
    extensions = tuple(
        sorted(set(selector.extensions) | ({suffix} if suffix else set()))
    )
    return IngestionDriveSelector(
        selector.drive_id,
        () if parent == "." else (parent,),
        extensions,
        selector.statuses,
        selector.depth,
    )


def _refresh_include_selector(
    selector: IngestionDriveSelector,
) -> tuple[IngestionDriveSelector, ...]:
    folder_paths = tuple(path for path in selector.paths if not _exact_file_path(path))
    exact_selectors = tuple(
        _refresh_exact_path_selector(selector, path)
        for path in selector.paths
        if _exact_file_path(path)
    )
    if folder_paths or not selector.paths:
        folder_selector = IngestionDriveSelector(
            selector.drive_id,
            folder_paths,
            selector.extensions,
            selector.statuses,
            selector.depth,
        )
        return exact_selectors + (folder_selector,)
    return exact_selectors


def _folder_paths_selector(
    selector: IngestionDriveSelector,
) -> IngestionDriveSelector | None:
    folder_paths = tuple(path for path in selector.paths if not _exact_file_path(path))
    if selector.paths and not folder_paths:
        return None
    return IngestionDriveSelector(
        selector.drive_id,
        folder_paths,
        selector.extensions,
        selector.statuses,
        selector.depth,
    )


def _folder_path_selectors(
    selectors: tuple[IngestionDriveSelector, ...],
) -> tuple[IngestionDriveSelector, ...]:
    folder_selectors: list[IngestionDriveSelector] = []
    for selector in selectors:
        folder_selector = _folder_paths_selector(selector)
        if folder_selector is not None:
            folder_selectors.append(folder_selector)
    return tuple(folder_selectors)


def _refresh_request(request: DocumentIngestRequest) -> DocumentIngestRequest:
    """Broaden exact file selectors to their parent folder for metadata scanning."""
    refreshed = tuple(
        refreshed_selector
        for selector in request.include
        for refreshed_selector in _refresh_include_selector(selector)
    )
    return DocumentIngestRequest(
        request.group_id,
        request.processing_policy_version,
        refreshed,
    )


def _folder_selection_request(request: DocumentIngestRequest) -> DocumentIngestRequest:
    include = _folder_path_selectors(request.include)
    exclude = _folder_path_selectors(request.exclude)
    return DocumentIngestRequest(
        request.group_id,
        request.processing_policy_version,
        include,
        exclude,
    )


def _select_explicit_file(
    candidate: DocumentProcessingCandidate,
    request: DocumentIngestRequest,
    folder_request: DocumentIngestRequest,
) -> DocumentFileIngestSelection | None:
    new_candidate = replace(candidate, state=None)
    selection = select_ingest_file(candidate=new_candidate, request=folder_request)
    if selection is not None:
        return selection
    if candidate.relative_path is None:
        return None
    inclusion_request = DocumentIngestRequest(
        request.group_id,
        request.processing_policy_version,
        include=(
            IngestionDriveSelector(
                candidate.drive_id,
                (candidate.relative_path,),
            ),
        ),
    )
    if is_ingest_file_excluded(candidate=new_candidate, request=request):
        return None
    return select_ingest_file(candidate=new_candidate, request=inclusion_request)


def _select_candidate(
    candidate: DocumentProcessingCandidate,
    request: DocumentIngestRequest,
    folder_request: DocumentIngestRequest,
    exact_includes: tuple[tuple[str, str], ...],
    exact_excludes: tuple[tuple[str, str], ...],
    has_folder_includes: bool,
    has_unscoped_include: bool,
) -> tuple[DocumentProcessingCandidate, DocumentFileIngestSelection] | None:
    if any(
        _exact_matches(candidate, drive_id, path) for drive_id, path in exact_excludes
    ):
        return None
    exact_include = any(
        _exact_matches(candidate, drive_id, path) for drive_id, path in exact_includes
    )
    if (
        exact_includes
        and not exact_include
        and not has_folder_includes
        and not has_unscoped_include
    ):
        return None
    retry_failed = ProcessingStatus.FAILED in derive_processing_statuses(
        candidate, request.processing_policy_version
    )
    if exact_include:
        selection = _select_explicit_file(candidate, request, folder_request)
    else:
        selection = select_ingest_file(
            candidate=replace(candidate, state=None) if retry_failed else candidate,
            request=folder_request,
        )
    if selection is None:
        return None
    return candidate, selection


def _select_candidates(
    candidates: tuple[DocumentProcessingCandidate, ...],
    request: DocumentIngestRequest,
) -> tuple[tuple[DocumentProcessingCandidate, DocumentFileIngestSelection], ...]:
    folder_request = _folder_selection_request(request)
    exact_includes = tuple(
        (selector.drive_id, path)
        for selector in request.include
        for path in selector.paths
        if _exact_file_path(path)
    )
    exact_excludes = tuple(
        (selector.drive_id, path)
        for selector in request.exclude
        for path in selector.paths
        if _exact_file_path(path)
    )
    selected: list[tuple[DocumentProcessingCandidate, DocumentFileIngestSelection]] = []
    has_folder_includes = any(
        not _exact_file_path(path)
        for selector in request.include
        for path in selector.paths
    )
    has_unscoped_include = any(not selector.paths for selector in request.include)
    for candidate in candidates:
        selected_candidate = _select_candidate(
            candidate,
            request,
            folder_request,
            exact_includes,
            exact_excludes,
            has_folder_includes,
            has_unscoped_include,
        )
        if selected_candidate is not None:
            selected.append(selected_candidate)
    return tuple(selected)


class DocumentStageFailure(Exception):
    """Keep the failing per-document stage with the original cause."""

    def __init__(
        self,
        stage: str,
        cause: Exception,
        *,
        vectorization: Mapping[str, object] | None = None,
        vector_store: Mapping[str, object] | None = None,
    ) -> None:
        super().__init__(str(cause).strip() or type(cause).__name__)
        self.stage: str = stage
        self.cause: Exception = cause
        self.vectorization: Mapping[str, object] | None = vectorization
        self.vector_store: Mapping[str, object] | None = vector_store


def _failure_stage(exc: Exception, fallback: str) -> str:
    if isinstance(exc, DocumentStageFailure):
        return exc.stage
    return fallback


async def _record_ingest_failure(
    store: CombinedDocumentRefreshStore,
    operation_id: UUID,
    candidate: DocumentProcessingCandidate,
    failure_stage: str,
    detail: str,
    vectorization: Mapping[str, object] | None,
    vector_store: Mapping[str, object] | None,
) -> None:
    diagnostics: _IngestFailureDiagnostics = {}
    if vectorization is not None:
        diagnostics["vectorization"] = vectorization
    if vector_store is not None:
        diagnostics["vector_store"] = vector_store
    try:
        await store.record_document_ingest_result(
            operation_id,
            candidate.drive_id,
            candidate.item_id,
            "failed",
            failure_stage=failure_stage,
            failure_detail=detail,
            **diagnostics,
        )
    except Exception as operation_error:
        raise RuntimeError(
            f"Failed to persist document ingestion result: {operation_error}"
        ) from operation_error


@dataclass
class _MetadataRefreshState:
    operation_id: UUID | None = None
    candidates: list[DocumentProcessingCandidate] = field(default_factory=list)
    skipped_drive_ids: list[str] = field(default_factory=list)


async def _refresh_metadata_candidates(
    user_id: str,
    request: DocumentIngestRequest,
    drive_source: GroupDriveSource,
    metadata_source: DocumentRefreshSource,
    store: CombinedDocumentRefreshStore,
    state: _MetadataRefreshState,
) -> AsyncGenerator[IngestionStarted]:
    refreshed_request = _refresh_request(request)
    events = refresh_group_metadata_per_drive(
        user_id,
        build_metadata_refresh_request(refreshed_request),
        drive_source,
        metadata_source,
        store,
        validation_include_drive_ids=frozenset(
            selector.drive_id for selector in request.include
        ),
        validation_exclude_drive_ids=frozenset(
            selector.drive_id for selector in request.exclude
        ),
        capture_relative_paths_drive_ids=select_path_capture_drive_ids(
            refreshed_request
        ),
        capture_relative_paths_for_all=True,
    )
    try:
        async for event in events:
            match event:
                case MetadataGroupIngestStarted(operation_id=started_id):
                    state.operation_id = started_id
                    yield IngestionStarted(request.group_id, str(started_id))
                case MetadataDrivePublished():
                    state.candidates.extend(
                        await store.query_visible_document_candidates(
                            user_id, event.drive_id, event.metadata_run_id
                        )
                    )
                case MetadataDriveRefreshFailure(outcome_status="skipped"):
                    state.skipped_drive_ids.append(event.drive_id)
                case MetadataRefreshRunResult(skipped_drive_ids=drive_ids):
                    state.skipped_drive_ids.extend(drive_ids)
                case _:
                    continue
    finally:
        await events.aclose()


async def _ingest_one_candidate(
    user_id: str,
    request: DocumentIngestRequest,
    operation_id: UUID,
    candidate: DocumentProcessingCandidate,
    index: int,
    total: int,
    content_source: DocumentContentSource,
    processor: ContentProcessor,
    vectorizer: DocumentVectorizer,
    vector_store: DocumentVectorStore,
    ingested_store: IngestedDocumentStore,
    store: CombinedDocumentRefreshStore,
    max_tokens: int,
) -> tuple[DocumentProcessingCompleted | DocumentProcessingFailed, bool]:
    path = _candidate_path(candidate)
    stage = "download"
    try:
        source = await content_source.download(
            user_id, candidate.drive_id, candidate.item_id, candidate.name
        )
        stage = "processing"
        chunk_count = await _process_candidate(
            candidate,
            source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens,
        )
        stage = "outcome"
        await store.record_document_processing_outcome(
            candidate.drive_id,
            candidate.item_id,
            candidate.content_version,
            request.processing_policy_version,
            ProcessingOutcome.SUCCEEDED,
        )
    except Exception as exc:  # noqa: BLE001 - continue with the next document
        failure_stage = _failure_stage(exc, stage)
        detail = str(exc)[:500]
        vectorization = None
        vector_store_diagnostics = None
        if isinstance(exc, DocumentStageFailure):
            vectorization = exc.vectorization
            vector_store_diagnostics = exc.vector_store
        await _record_ingest_failure(
            store,
            operation_id,
            candidate,
            failure_stage,
            detail,
            vectorization,
            vector_store_diagnostics,
        )
        try:
            await store.record_document_processing_outcome(
                candidate.drive_id,
                candidate.item_id,
                candidate.content_version,
                request.processing_policy_version,
                ProcessingOutcome.FAILED,
                failure_stage=failure_stage,
                failure_detail=str(exc)[:500],
            )
        except Exception as outcome_error:  # noqa: BLE001 - report persistence failure
            detail = f"{detail[:400]}; outcome persistence failed: {str(outcome_error)[:100]}"
        return (
            DocumentProcessingFailed(
                request.group_id,
                candidate.drive_id,
                candidate.item_id,
                candidate.name,
                path,
                index,
                total,
                failure_stage,
                detail,
            ),
            False,
        )

    try:
        await store.record_document_ingest_result(
            operation_id, candidate.drive_id, candidate.item_id, "succeeded"
        )
    except Exception as operation_error:
        raise RuntimeError(
            f"Failed to persist document ingestion result: {operation_error}"
        ) from operation_error
    return (
        DocumentProcessingCompleted(
            request.group_id,
            candidate.drive_id,
            candidate.item_id,
            candidate.name,
            path,
            index,
            total,
            chunk_count,
        ),
        True,
    )


async def _ingest_selected_candidates(
    user_id: str,
    request: DocumentIngestRequest,
    operation_id: UUID,
    selected: tuple[
        tuple[DocumentProcessingCandidate, DocumentFileIngestSelection], ...
    ],
    skipped_drive_ids: tuple[str, ...],
    store: CombinedDocumentRefreshStore,
    content_source: DocumentContentSource,
    processor: ContentProcessor,
    vectorizer: DocumentVectorizer,
    vector_store: DocumentVectorStore,
    ingested_store: IngestedDocumentStore,
    max_tokens: int,
) -> AsyncGenerator[
    DocumentProcessingStarted
    | DocumentProcessingCompleted
    | DocumentProcessingFailed
    | DocumentIngestionCompleted
]:
    total = len(selected)
    await store.begin_document_ingestion(operation_id, total)
    succeeded = 0
    failed = 0
    try:
        await store.record_document_ingest_selections(
            operation_id, tuple(selection for _, selection in selected)
        )
        for index, (candidate, _) in enumerate(selected, start=1):
            path = _candidate_path(candidate)
            yield DocumentProcessingStarted(
                request.group_id,
                candidate.drive_id,
                candidate.item_id,
                candidate.name,
                path,
                index - 1,
                total,
            )
            result, was_succeeded = await _ingest_one_candidate(
                user_id,
                request,
                operation_id,
                candidate,
                index,
                total,
                content_source,
                processor,
                vectorizer,
                vector_store,
                ingested_store,
                store,
                max_tokens,
            )
            if was_succeeded:
                succeeded += 1
            else:
                failed += 1
            yield result
        await store.finish_document_ingestion(operation_id, total, succeeded, failed)
    except BaseException as exc:
        interrupted = not isinstance(exc, Exception)
        try:
            with anyio.CancelScope(shield=True):
                await store.fail_group_operation(
                    operation_id,
                    "request_interrupted"
                    if interrupted
                    else "document.ingestion_failed",
                    interrupted=interrupted,
                )
        except Exception as persistence_error:  # noqa: BLE001 - preserve original error
            exc.add_note(
                f"Failed to persist interrupted document ingestion: {persistence_error}"
            )
        raise
    yield DocumentIngestionCompleted(
        request.group_id,
        str(operation_id),
        total,
        succeeded,
        failed,
        skipped_drive_ids,
    )


async def _process_candidate(
    candidate: DocumentProcessingCandidate,
    source: SourceFile,
    processor: ContentProcessor,
    vectorizer: DocumentVectorizer,
    vector_store: DocumentVectorStore,
    ingested_store: IngestedDocumentStore,
    max_tokens: int,
) -> int:
    try:
        chunks = await prepare_chunks(source, processor, max_tokens=max_tokens)
    except Exception as exc:
        raise DocumentStageFailure("chunking", exc) from exc
    usable_chunks = tuple(chunk for chunk in chunks if chunk.markdown.strip())
    if not usable_chunks:
        raise DocumentStageFailure(
            "chunking", ValueError("No readable text was produced for this document")
        )
    texts = tuple(chunk.markdown for chunk in usable_chunks)
    vectors = await _vectorize_chunks(usable_chunks, vectorizer)
    generation_id = str(uuid4())
    embedded = tuple(
        EmbeddedChunk(
            index=index,
            text=text,
            vector=vector,
            page_number=usable_chunks[index].page_number,
            sheet_name=usable_chunks[index].sheet_name,
        )
        for index, (text, vector) in enumerate(zip(texts, vectors, strict=True))
    )
    document = IngestedDocument(
        drive_id=candidate.drive_id,
        item_id=candidate.item_id,
        title=candidate.name,
        generation_id=generation_id,
        chunks=embedded,
    )
    await _publish_document_generation(
        candidate, document, generation_id, vector_store, ingested_store
    )
    return len(embedded)


async def _publish_document_generation(
    candidate: DocumentProcessingCandidate,
    document: IngestedDocument,
    generation_id: str,
    vector_store: DocumentVectorStore,
    ingested_store: IngestedDocumentStore,
) -> None:
    try:
        await vector_store.publish(document)
    except Exception as exc:
        await _discard_failed_generation(exc, candidate, generation_id, vector_store)
        diagnostics = exc.diagnostics if isinstance(exc, QdrantUploadFailure) else None
        raise DocumentStageFailure(
            "vector_store", exc, vector_store=diagnostics
        ) from exc
    try:
        await ingested_store.mark_ingested(document)
    except Exception as exc:
        await _discard_failed_generation(exc, candidate, generation_id, vector_store)
        raise DocumentStageFailure("typedb", exc) from exc


async def _discard_failed_generation(
    exc: Exception,
    candidate: DocumentProcessingCandidate,
    generation_id: str,
    vector_store: DocumentVectorStore,
) -> None:
    try:
        await vector_store.discard(candidate.drive_id, candidate.item_id, generation_id)
    except Exception as discard_error:  # noqa: BLE001 - preserve original failure
        exc.add_note(f"Failed to discard incomplete Qdrant generation: {discard_error}")


async def _vectorize_chunks(
    chunks: tuple[PreparedChunk, ...], vectorizer: DocumentVectorizer
) -> list[tuple[float, ...]]:
    batches = _embedding_batches(chunks)
    vectors: list[tuple[float, ...]] = []
    for batch_index, batch in enumerate(batches, start=1):
        try:
            batch_vectors = await vectorizer.vectorize(
                tuple(chunk.markdown for chunk in batch)
            )
        except Exception as exc:
            diagnostics = None
            if isinstance(exc, EmbeddingRequestFailure):
                diagnostics = {
                    "chunk_count": len(chunks),
                    "estimated_input_tokens": sum(
                        chunk.token_count for chunk in chunks
                    ),
                    "batch_count": len(batches),
                    "failed_batch_index": batch_index,
                    "failed_batch_chunk_count": len(batch),
                    "failed_batch_estimated_input_tokens": sum(
                        chunk.token_count for chunk in batch
                    ),
                    "completed_batches": batch_index - 1,
                    "http_status": exc.status_code,
                    "attempt_count": exc.attempt_count,
                    "rate_limit_headers": exc.rate_limit_headers,
                }
            raise DocumentStageFailure(
                "vectorization", exc, vectorization=diagnostics
            ) from exc
        if len(batch_vectors) != len(batch):
            raise DocumentStageFailure(
                "vectorization",
                ValueError(
                    "Vectorizer returned a different number of vectors than chunks"
                ),
            )
        vectors.extend(batch_vectors)
    return vectors


def _embedding_batches(
    chunks: tuple[PreparedChunk, ...],
) -> tuple[tuple[PreparedChunk, ...], ...]:
    batches: list[tuple[PreparedChunk, ...]] = []
    current: list[PreparedChunk] = []
    current_tokens = 0
    for chunk in chunks:
        if current and (
            len(current) >= _MAX_EMBEDDING_BATCH_CHUNKS
            or current_tokens + chunk.token_count > _MAX_EMBEDDING_BATCH_TOKENS
        ):
            batches.append(tuple(current))
            current = []
            current_tokens = 0
        current.append(chunk)
        current_tokens += chunk.token_count
        if len(current) >= _MAX_EMBEDDING_BATCH_CHUNKS:
            batches.append(tuple(current))
            current = []
            current_tokens = 0
    if current:
        batches.append(tuple(current))
    return tuple(batches)


async def ingest_group_documents(
    user_id: str,
    request: DocumentIngestRequest,
    drive_source: GroupDriveSource,
    metadata_source: DocumentRefreshSource,
    store: CombinedDocumentRefreshStore,
    content_source: DocumentContentSource,
    processor: ContentProcessor,
    vectorizer: DocumentVectorizer,
    vector_store: DocumentVectorStore,
    ingested_store: IngestedDocumentStore,
    *,
    max_tokens: int,
) -> AsyncGenerator[
    IngestionStarted
    | DocumentProcessingStarted
    | DocumentProcessingCompleted
    | DocumentProcessingFailed
    | DocumentIngestionCompleted
]:
    """Refresh metadata, collect exact candidates, then ingest each sequentially."""
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")
    state = _MetadataRefreshState()
    metadata_events = _refresh_metadata_candidates(
        user_id, request, drive_source, metadata_source, store, state
    )
    try:
        async for event in metadata_events:
            yield event
    finally:
        await metadata_events.aclose()
    if state.operation_id is None:
        raise RuntimeError("Metadata refresh ended without a run identifier")
    selected = _select_candidates(tuple(state.candidates), request)
    ingestion_events = _ingest_selected_candidates(
        user_id,
        request,
        state.operation_id,
        selected,
        tuple(dict.fromkeys(state.skipped_drive_ids)),
        store,
        content_source,
        processor,
        vectorizer,
        vector_store,
        ingested_store,
        max_tokens,
    )
    try:
        async for event in ingestion_events:
            yield event
    finally:
        await ingestion_events.aclose()
