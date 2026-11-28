from unittest.mock import AsyncMock, Mock
from uuid import NAMESPACE_URL, uuid5

import httpx
import pytest

from config import config
from domain.models.documents.content_preparation import (
    EmbeddedChunk,
    IngestedDocument,
)
from infrastructure.qdrant.document_vector_store import QdrantDocumentVectorStore


def _mock_clients(
    monkeypatch: pytest.MonkeyPatch, collection_status: int
) -> tuple[Mock, AsyncMock]:
    setup_client = Mock()
    setup_client.get.return_value = Mock(status_code=collection_status)
    setup_client.put.return_value = Mock(status_code=201)
    setup_client.__enter__ = Mock(return_value=setup_client)
    setup_client.__exit__ = Mock(return_value=False)
    runtime_client = AsyncMock(spec=httpx.AsyncClient)
    monkeypatch.setattr(httpx, "Client", Mock(return_value=setup_client))
    monkeypatch.setattr(httpx, "AsyncClient", Mock(return_value=runtime_client))
    return setup_client, runtime_client


@pytest.mark.anyio
async def test_publish_batches_points_by_64_and_preserves_order_and_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.openai, "embedding_dimension", 2)
    setup_client, client = _mock_clients(monkeypatch, 200)
    store = QdrantDocumentVectorStore()
    client.put.side_effect = [Mock(status_code=200) for _ in range(3)]
    document = IngestedDocument(
        drive_id="drive-7",
        item_id="item-9",
        title="Batch report",
        generation_id="generation-42",
        chunks=tuple(
            EmbeddedChunk(
                index=index,
                text=f"row-{index}",
                vector=(float(index), 0.5),
                page_number=index + 1,
                sheet_name="Summary",
            )
            for index in range(130)
        ),
    )

    await store.publish(document)
    await store.aclose()

    setup_client.get.assert_called_once()
    setup_client.put.assert_not_called()
    assert client.put.await_count == 3
    point_calls = client.put.await_args_list
    assert [len(call.kwargs["json"]["points"]) for call in point_calls] == [64, 64, 2]
    points = [point for call in point_calls for point in call.kwargs["json"]["points"]]
    assert [point["payload"]["chunk_index"] for point in points] == list(range(130))
    assert [point["payload"]["text"] for point in points] == [
        f"row-{index}" for index in range(130)
    ]
    assert [point["vector"] for point in points] == [
        [float(index), 0.5] for index in range(130)
    ]
    assert [point["id"] for point in points] == [
        str(uuid5(NAMESPACE_URL, f"drive-7/item-9/generation-42/{index}"))
        for index in range(130)
    ]


@pytest.mark.anyio
async def test_publish_stores_document_identity_and_discard_filters_generation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup_client, client = _mock_clients(monkeypatch, 404)
    store = QdrantDocumentVectorStore()
    point_response = Mock(status_code=200)
    delete_response = Mock(status_code=200)
    client.put.return_value = point_response
    client.post.return_value = delete_response
    document = IngestedDocument(
        drive_id="drive-7",
        item_id="item-9",
        title="Safety Report",
        generation_id="generation-42",
        chunks=(
            EmbeddedChunk(
                index=3,
                text="A finding",
                vector=tuple(0.25 for _ in range(config.openai.embedding_dimension)),
                page_number=8,
                sheet_name="Summary",
            ),
        ),
    )

    await store.publish(document)
    await store.discard("drive-7", "item-9", "generation-42")

    setup_client.get.assert_called_once()
    setup_client.put.assert_called_once()
    client.put.assert_awaited_once()
    point_upsert = client.put.await_args
    assert point_upsert.args[0].endswith("/points?wait=true")
    points = point_upsert.kwargs["json"]["points"]
    assert points[0]["payload"] == {
        "drive_id": "drive-7",
        "item_id": "item-9",
        "title": "Safety Report",
        "generation_id": "generation-42",
        "chunk_index": 3,
        "text": "A finding",
        "page_number": 8,
        "sheet_name": "Summary",
    }
    client.post.assert_awaited_once()
    delete_filter = client.post.await_args.kwargs["json"]["filter"]["must"]
    assert delete_filter == [
        {"key": "drive_id", "match": {"value": "drive-7"}},
        {"key": "item_id", "match": {"value": "item-9"}},
        {"key": "generation_id", "match": {"value": "generation-42"}},
    ]
