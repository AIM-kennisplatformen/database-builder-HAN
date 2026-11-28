from collections.abc import AsyncGenerator
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock

import pytest
from fastapi.routing import APIRoute
from pydantic import ValidationError
from starlette.requests import Request

from api.routes.documents import ingestion
from api.routes.documents.ingestion import DocumentIngestRequestBody
from api.routes.documents.metadata import MetadataIngestRequestBody
from domain.models.documents.content_preparation import (
    DocumentIngestionCompleted,
    DocumentProcessingCompleted,
    DocumentProcessingFailed,
    DocumentProcessingStarted,
    IngestionStarted,
)
from domain.models.documents.document_ingestion import DocumentIngestRequest


def test_ingestion_request_accepts_positive_depth_per_selector() -> None:
    assert any(
        route.path == "/groups/{group_id}/ingestion"
        and route.methods is not None
        and "POST" in route.methods
        for route in ingestion.router.routes
        if isinstance(route, APIRoute)
    )
    request = DocumentIngestRequestBody.model_validate(
        {
            "include": [
                {
                    "drive_id": "drive-1",
                    "paths": ["General/testing.docx"],
                    "depth": 2,
                }
            ],
            "exclude": [],
        }
    )
    assert request.include[0].paths == ["General/testing.docx"]
    assert request.include[0].depth == 2
    assert (
        DocumentIngestRequestBody.model_validate({"include": [{"drive_id": "drive-1"}]})
        .include[0]
        .depth
        == 1
    )
    assert (
        DocumentIngestRequestBody.model_validate(
            {"exclude": [{"drive_id": "drive-1", "depth": 2}]}
        )
        .exclude[0]
        .depth
        == 2
    )
    with pytest.raises(ValidationError):
        DocumentIngestRequestBody.model_validate(
            {"include": [{"drive_id": "drive-1", "depth": 0}]}
        )
    with pytest.raises(ValidationError):
        DocumentIngestRequestBody.model_validate(
            {"exclude": [{"drive_id": "drive-1", "depth": -1}]}
        )
    with pytest.raises(ValidationError):
        DocumentIngestRequestBody.model_validate({"depth": 2})
    with pytest.raises(ValidationError):
        MetadataIngestRequestBody.model_validate(
            {"include": [{"drive_id": "drive-1", "depth": 2}]}
        )
    with pytest.raises(ValidationError):
        DocumentIngestRequestBody.model_validate(
            {"include": [], "exclude": [], "max_tokens": 256}
        )
    with pytest.raises(ValidationError):
        DocumentIngestRequestBody.model_validate(
            {"include": [], "exclude": [], "processing_policy_version": "custom"}
        )


@pytest.mark.anyio
async def test_ingestion_endpoint_streams_document_events_and_maps_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    services = SimpleNamespace(
        group_drive_source=Mock(),
        document_metadata_source=Mock(),
        document_ingestion_store=Mock(),
        document_content_source=Mock(),
        docling_content_processor=Mock(),
        document_vectorizer=Mock(),
        document_vector_store=Mock(),
        ingested_document_store=Mock(),
    )
    http_request = Request({"type": "http", "app": SimpleNamespace(state=services)})
    calls: list[tuple[object, ...]] = []
    requests_seen: list[DocumentIngestRequest] = []
    max_tokens_seen: list[int] = []

    async def events() -> AsyncGenerator[object]:
        yield IngestionStarted("group-1", "operation-1")
        yield DocumentProcessingStarted(
            "group-1", "drive-1", "item-1", "testing.docx", "General/testing.docx", 0, 2
        )
        yield DocumentProcessingCompleted(
            "group-1",
            "drive-1",
            "item-1",
            "testing.docx",
            "General/testing.docx",
            1,
            2,
            3,
        )
        yield DocumentProcessingStarted(
            "group-1", "drive-1", "item-2", "broken.docx", "General/broken.docx", 1, 2
        )
        yield DocumentProcessingFailed(
            "group-1",
            "drive-1",
            "item-2",
            "broken.docx",
            "General/broken.docx",
            2,
            2,
            "download",
            "private backend host, api key, HTTP 503 unavailable",
        )
        yield DocumentIngestionCompleted("group-1", "operation-1", 2, 1, 1)

    def ingest(*args: object, **kwargs: object) -> AsyncGenerator[object]:
        calls.append((*args, kwargs))
        assert len(args) > 1
        requests_seen.append(cast(DocumentIngestRequest, args[1]))
        max_tokens_seen.append(cast(int, kwargs["max_tokens"]))
        return events()

    monkeypatch.setattr(ingestion, "ingest_group_documents", ingest)
    request = DocumentIngestRequestBody.model_validate(
        {
            "include": [
                {
                    "drive_id": "drive-1",
                    "paths": ["General/testing.docx"],
                    "extensions": ["docx"],
                    "depth": 2,
                }
            ],
            "exclude": [],
        }
    )
    route_events = ingestion.ingest_group_documents_endpoint(
        "group-1",
        request,
        http_request,
        "user-1",
    )
    streamed = [event async for event in route_events]

    assert [event.event for event in streamed] == [
        "started",
        "processing",
        "processed",
        "processing",
        "failed",
        "complete",
    ]
    assert streamed[4].data["stage"] == "download"
    assert streamed[4].data["error"] == "Document processing failed"
    assert "private backend host" not in str(streamed[4].data)
    assert "api key" not in str(streamed[4].data)
    assert streamed[5].data["succeeded_count"] == 1
    assert len(calls) == 1
    assert calls[0][0] == "user-1"
    assert requests_seen[0].group_id == "group-1"
    assert requests_seen[0].include[0].paths == ("general/testing.docx",)
    assert requests_seen[0].include[0].extensions == ("docx",)
    assert requests_seen[0].include[0].depth == 2
    assert max_tokens_seen[0] > 0


@pytest.mark.anyio
async def test_unexpected_ingestion_exception_emits_safe_terminal_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    services = SimpleNamespace(
        group_drive_source=Mock(),
        document_metadata_source=Mock(),
        document_ingestion_store=Mock(),
        document_content_source=Mock(),
        docling_content_processor=Mock(),
        document_vectorizer=Mock(),
        document_vector_store=Mock(),
        ingested_document_store=Mock(),
    )
    http_request = Request({"type": "http", "app": SimpleNamespace(state=services)})

    async def failed_events() -> AsyncGenerator[object]:
        yield IngestionStarted("group-1", "operation-1")
        raise RuntimeError("private backend connection string")

    def failed_ingest(*_args: object, **_kwargs: object) -> AsyncGenerator[object]:
        return failed_events()

    monkeypatch.setattr(ingestion, "ingest_group_documents", failed_ingest)
    route_events = ingestion.ingest_group_documents_endpoint(
        "group-1",
        DocumentIngestRequestBody(),
        http_request,
        "user-1",
    )

    streamed = [event async for event in route_events]

    assert [event.event for event in streamed] == ["started", "error"]
    assert streamed[-1].data["group_id"] == "group-1"
    assert "private backend connection string" not in str(streamed[-1].data)
