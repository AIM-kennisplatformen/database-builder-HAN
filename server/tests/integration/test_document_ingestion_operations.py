from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

import main
from api.routes.operations import router as operations_router
from dependencies import get_current_graph_user_id
from domain.models.documents.content_version import ContentVersion
from domain.models.documents.document import (
    Document,
    DocumentId,
    DocumentMetadata,
    FileMetadata,
)
from domain.models.documents.document_ingestion import (
    DocumentFileIngestSelection,
    ProcessingOutcome,
    ProcessingStatus,
)
from domain.models.documents.ingestion_operation import (
    DocumentDiscoverySummary,
    PublishedDriveOutcome,
)
from domain.models.documents.metadata_selection import MetadataSelection
from domain.ports.documents.document_writer import MetadataDriveRunPublication
from infrastructure.postgres.document_writer import DocumentWriterPostgres


@pytest.fixture
async def document_pool(
    _reset_database: None, postgres_conninfo: str
) -> AsyncIterator[AsyncConnectionPool]:
    pool: AsyncConnectionPool = AsyncConnectionPool(postgres_conninfo, open=False)
    async with pool:
        yield pool


@pytest.fixture
def store(document_pool: AsyncConnectionPool) -> DocumentWriterPostgres:
    return DocumentWriterPostgres(document_pool)


@pytest.fixture
async def api_client(
    document_pool: AsyncConnectionPool,
) -> AsyncIterator[httpx.AsyncClient]:
    application = FastAPI()
    application.state.postgres_pool = document_pool
    application.include_router(operations_router)
    application.dependency_overrides[get_current_graph_user_id] = lambda: "user-1"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application), base_url="http://test"
    ) as client:
        yield client


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/v1/documents/groups/group-1/metadata"),
        ("DELETE", "/api/v1/documents/metadata"),
        ("GET", "/api/v1/documents/metadata"),
    ],
)
async def test_standalone_metadata_endpoints_are_unavailable(
    method: str, path: str
) -> None:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://test"
    ) as client:
        response = await client.request(method, path, json={})
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


@pytest.mark.anyio
async def test_failed_content_ingestion_is_durable_and_visible_on_operation(
    api_client: httpx.AsyncClient,
    database: AsyncConnection,
    store: DocumentWriterPostgres,
) -> None:
    operation_id = await store.begin_ingestion("user-1", "group-1")
    await store.start_processing(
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
        DocumentDiscoverySummary(processed_count=12),
    )
    assert await store.claim_file(operation_id, "drive-1", "item-1")
    await store.record_file_outcome(
        operation_id,
        "drive-1",
        "item-1",
        ProcessingOutcome.FAILED,
        failure_stage="vectorization",
        failure_detail="embedding service returned HTTP 429",
        vectorization={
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
        },
        vector_store={
            "total_point_count": 130,
            "failed_batch_index": 2,
            "failed_batch_point_count": 64,
            "completed_batch_count": 1,
            "exception_type": "WriteTimeout",
        },
    )
    assert await store.claim_file(operation_id, "drive-1", "item-2")
    await store.record_file_outcome(
        operation_id,
        "drive-1",
        "item-2",
        ProcessingOutcome.SUCCEEDED,
        generation_id="generation-2",
    )
    await store.finish_ingestion(operation_id, 2, 1, 1)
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
        "SELECT drive_id, item_id, outcome FROM document_ingest_file_runs\n           WHERE operation_id = %s ORDER BY item_id",
        (operation_id,),
    )
    assert await cursor.fetchall() == [
        ("drive-1", "item-1", "failed"),
        ("drive-1", "item-2", ProcessingOutcome.SUCCEEDED),
    ]


@pytest.mark.anyio
async def test_successful_content_ingestion_completes_operation(
    api_client: httpx.AsyncClient, store: DocumentWriterPostgres
) -> None:
    operation_id = await store.begin_ingestion("user-1", "group-1")
    await store.start_processing(
        operation_id, (), DocumentDiscoverySummary(processed_count=1)
    )
    await store.finish_ingestion(operation_id, 0, 0, 0)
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
    api_client: httpx.AsyncClient, store: DocumentWriterPostgres
) -> None:
    operation_id = await store.begin_ingestion("user-1", "group-1")
    await store.start_processing(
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
        DocumentDiscoverySummary(processed_count=4),
    )
    await store.interrupt_ingestions()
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


def _file_selection(item_id: str = "item-1") -> DocumentFileIngestSelection:
    return DocumentFileIngestSelection(
        "drive-1",
        item_id,
        "General/guide.docx",
        "content-v1",
        "policy-v1",
        (ProcessingStatus.NEW,),
        ("selected",),
    )


@pytest.mark.anyio
async def test_file_claim_conflict_preserves_other_operation_state(
    store: DocumentWriterPostgres,
    database: AsyncConnection,
) -> None:
    first = await store.begin_ingestion("user-1", "group-1")
    second = await store.begin_ingestion("user-2", "group-1")
    for operation_id in (first, second):
        await store.start_processing(
            operation_id, (_file_selection(),), DocumentDiscoverySummary(0)
        )
    assert await store.claim_file(first, "drive-1", "item-1")
    assert not await store.claim_file(second, "drive-1", "item-1")
    await store.record_file_outcome(
        second,
        "drive-1",
        "item-1",
        ProcessingOutcome.FAILED,
        failure_stage="processing_conflict",
        failure_detail="Already processing",
    )
    await store.finish_ingestion(second, 1, 0, 1)
    cursor = await database.execute("""SELECT last_outcome FROM document_processing_state
        WHERE drive_id = 'drive-1' AND item_id = 'item-1'""")
    assert await cursor.fetchone() is None
    await store.record_file_outcome(
        first,
        "drive-1",
        "item-1",
        ProcessingOutcome.SUCCEEDED,
        generation_id="generation-1",
    )
    await store.finish_ingestion(first, 1, 1, 0)
    cursor = await database.execute("""SELECT active_content_version, active_policy_version,
        active_generation_id, last_outcome FROM document_processing_state
        WHERE drive_id = 'drive-1' AND item_id = 'item-1'""")
    assert await cursor.fetchone() == (
        "content-v1",
        "policy-v1",
        "generation-1",
        "succeeded",
    )
    cursor = await database.execute("""SELECT operation_id, outcome
        FROM document_ingest_file_runs ORDER BY operation_id""")
    assert set(await cursor.fetchall()) == {
        (first, "succeeded"),
        (second, "failed"),
    }
    cursor = await database.execute(
        "SELECT summary FROM operation_runs WHERE id = %s", (second,)
    )
    row = await cursor.fetchone()
    assert row is not None
    assert row[0]["content_ingestion"]["failures"][0]["stage"] == "processing_conflict"


@pytest.mark.anyio
async def test_repeated_file_outcome_keeps_published_generation(
    store: DocumentWriterPostgres,
    database: AsyncConnection,
) -> None:
    operation_id = await store.begin_ingestion("user-1", "group-1")
    await store.start_processing(
        operation_id, (_file_selection(),), DocumentDiscoverySummary(0)
    )
    assert await store.claim_file(operation_id, "drive-1", "item-1")
    for _ in range(2):
        await store.record_file_outcome(
            operation_id,
            "drive-1",
            "item-1",
            ProcessingOutcome.SUCCEEDED,
            generation_id="generation-1",
        )
    with pytest.raises(ValueError):
        await store.record_file_outcome(
            operation_id,
            "drive-1",
            "item-1",
            ProcessingOutcome.FAILED,
            failure_stage="processing",
            failure_detail="Late failure",
        )
    await store.finish_ingestion(operation_id, 1, 1, 0)
    cursor = await database.execute("""SELECT active_generation_id, last_outcome
        FROM document_processing_state WHERE drive_id = 'drive-1' AND item_id = 'item-1'""")
    assert await cursor.fetchone() == ("generation-1", "succeeded")


@pytest.mark.anyio
async def test_delta_cursor_and_unchanged_file_survive_failed_processing(
    store: DocumentWriterPostgres,
    database: AsyncConnection,
) -> None:
    selection = MetadataSelection((), ())
    first = await store.begin_ingestion("user-1", "group-1")
    baseline = await store.begin_metadata_run("user-1", "drive-1", selection, first)
    for item_id in ("kept", "deleted"):
        await store.stage_document(
            baseline.id,
            Document(
                _id=DocumentId("drive-1", item_id),
                file_metadata=FileMetadata(
                    "guide.docx",
                    None,
                    4,
                    ContentVersion("content-v1"),
                    None,
                    relative_path="General",
                ),
                document_metadata=DocumentMetadata(),
            ),
        )
    await store.publish_metadata_drive(
        first,
        "drive-1",
        MetadataDriveRunPublication(baseline.id, "cursor-1", True, False),
        PublishedDriveOutcome(str(baseline.id), 2),
    )
    await store.start_processing(first, (), DocumentDiscoverySummary(2))
    await store.finish_ingestion(first, 0, 0, 0)

    second = await store.begin_ingestion("user-1", "group-1")
    incremental = await store.begin_metadata_run("user-1", "drive-1", selection, second)
    assert incremental.cursor == "cursor-1"
    assert incremental.same_selection
    await store.stage_deleted_item(incremental.id, "deleted")
    await store.publish_metadata_drive(
        second,
        "drive-1",
        MetadataDriveRunPublication(incremental.id, "cursor-2", False, True),
        PublishedDriveOutcome(str(incremental.id), 0),
    )
    await store.abort_ingestion(second, "document.ingestion_failed")

    third = await store.begin_ingestion("user-1", "group-1")
    retry = await store.begin_metadata_run("user-1", "drive-1", selection, third)
    assert retry.cursor == "cursor-2"
    candidates = await store.query_visible_document_candidates(
        "user-1", "drive-1", incremental.id
    )
    assert [
        (item.item_id, item.content_version, item.relative_path) for item in candidates
    ] == [("kept", "content-v1", "General")]
    await store.discard_metadata_run(retry.id)
    await store.abort_ingestion(third, "request_interrupted", interrupted=True)
    cursor = await database.execute("""SELECT delta_link FROM document_metadata_cursors
        WHERE principal_id = 'user-1' AND drive_id = 'drive-1'""")
    assert await cursor.fetchone() == ("cursor-2",)
