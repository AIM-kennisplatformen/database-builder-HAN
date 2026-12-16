"""Own the complete document ingestion operation."""

from collections.abc import AsyncGenerator
from uuid import UUID

from domain.exceptions.document_ingest_errors import DocumentStageFailure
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
    ProcessingOutcome,
    PublishedDocumentGeneration,
)
from domain.models.documents.ingestion.operation import DocumentDiscoverySummary
from domain.ports.async_operations import AsyncOperations
from domain.ports.documents.content_processor import ContentProcessor
from domain.ports.documents.content_source import DocumentContentSource
from domain.ports.documents.source import DocumentSource
from domain.ports.documents.vector_store import (
    DocumentVectorStore,
    IngestedDocumentStore,
)
from domain.ports.documents.vectorizer import DocumentVectorizer
from domain.ports.documents.writer import DocumentWriter
from domain.use_cases.document_ingestion.discovery import discover_documents
from domain.use_cases.document_ingestion.processing import (
    discard_failed_generation,
    process_document,
    verify_content_version,
)
from domain.use_cases.document_ingestion.selection import (
    build_candidate_path,
    select_candidates,
)


def _completed_event(
    request: DocumentIngestRequest,
    candidate: DocumentProcessingCandidate,
    index: int,
    total: int,
    chunk_count: int,
) -> DocumentProcessingCompleted:
    return DocumentProcessingCompleted(
        request.group_id,
        candidate.drive_id,
        candidate.item_id,
        candidate.name,
        build_candidate_path(candidate),
        index,
        total,
        chunk_count,
    )


async def _record_unprocessed_file(
    writer: DocumentWriter,
    operation_id: UUID,
    request: DocumentIngestRequest,
    candidate: DocumentProcessingCandidate,
    index: int,
    total: int,
    stage: str,
    detail: str,
) -> tuple[DocumentProcessingFailed, bool]:
    await writer.record_file_outcome(
        operation_id,
        candidate.drive_id,
        candidate.item_id,
        ProcessingOutcome.FAILED,
        failure_stage=stage,
        failure_detail=detail,
        update_processing_state=False,
    )
    return DocumentProcessingFailed(
        request.group_id,
        candidate.drive_id,
        candidate.item_id,
        candidate.name,
        build_candidate_path(candidate),
        index,
        total,
        stage,
        detail,
    ), False


async def _record_published_generation(
    runtime: AsyncOperations,
    writer: DocumentWriter,
    operation_id: UUID,
    candidate: DocumentProcessingCandidate,
    generation: PublishedDocumentGeneration,
    vector_store: DocumentVectorStore,
) -> None:
    """Activate in PostgreSQL and preserve points if commit is uncertain."""
    try:
        await writer.record_file_outcome(
            operation_id,
            candidate.drive_id,
            candidate.item_id,
            ProcessingOutcome.SUCCEEDED,
            generation_id=generation.generation_id,
            chunk_count=generation.chunk_count,
        )
    except BaseException as exc:
        is_recorded = False
        try:
            with runtime.shield():
                is_recorded = await writer.is_generation_recorded(
                    operation_id,
                    candidate.drive_id,
                    candidate.item_id,
                    generation.generation_id,
                )
        except Exception as lookup_error:
            exc.add_note(f"Could not verify PostgreSQL activation: {lookup_error}")
            raise exc from lookup_error
        if not is_recorded:
            await discard_failed_generation(
                runtime, exc, candidate, generation.generation_id, vector_store
            )
        if not is_recorded or not isinstance(exc, Exception):
            raise


async def _ingest_one_candidate(
    runtime: AsyncOperations,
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
    writer: DocumentWriter,
    max_tokens: int,
) -> tuple[DocumentProcessingCompleted | DocumentProcessingFailed, bool]:
    claim = await writer.claim_file(operation_id, candidate.drive_id, candidate.item_id)
    if claim is None:
        return await _record_unprocessed_file(
            writer,
            operation_id,
            request,
            candidate,
            index,
            total,
            "processing_conflict",
            "Document is already being processed by another operation",
        )
    fresh_candidate = claim.candidate
    if fresh_candidate is None:
        return await _record_unprocessed_file(
            writer,
            operation_id,
            request,
            candidate,
            index,
            total,
            "source_changed",
            "Document source changed or is no longer visible",
        )
    if fresh_candidate != candidate and not select_candidates(
        (fresh_candidate,), request
    ):
        await writer.record_file_outcome(
            operation_id,
            candidate.drive_id,
            candidate.item_id,
            ProcessingOutcome.SUCCEEDED,
            update_processing_state=False,
        )
        return _completed_event(request, fresh_candidate, index, total, 0), True
    candidate = fresh_candidate
    path = build_candidate_path(candidate)
    try:
        if (
            candidate.content_version is not None
            and candidate.state is not None
            and candidate.state.active_content_version is not None
            and candidate.state.active_content_version != candidate.content_version
        ):
            await verify_content_version(candidate, content_source)
        generation = await process_document(
            runtime,
            user_id,
            candidate,
            content_source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=max_tokens,
            processing_policy_version=request.processing_policy_version,
        )
    except Exception as exc:  # noqa: BLE001 - record the file failure and continue
        failure_stage = "processing"
        if isinstance(exc, DocumentStageFailure):
            failure_stage = exc.stage
        detail = str(exc)[:500]
        await writer.record_file_outcome(
            operation_id,
            candidate.drive_id,
            candidate.item_id,
            ProcessingOutcome.FAILED,
            failure_stage=failure_stage,
            failure_detail=detail,
            update_processing_state=failure_stage != "source_changed",
            vectorization=exc.vectorization
            if isinstance(exc, DocumentStageFailure)
            else None,
            vector_store=exc.vector_store
            if isinstance(exc, DocumentStageFailure)
            else None,
        )
        return DocumentProcessingFailed(
            request.group_id,
            candidate.drive_id,
            candidate.item_id,
            candidate.name,
            path,
            index,
            total,
            failure_stage,
            detail,
        ), False
    await _record_published_generation(
        runtime, writer, operation_id, candidate, generation, vector_store
    )
    return _completed_event(
        request, candidate, index, total, generation.chunk_count
    ), True


async def ingest_documents(
    runtime: AsyncOperations,
    user_id: str,
    request: DocumentIngestRequest,
    source: DocumentSource,
    writer: DocumentWriter,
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
    """Own one operation across discovery, selection, and file publication."""
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")
    operation_id: UUID | None = None
    summary: DocumentDiscoverySummary | None = None
    completed = False
    try:
        with runtime.shield():
            operation_id = await writer.begin_ingestion(user_id, request.group_id)
        assert operation_id is not None
        yield IngestionStarted(request.group_id, str(operation_id))
        discovery = await discover_documents(
            runtime, user_id, request, operation_id, source, writer.inventory
        )
        summary = discovery.summary
        selected = select_candidates(discovery.candidates, request)
        await writer.start_processing(
            operation_id, tuple(selection for _, selection in selected), summary
        )
        total = len(selected)
        succeeded = 0
        failed = 0
        for index, (candidate, _) in enumerate(selected, start=1):
            yield DocumentProcessingStarted(
                request.group_id,
                candidate.drive_id,
                candidate.item_id,
                candidate.name,
                build_candidate_path(candidate),
                index - 1,
                total,
            )
            event, was_succeeded = await _ingest_one_candidate(
                runtime,
                user_id,
                request,
                operation_id,
                candidate,
                index,
                total,
                source,
                processor,
                vectorizer,
                vector_store,
                ingested_store,
                writer,
                max_tokens,
            )
            succeeded += int(was_succeeded)
            failed += int(not was_succeeded)
            yield event
        with runtime.shield():
            await writer.finish_ingestion(operation_id, total, succeeded, failed)
            completed = True
        yield DocumentIngestionCompleted(
            request.group_id,
            str(operation_id),
            total,
            succeeded,
            failed,
            summary.skipped_drive_ids or (),
        )
    except BaseException as exc:
        if operation_id is not None and not completed:
            interrupted = not isinstance(exc, Exception)
            try:
                with runtime.shield():
                    await writer.abort_ingestion(
                        operation_id,
                        "request_interrupted"
                        if interrupted
                        else "document.ingestion_failed",
                        interrupted=interrupted,
                        summary=summary,
                    )
            except Exception as persistence_error:  # noqa: BLE001 - retain original failure
                exc.add_note(f"Failed to abort document ingestion: {persistence_error}")
        raise
