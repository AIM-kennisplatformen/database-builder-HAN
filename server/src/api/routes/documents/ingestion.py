"""Document content ingestion endpoint."""

from collections.abc import AsyncGenerator
from typing import Annotated, ClassVar

import anyio
from fastapi import APIRouter, Depends, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, ConfigDict, Field

from api.errors import log_api_failure
from api.progress import ProgressEventLimiter
from api.routes.documents.error_mapping import MetadataErrorMapper
from api.routes.documents.metadata import (
    DriveMetadataSelectorBody,
)
from api.stream import StreamEvent, StreamEventKind, StreamLifecycle
from config import config
from dependencies import (
    ApplicationState,
    get_current_graph_user_id,
)
from domain.models.documents.content_preparation import (
    DocumentIngestionCompleted,
    DocumentProcessingCompleted,
    DocumentProcessingFailed,
    DocumentProcessingStarted,
    IngestionStarted,
)
from domain.models.documents.document_ingestion import (
    DocumentIngestRequest,
    IngestionDriveSelector,
)
from domain.use_cases.document_ingestion import ingest_group_documents

router = APIRouter()


class DocumentIngestionDriveSelectorBody(DriveMetadataSelectorBody):
    depth: int = Field(default=1, ge=1)


class DocumentIngestRequestBody(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    include: list[DocumentIngestionDriveSelectorBody] = Field(
        default_factory=list,
        description="Drive, folder, and file-type selectors; empty selects every drive",
    )
    exclude: list[DocumentIngestionDriveSelectorBody] = Field(
        default_factory=list,
        description="Drive, folder, and file-type exclusions",
    )


class DocumentIngestionEvent(BaseModel):
    group_id: str
    operation_id: str | None = None
    drive_id: str | None = None
    item_id: str | None = None
    title: str | None = None
    path: str | None = None
    processed_count: int | None = None
    total_count: int | None = None
    chunk_count: int | None = None
    succeeded_count: int | None = None
    failed_count: int | None = None
    skipped_drive_ids: list[str] | None = None
    stage: str | None = None
    error: str | None = None


def _event(event: object) -> StreamEvent:
    if isinstance(event, IngestionStarted):
        return StreamEvent(
            "started",
            DocumentIngestionEvent(
                group_id=event.group_id, operation_id=event.operation_id
            ),
            StreamEventKind.NON_TERMINAL,
        )
    if isinstance(event, DocumentProcessingStarted):
        return StreamEvent(
            "processing",
            DocumentIngestionEvent(
                group_id=event.group_id,
                drive_id=event.drive_id,
                item_id=event.item_id,
                title=event.title,
                path=event.path,
                processed_count=event.processed_count,
                total_count=event.total_count,
            ),
            StreamEventKind.NON_TERMINAL,
        )
    if isinstance(event, DocumentProcessingCompleted):
        return StreamEvent(
            "processed",
            DocumentIngestionEvent(
                group_id=event.group_id,
                drive_id=event.drive_id,
                item_id=event.item_id,
                title=event.title,
                path=event.path,
                processed_count=event.processed_count,
                total_count=event.total_count,
                chunk_count=event.chunk_count,
            ),
            StreamEventKind.NON_TERMINAL,
        )
    if isinstance(event, DocumentProcessingFailed):
        return StreamEvent(
            "failed",
            DocumentIngestionEvent(
                group_id=event.group_id,
                drive_id=event.drive_id,
                item_id=event.item_id,
                title=event.title,
                path=event.path,
                processed_count=event.processed_count,
                total_count=event.total_count,
                stage=event.stage,
                error="Document processing failed",
            ),
            StreamEventKind.NON_TERMINAL,
        )
    if isinstance(event, DocumentIngestionCompleted):
        return StreamEvent(
            "complete",
            DocumentIngestionEvent(
                group_id=event.group_id,
                operation_id=event.operation_id,
                processed_count=event.selected_count,
                total_count=event.selected_count,
                succeeded_count=event.succeeded_count,
                failed_count=event.failed_count,
                skipped_drive_ids=list(event.skipped_drive_ids),
            ),
            StreamEventKind.COMPLETE,
        )
    raise TypeError(f"Unexpected document ingestion event: {type(event).__name__}")


@router.post(
    "/groups/{group_id}/ingestion",
    response_class=EventSourceResponse,
    summary="Ingest selected documents from a member group's drives",
)
async def ingest_group_documents_endpoint(
    group_id: str,
    request: DocumentIngestRequestBody,
    http_request: Request,
    user_id: Annotated[str, Depends(get_current_graph_user_id)],
) -> AsyncGenerator[ServerSentEvent]:
    state: ApplicationState = http_request.app.state  # pyright: ignore[reportAny]
    selection = DocumentIngestRequest(
        group_id,
        "content-v2",
        tuple(
            IngestionDriveSelector(
                item.drive_id,
                tuple(item.paths),
                tuple(item.extensions),
                depth=item.depth,
            )
            for item in request.include
        ),
        tuple(
            IngestionDriveSelector(
                item.drive_id,
                tuple(item.paths),
                tuple(item.extensions),
                depth=item.depth,
            )
            for item in request.exclude
        ),
    )
    missing_outcome = StreamEvent(
        "error",
        DocumentIngestionEvent(
            group_id=group_id,
            error="Document ingestion ended without a completion event",
        ),
        StreamEventKind.ERROR,
    )
    lifecycle = StreamLifecycle(
        ProgressEventLimiter(config.stream_progress_interval_seconds), missing_outcome
    )
    events = ingest_group_documents(
        user_id,
        selection,
        state.group_drive_source,
        state.document_metadata_source,
        state.document_ingestion_store,
        state.document_content_source,
        state.docling_content_processor,
        state.document_vectorizer,
        state.document_vector_store,
        state.ingested_document_store,
        max_tokens=config.ingestion.max_tokens,
    )
    try:
        async for event in events:
            response = lifecycle.encode(_event(event))
            if response is not None:
                yield response
    except Exception as exc:  # noqa: BLE001 - report unexpected stream failures
        public_error = MetadataErrorMapper.describe(exc)
        log_api_failure(
            "document_ingestion",
            exc,
            public_error,
            identifiers={"operation": "documents.ingestion", "group_id": group_id},
        )
        response = lifecycle.encode(
            StreamEvent(
                "error",
                DocumentIngestionEvent(group_id=group_id, error=public_error.detail),
                StreamEventKind.ERROR,
            )
        )
        if response is not None:
            yield response
    else:
        response = lifecycle.finish()
        if response is not None:
            yield response
    finally:
        with anyio.CancelScope(shield=True):
            await events.aclose()
