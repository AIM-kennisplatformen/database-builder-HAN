import httpx
import pytest
from psycopg import AsyncConnection

import main
from dependencies import get_current_graph_user_id
from domain.models.documents.document_ingestion import (
    DocumentFileIngestSelection,
    ProcessingStatus,
)
from domain.models.documents.metadata_operation import MetadataRefreshSummary
from infrastructure.postgres.document_store import DocumentStorePostgres


@pytest.mark.anyio
async def test_failed_content_ingestion_is_durable_and_visible_on_operation(
    api_client: httpx.AsyncClient,
    database: AsyncConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(
        main.app.dependency_overrides,
        get_current_graph_user_id,
        lambda: "user-1",
    )
    store = DocumentStorePostgres(main.app.state.postgres_pool)
    operation_id = await store.begin_group_operation("user-1", "group-1")
    await store.complete_group_operation(
        operation_id, MetadataRefreshSummary(processed_count=12)
    )
    await store.begin_document_ingestion(operation_id, 2)
    await store.record_document_ingest_selections(
        operation_id,
        (
            DocumentFileIngestSelection(
                "drive-1",
                "item-1",
                "General/failed.docx",
                "version-1",
                "content-v2",
                (ProcessingStatus.NEW,),
                ("selected",),
            ),
            DocumentFileIngestSelection(
                "drive-1",
                "item-2",
                "General/succeeded.docx",
                "version-2",
                "content-v2",
                (ProcessingStatus.NEW,),
                ("selected",),
            ),
        ),
    )
    await store.record_document_ingest_result(
        operation_id,
        "drive-1",
        "item-1",
        "failed",
        failure_stage="vectorization",
        failure_detail="embedding service returned HTTP 429",
        vectorization={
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
        },
        vector_store={
            "total_point_count": 130,
            "failed_batch_index": 2,
            "failed_batch_point_count": 64,
            "completed_batch_count": 1,
            "exception_type": "WriteTimeout",
        },
    )
    await store.record_document_ingest_result(
        operation_id, "drive-1", "item-2", "succeeded"
    )
    await store.finish_document_ingestion(operation_id, 2, 1, 1)

    response = await api_client.get(f"/api/v1/operations/{operation_id}")

    assert response.status_code == 200
    operation = response.json()
    assert operation["kind"] == "document.ingest"
    assert operation["status"] == "failed"
    assert operation["failure_code"] == "document.ingestion_failed"
    assert operation["summary"]["processed_count"] == 12
    assert operation["summary"]["content_ingestion"] == {
        "selected_count": 2,
        "succeeded_count": 1,
        "failed_count": 1,
        "failures": [
            {
                "drive_id": "drive-1",
                "item_id": "item-1",
                "stage": "vectorization",
                "detail": "embedding service returned HTTP 429",
                "vectorization": {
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
                },
                "vector_store": {
                    "total_point_count": 130,
                    "failed_batch_index": 2,
                    "failed_batch_point_count": 64,
                    "completed_batch_count": 1,
                    "exception_type": "WriteTimeout",
                },
            }
        ],
    }
    cursor = await database.execute(
        """SELECT drive_id, item_id, outcome FROM document_ingest_file_runs
           WHERE operation_id = %s ORDER BY item_id""",
        (operation_id,),
    )
    assert await cursor.fetchall() == [
        ("drive-1", "item-1", "failed"),
        ("drive-1", "item-2", "succeeded"),
    ]


@pytest.mark.anyio
async def test_successful_content_ingestion_completes_operation(
    api_client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(
        main.app.dependency_overrides,
        get_current_graph_user_id,
        lambda: "user-1",
    )
    store = DocumentStorePostgres(main.app.state.postgres_pool)
    operation_id = await store.begin_group_operation("user-1", "group-1")
    await store.complete_group_operation(
        operation_id, MetadataRefreshSummary(processed_count=1)
    )
    await store.begin_document_ingestion(operation_id, 0)
    await store.finish_document_ingestion(operation_id, 0, 0, 0)

    response = await api_client.get(f"/api/v1/operations/{operation_id}")

    assert response.status_code == 200
    operation = response.json()
    assert operation["kind"] == "document.ingest"
    assert operation["status"] == "complete"
    assert operation["failure_code"] is None
    assert operation["summary"]["processed_count"] == 1
    assert operation["summary"]["content_ingestion"] == {
        "selected_count": 0,
        "succeeded_count": 0,
        "failed_count": 0,
        "failures": [],
    }


@pytest.mark.anyio
async def test_startup_interruption_records_failures_for_selected_files(
    api_client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(
        main.app.dependency_overrides,
        get_current_graph_user_id,
        lambda: "user-1",
    )
    store = DocumentStorePostgres(main.app.state.postgres_pool)
    operation_id = await store.begin_group_operation("user-1", "group-1")
    await store.complete_group_operation(
        operation_id, MetadataRefreshSummary(processed_count=4)
    )
    await store.begin_document_ingestion(operation_id, 1)
    await store.record_document_ingest_selections(
        operation_id,
        (
            DocumentFileIngestSelection(
                "drive-1",
                "item-1",
                "General/selected.docx",
                "version-1",
                "content-v2",
                (ProcessingStatus.NEW,),
                ("selected",),
            ),
        ),
    )

    await store.interrupt_document_ingestions()

    response = await api_client.get(f"/api/v1/operations/{operation_id}")
    assert response.status_code == 200
    operation = response.json()
    assert operation["kind"] == "document.ingest"
    assert operation["status"] == "interrupted"
    content_ingestion = operation["summary"]["content_ingestion"]
    assert content_ingestion["selected_count"] == 1
    assert content_ingestion["succeeded_count"] == 0
    assert content_ingestion["failed_count"] == 1
    assert content_ingestion["failures"] == [
        {
            "drive_id": "drive-1",
            "item_id": "item-1",
            "stage": "interrupted",
            "detail": "Document ingestion was interrupted",
        }
    ]
