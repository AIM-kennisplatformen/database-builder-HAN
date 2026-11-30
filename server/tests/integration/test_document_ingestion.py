import json
from uuid import UUID

import anyio
import httpx
import pytest
from anyio.abc import TaskStatus
from psycopg import AsyncConnection
from qdrant_client import models
from vcr.cassette import Cassette

from domain.ports.documents.document_vector_store import IngestedDocumentStore
from infrastructure.qdrant.base import QdrantBase

pytestmark = pytest.mark.usefixtures("_document_ingestion_http")


@pytest.mark.anyio
@pytest.mark.vcr("document_ingestion_success.yaml")
@pytest.mark.default_cassette("me.yaml")
async def test_successful_content_ingestion_completes_operation(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    ingested_document_store: IngestedDocumentStore,
    qdrant_base: QdrantBase,
    vcr: Cassette,
) -> None:
    response = await api_client.post(
        "/api/v1/documents/groups/group-1/ingestion", json={}
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")

    events = parse_sse(response.text)
    assert [name for name, _ in events] == [
        "started",
        "processing",
        "processed",
        "complete",
    ]

    operation_id = events[0][1]["operation_id"]
    assert events[-1][1]["operation_id"] == operation_id
    assert events[-1][1]["succeeded_count"] == 1
    assert events[-1][1]["failed_count"] == 0
    assert events[-1][1]["total_count"] == 1
    assert events[2][1]["item_id"] == "item-1"
    assert events[2][1]["chunk_count"] == 1

    operation_response = await api_client.get(f"/api/v1/operations/{operation_id}")
    assert operation_response.status_code == 200

    operation = operation_response.json()
    assert operation["kind"] == "document.ingest"
    assert operation["status"] == "complete"
    assert operation["failure_code"] is None
    assert operation["summary"]["content_ingestion"] == {
        "selected_count": 1,
        "succeeded_count": 1,
        "failed_count": 0,
        "failures": [],
    }

    cursor = await postgres.execute(
        """SELECT active_content_version, active_policy_version,
                  active_generation_id, last_outcome
           FROM document_processing_state WHERE drive_id = %s AND item_id = %s""",
        ("drive-1", "item-1"),
    )
    state = await cursor.fetchone()
    assert state is not None
    assert state[:2] == ("c-tag-1", "content-v2")
    assert state[3] == "succeeded"

    active = await ingested_document_store.get_active_generation("drive-1", "item-1")
    assert active is not None
    assert active.generation_id == state[2]
    assert active.content_version == "c-tag-1"
    assert active.chunk_count == 1

    points, _ = await qdrant_base.client.scroll(
        collection_name=qdrant_base.collection,
        scroll_filter=models.Filter(
            must=[
                models.FieldCondition(
                    key="generation_id",
                    match=models.MatchValue(value=active.generation_id),
                )
            ]
        ),
        with_payload=True,
    )
    assert len(points) == 1
    assert points[0].payload is not None
    assert points[0].payload["item_id"] == "item-1"

    cursor = await postgres.execute(
        "SELECT outcome FROM document_ingest_file_runs WHERE operation_id = %s",
        (operation_id,),
    )
    assert await cursor.fetchall() == [("succeeded",)]

    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr("document_ingestion_empty.yaml")
@pytest.mark.default_cassette("me.yaml")
async def test_ingestion_without_selected_content_completes_operation(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    vcr: Cassette,
) -> None:
    response = await api_client.post(
        "/api/v1/documents/groups/group-1/ingestion", json={}
    )
    assert response.status_code == 200

    events = parse_sse(response.text)
    assert [name for name, _ in events] == ["started", "complete"]

    operation_id = events[0][1]["operation_id"]
    assert events[-1][1]["operation_id"] == operation_id
    assert events[-1][1]["total_count"] == 0

    operation_response = await api_client.get(f"/api/v1/operations/{operation_id}")
    assert operation_response.status_code == 200

    operation = operation_response.json()
    assert operation["status"] == "complete"
    assert operation["failure_code"] is None
    assert operation["summary"]["content_ingestion"] == {
        "selected_count": 0,
        "succeeded_count": 0,
        "failed_count": 0,
        "failures": [],
    }

    cursor = await postgres.execute("SELECT COUNT(*) FROM document_ingest_file_runs")
    assert await cursor.fetchone() == (0,)

    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr("document_ingestion_mixed_failure.yaml")
@pytest.mark.default_cassette("me.yaml")
async def test_failed_content_ingestion_is_durable_and_visible_on_operation(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    ingested_document_store: IngestedDocumentStore,
    vcr: Cassette,
) -> None:
    response = await api_client.post(
        "/api/v1/documents/groups/group-1/ingestion", json={}
    )
    assert response.status_code == 200

    events = parse_sse(response.text)
    assert [name for name, _ in events] == [
        "started",
        "processing",
        "processed",
        "processing",
        "failed",
        "complete",
    ]

    operation_id = events[0][1]["operation_id"]
    assert events[4][1]["item_id"] == "item-2"
    assert events[4][1]["stage"] == "vectorization"
    assert events[-1][1]["operation_id"] == operation_id
    assert events[-1][1]["succeeded_count"] == 1
    assert events[-1][1]["failed_count"] == 1

    operation_response = await api_client.get(f"/api/v1/operations/{operation_id}")
    assert operation_response.status_code == 200

    operation = operation_response.json()
    assert operation["status"] == "failed"
    assert operation["failure_code"] == "document.ingestion_failed"

    content_ingestion = operation["summary"]["content_ingestion"]
    assert content_ingestion["selected_count"] == 2
    assert content_ingestion["succeeded_count"] == 1
    assert content_ingestion["failed_count"] == 1

    (failure,) = content_ingestion["failures"]
    assert failure["drive_id"] == "drive-1"
    assert failure["item_id"] == "item-2"
    assert failure["stage"] == "vectorization"
    assert failure["detail"] == "Embedding request returned HTTP 503"

    assert failure["vectorization"] == {
        "chunk_count": 1,
        "estimated_input_tokens": 6,
        "http_status": 503,
        "attempt_count": 1,
        "rate_limit_headers": {},
        "failed_batch_index": 1,
        "failed_batch_chunk_count": 1,
        "failed_batch_estimated_input_tokens": 6,
        "completed_batches": 0,
        "batch_count": 1,
    }

    cursor = await postgres.execute(
        """SELECT item_id, outcome FROM document_ingest_file_runs
           WHERE operation_id = %s ORDER BY item_id""",
        (operation_id,),
    )
    assert await cursor.fetchall() == [("item-1", "succeeded"), ("item-2", "failed")]
    assert (
        await ingested_document_store.get_active_generation("drive-1", "item-1")
        is not None
    )
    assert (
        await ingested_document_store.get_active_generation("drive-1", "item-2") is None
    )

    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr("document_ingestion_delta_retry.yaml")
@pytest.mark.default_cassette("me.yaml")
async def test_delta_cursor_and_unchanged_file_survive_failed_processing(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    ingested_document_store: IngestedDocumentStore,
    vcr: Cassette,
) -> None:
    first = await api_client.post("/api/v1/documents/groups/group-1/ingestion", json={})
    assert first.status_code == 200

    first_events = parse_sse(first.text)
    assert first_events[-1][0] == "complete"
    assert first_events[-1][1]["failed_count"] == 0

    kept_generation = await ingested_document_store.get_active_generation(
        "drive-1", "item-1"
    )
    assert kept_generation is not None

    second = await api_client.post(
        "/api/v1/documents/groups/group-1/ingestion", json={}
    )
    assert second.status_code == 200

    second_events = parse_sse(second.text)
    assert [name for name, _ in second_events] == [
        "started",
        "processing",
        "failed",
        "complete",
    ]

    failed_operation_id = second_events[0][1]["operation_id"]
    operation_response = await api_client.get(
        f"/api/v1/operations/{failed_operation_id}"
    )
    assert operation_response.status_code == 200
    assert operation_response.json()["status"] == "failed"
    assert second_events[-1][1]["failed_count"] == 1

    cursor = await postgres.execute(
        """SELECT delta_link FROM document_metadata_cursors
           WHERE principal_id = 'operator' AND drive_id = 'drive-1'"""
    )
    assert await cursor.fetchone() == (
        "https://graph.microsoft.com/v1.0/drives/drive-1/root/delta?$deltatoken=cursor-2",
    )

    third = await api_client.post("/api/v1/documents/groups/group-1/ingestion", json={})
    assert third.status_code == 200

    third_events = parse_sse(third.text)
    assert [name for name, _ in third_events] == [
        "started",
        "processing",
        "processed",
        "complete",
    ]
    assert third_events[-1][1]["succeeded_count"] == 1
    assert third_events[-1][1]["failed_count"] == 0

    retry_operation_id = third_events[0][1]["operation_id"]
    retry_operation = await api_client.get(f"/api/v1/operations/{retry_operation_id}")
    assert retry_operation.status_code == 200
    assert retry_operation.json()["status"] == "complete"

    assert (
        await ingested_document_store.get_active_generation("drive-1", "item-1")
        == kept_generation
    )

    retry_generation = await ingested_document_store.get_active_generation(
        "drive-1", "item-3"
    )
    assert retry_generation is not None

    cursor = await postgres.execute(
        """SELECT delta_link FROM document_metadata_cursors
           WHERE principal_id = 'operator' AND drive_id = 'drive-1'"""
    )
    assert await cursor.fetchone() == (
        "https://graph.microsoft.com/v1.0/drives/drive-1/root/delta?$deltatoken=cursor-3",
    )

    cursor = await postgres.execute(
        """SELECT item_id, outcome FROM document_ingest_file_runs
           WHERE operation_id = %s""",
        (third_events[0][1]["operation_id"],),
    )
    assert await cursor.fetchall() == [("item-3", "succeeded")]

    cursor = await postgres.execute(
        """SELECT item_id, visible FROM document_metadata_observations
           WHERE principal_id = 'operator' AND drive_id = 'drive-1'
           ORDER BY item_id"""
    )
    assert await cursor.fetchall() == [
        ("item-1", True),
        ("item-2", False),
        ("item-3", True),
    ]

    cursor = await postgres.execute("SELECT COUNT(*) FROM document_metadata_staging")
    assert await cursor.fetchone() == (0,)

    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr("document_ingestion_success.yaml")
@pytest.mark.default_cassette("me.yaml")
async def test_cancelled_ingestion_records_failures_for_selected_files(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    pause_embedding_request: tuple[anyio.Event, anyio.Event],
    ingested_document_store: IngestedDocumentStore,
) -> None:
    embedding_started, _ = pause_embedding_request

    async def ingest(*, task_status: TaskStatus[anyio.CancelScope]) -> None:
        with anyio.CancelScope() as scope:
            task_status.started(scope)
            await api_client.post("/api/v1/documents/groups/group-1/ingestion", json={})

    operation_id: UUID | None = None

    with anyio.fail_after(30):
        async with anyio.create_task_group() as tasks:
            request_scope = await tasks.start(ingest)
            await embedding_started.wait()
            cursor = await postgres.execute(
                "SELECT id FROM operation_runs WHERE kind = 'document.ingest' AND status = 'running'"
            )
            row = await cursor.fetchone()
            assert row is not None

            operation_id = row[0]
            request_scope.cancel()

    assert operation_id is not None

    response = await api_client.get(f"/api/v1/operations/{operation_id}")
    assert response.status_code == 200

    operation = response.json()
    assert operation["status"] == "interrupted"
    assert operation["failure_code"] == "request_interrupted"
    assert operation["summary"]["content_ingestion"] == {
        "selected_count": 1,
        "succeeded_count": 0,
        "failed_count": 1,
        "failures": [
            {
                "drive_id": "drive-1",
                "item_id": "item-1",
                "stage": "interrupted",
                "detail": "Document ingestion was interrupted",
            }
        ],
    }

    cursor = await postgres.execute(
        "SELECT outcome FROM document_ingest_file_runs WHERE operation_id = %s",
        (operation_id,),
    )
    assert await cursor.fetchall() == [("failed",)]
    assert (
        await ingested_document_store.get_active_generation("drive-1", "item-1") is None
    )


@pytest.mark.anyio
@pytest.mark.vcr
@pytest.mark.default_cassette("me.yaml")
@pytest.mark.orphan_document_operation
async def test_startup_interruption_records_failures_for_selected_files(
    api_client: httpx.AsyncClient,
    orphan_document_operation: UUID | None,
    postgres: AsyncConnection,
) -> None:
    assert orphan_document_operation is not None

    response = await api_client.get(f"/api/v1/operations/{orphan_document_operation}")
    assert response.status_code == 200

    operation = response.json()
    assert operation["kind"] == "document.ingest"
    assert operation["status"] == "interrupted"
    assert operation["failure_code"] == "process_interrupted"
    assert operation["summary"]["content_ingestion"] == {
        "selected_count": 1,
        "succeeded_count": 0,
        "failed_count": 1,
        "failures": [
            {
                "drive_id": "drive-1",
                "item_id": "item-1",
                "stage": "interrupted",
                "detail": "Document ingestion was interrupted",
            }
        ],
    }

    cursor = await postgres.execute(
        "SELECT outcome FROM document_ingest_file_runs WHERE operation_id = %s",
        (orphan_document_operation,),
    )
    assert await cursor.fetchall() == [("failed",)]


@pytest.mark.anyio
@pytest.mark.vcr("document_ingestion_conflict.yaml")
@pytest.mark.default_cassette("me.yaml")
async def test_file_claim_conflict_preserves_other_operation_state(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    pause_embedding_request: tuple[anyio.Event, anyio.Event],
    ingested_document_store: IngestedDocumentStore,
    vcr: Cassette,
) -> None:
    embedding_started, release_embedding = pause_embedding_request
    responses: list[httpx.Response] = []
    second_events: list[tuple[str, dict[str, object]]] = []

    async def ingest() -> None:
        responses.append(
            await api_client.post("/api/v1/documents/groups/group-1/ingestion", json={})
        )

    with anyio.fail_after(30):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(ingest)
            await embedding_started.wait()
            second = await api_client.post(
                "/api/v1/documents/groups/group-1/ingestion", json={}
            )
            assert second.status_code == 200

            second_events = parse_sse(second.text)
            assert [name for name, _ in second_events] == [
                "started",
                "processing",
                "failed",
                "complete",
            ]
            assert second_events[2][1]["stage"] == "processing_conflict"
            assert second_events[-1][1]["failed_count"] == 1

            cursor = await postgres.execute(
                "SELECT COUNT(*) FROM document_processing_state"
            )
            assert await cursor.fetchone() == (0,)
            release_embedding.set()

    (first,) = responses
    assert first.status_code == 200

    first_events = parse_sse(first.text)
    assert first_events[-1][1]["succeeded_count"] == 1
    first_id = first_events[0][1]["operation_id"]
    assert second_events

    second_id = second_events[0][1]["operation_id"]
    assert first_id != second_id
    first_operation = await api_client.get(f"/api/v1/operations/{first_id}")
    second_operation = await api_client.get(f"/api/v1/operations/{second_id}")
    assert first_operation.status_code == second_operation.status_code == 200
    assert first_operation.json()["status"] == "complete"
    assert second_operation.json()["status"] == "failed"

    active = await ingested_document_store.get_active_generation("drive-1", "item-1")
    assert active is not None

    cursor = await postgres.execute(
        """SELECT active_generation_id, last_outcome FROM document_processing_state
           WHERE drive_id = 'drive-1' AND item_id = 'item-1'"""
    )
    assert await cursor.fetchone() == (active.generation_id, "succeeded")

    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr("document_ingestion_unchanged.yaml")
@pytest.mark.default_cassette("me.yaml")
async def test_same_content_ingestion_preserves_published_generation(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    ingested_document_store: IngestedDocumentStore,
    qdrant_base: QdrantBase,
    vcr: Cassette,
) -> None:
    first = await api_client.post("/api/v1/documents/groups/group-1/ingestion", json={})
    assert first.status_code == 200

    first_events = parse_sse(first.text)
    assert first_events[-1][0] == "complete"
    assert first_events[-1][1]["succeeded_count"] == 1

    published = await ingested_document_store.get_active_generation("drive-1", "item-1")
    assert published is not None

    points_before, _ = await qdrant_base.client.scroll(
        collection_name=qdrant_base.collection, with_payload=True, with_vectors=True
    )
    assert len(points_before) == 1

    second = await api_client.post(
        "/api/v1/documents/groups/group-1/ingestion", json={}
    )
    assert second.status_code == 200

    second_events = parse_sse(second.text)
    assert [name for name, _ in second_events] == ["started", "complete"]

    operation_id = second_events[0][1]["operation_id"]
    assert second_events[-1][1]["operation_id"] == operation_id
    assert second_events[-1][1]["total_count"] == 0
    assert second_events[-1][1]["succeeded_count"] == 0
    assert second_events[-1][1]["failed_count"] == 0

    operation_response = await api_client.get(f"/api/v1/operations/{operation_id}")
    assert operation_response.status_code == 200
    assert operation_response.json()["status"] == "complete"
    assert (
        operation_response.json()["summary"]["content_ingestion"]["selected_count"] == 0
    )

    assert (
        await ingested_document_store.get_active_generation("drive-1", "item-1")
        == published
    )

    points_after, _ = await qdrant_base.client.scroll(
        collection_name=qdrant_base.collection, with_payload=True, with_vectors=True
    )
    assert points_after == points_before

    cursor = await postgres.execute(
        """SELECT active_generation_id, last_outcome FROM document_processing_state
           WHERE drive_id = 'drive-1' AND item_id = 'item-1'"""
    )
    assert await cursor.fetchone() == (published.generation_id, "succeeded")

    cursor = await postgres.execute(
        "SELECT COUNT(*) FROM document_ingest_file_runs WHERE operation_id = %s",
        (operation_id,),
    )
    assert await cursor.fetchone() == (0,)

    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr("document_ingestion_source_changed.yaml")
@pytest.mark.default_cassette("me.yaml")
async def test_changed_source_rejects_stale_content_and_preserves_published_generation(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    ingested_document_store: IngestedDocumentStore,
    qdrant_base: QdrantBase,
    vcr: Cassette,
) -> None:
    first = await api_client.post("/api/v1/documents/groups/group-1/ingestion", json={})
    assert first.status_code == 200

    first_events = parse_sse(first.text)
    assert first_events[-1][0] == "complete"
    assert first_events[-1][1]["succeeded_count"] == 1

    published = await ingested_document_store.get_active_generation("drive-1", "item-1")
    assert published is not None

    points_before, _ = await qdrant_base.client.scroll(
        collection_name=qdrant_base.collection, with_payload=True, with_vectors=True
    )
    assert len(points_before) == 1

    second = await api_client.post(
        "/api/v1/documents/groups/group-1/ingestion", json={}
    )
    assert second.status_code == 200

    second_events = parse_sse(second.text)
    assert [name for name, _ in second_events] == [
        "started",
        "processing",
        "failed",
        "complete",
    ]
    assert second_events[2][1]["item_id"] == "item-1"
    assert second_events[2][1]["stage"] == "source_changed"

    operation_id = second_events[0][1]["operation_id"]
    assert second_events[-1][1]["operation_id"] == operation_id
    assert second_events[-1][1]["succeeded_count"] == 0
    assert second_events[-1][1]["failed_count"] == 1

    operation_response = await api_client.get(f"/api/v1/operations/{operation_id}")
    assert operation_response.status_code == 200

    operation = operation_response.json()
    assert operation["status"] == "failed"
    assert operation["failure_code"] == "document.ingestion_failed"
    assert operation["summary"]["content_ingestion"]["failures"] == [
        {
            "drive_id": "drive-1",
            "item_id": "item-1",
            "stage": "source_changed",
            "detail": "Document content changed after discovery",
        }
    ]

    assert (
        await ingested_document_store.get_active_generation("drive-1", "item-1")
        == published
    )

    points_after, _ = await qdrant_base.client.scroll(
        collection_name=qdrant_base.collection, with_payload=True, with_vectors=True
    )
    assert points_after == points_before

    cursor = await postgres.execute(
        """SELECT active_content_version, active_generation_id, last_outcome
           FROM document_processing_state WHERE drive_id = 'drive-1' AND item_id = 'item-1'"""
    )
    assert await cursor.fetchone() == ("c-tag-1", published.generation_id, "succeeded")

    cursor = await postgres.execute(
        """SELECT outcome, source_content_version, generation_id FROM document_ingest_file_runs
           WHERE operation_id = %s""",
        (operation_id,),
    )
    assert await cursor.fetchall() == [("failed", "c-tag-2", None)]

    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.default_cassette("me.yaml")
@pytest.mark.parametrize(
    ("selection", "detail"),
    [
        pytest.param(
            {},
            "Group is not accessible",
            marks=pytest.mark.vcr("document_ingestion_group_inaccessible.yaml"),
            id="inaccessible-group",
        ),
        pytest.param(
            {"include": [{"drive_id": "unavailable-drive"}]},
            "Metadata source request failed",
            marks=pytest.mark.vcr("document_ingestion_drive_selection.yaml"),
            id="unavailable-included-drive",
        ),
        pytest.param(
            {"exclude": [{"drive_id": "unavailable-drive"}]},
            "drive IDs are not available in this group: unavailable-drive",
            marks=pytest.mark.vcr("document_ingestion_drive_selection.yaml"),
            id="unknown-excluded-drive",
        ),
    ],
)
async def test_invalid_discovery_selection_fails_stream_and_persisted_operation(
    api_client: httpx.AsyncClient,
    vcr: Cassette,
    selection: dict[str, object],
    detail: str,
) -> None:
    response = await api_client.post(
        "/api/v1/documents/groups/group-1/ingestion", json=selection
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")

    events = parse_sse(response.text)
    assert [name for name, _ in events] == ["started", "error"]
    assert events[1][1]["group_id"] == "group-1"
    assert events[1][1]["error"] == detail

    operation_id = events[0][1]["operation_id"]
    operation_response = await api_client.get(f"/api/v1/operations/{operation_id}")
    assert operation_response.status_code == 200

    operation = operation_response.json()
    assert operation["id"] == operation_id
    assert operation["kind"] == "document.ingest"
    assert operation["status"] == "failed"
    assert operation["failure_code"] == "document.ingestion_failed"
    assert operation["finished_at"] is not None

    assert vcr.all_played


def parse_sse(body: str) -> list[tuple[str, dict[str, object]]]:
    events: list[tuple[str, dict[str, object]]] = []
    for block in body.strip().split("\n\n"):
        lines = block.splitlines()
        event = next(
            line.removeprefix("event: ") for line in lines if line.startswith("event:")
        )
        data = json.loads(
            next(
                line.removeprefix("data: ")
                for line in lines
                if line.startswith("data:")
            )
        )
        events.append((event, data))
    return events
