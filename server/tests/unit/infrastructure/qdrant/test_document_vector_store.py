from unittest.mock import AsyncMock, Mock
from uuid import NAMESPACE_URL, uuid5

import pytest
from qdrant_client import AsyncQdrantClient, QdrantClient, models

from config import config
from domain.exceptions.document_ingest_errors import QdrantUploadFailure
from domain.models.documents.content_preparation import EmbeddedChunk, IngestedDocument
from infrastructure.qdrant.base import QdrantBase
from infrastructure.qdrant.document_vector_store import QdrantDocumentVectorStore


def _mock_clients(
    monkeypatch: pytest.MonkeyPatch,
    *,
    collection_exists: bool = True,
) -> tuple[Mock, AsyncMock, Mock, Mock]:
    setup_client = Mock(spec=QdrantClient)
    setup_client.collection_exists.return_value = collection_exists
    runtime_client = AsyncMock(spec=AsyncQdrantClient)
    setup_factory = Mock(return_value=setup_client)
    runtime_factory = Mock(return_value=runtime_client)
    monkeypatch.setattr("infrastructure.qdrant.base.QdrantClient", setup_factory)
    monkeypatch.setattr(
        "infrastructure.qdrant.base.AsyncQdrantClient",
        runtime_factory,
    )
    return setup_client, runtime_client, setup_factory, runtime_factory


def _document(chunk_count: int, dimension: int) -> IngestedDocument:
    return IngestedDocument(
        drive_id="drive-7",
        item_id="item-9",
        title="Batch report",
        generation_id="generation-42",
        chunks=tuple(
            EmbeddedChunk(
                index=index,
                text=f"row-{index}",
                vector=tuple(float(index) for _ in range(dimension)),
                page_number=index + 1,
                sheet_name="Summary",
            )
            for index in range(chunk_count)
        ),
    )


@pytest.mark.anyio
async def test_initialization_creates_cosine_collection_when_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.openai, "embedding_dimension", 2)
    setup_client, runtime_client, _, _ = _mock_clients(
        monkeypatch, collection_exists=False
    )

    base = QdrantBase()
    QdrantDocumentVectorStore(base)

    setup_client.collection_exists.assert_called_once_with(config.qdrant.collection)
    setup_client.create_collection.assert_called_once_with(
        collection_name=config.qdrant.collection,
        vectors_config=models.VectorParams(size=2, distance=models.Distance.COSINE),
    )
    assert base.collection == config.qdrant.collection
    await base.aclose()
    setup_client.close.assert_called_once_with()
    runtime_client.close.assert_awaited_once_with()


@pytest.mark.anyio
async def test_publish_batches_typed_points_by_64_and_preserves_order_and_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.openai, "embedding_dimension", 2)
    setup_client, client, setup_factory, runtime_factory = _mock_clients(monkeypatch)
    base = QdrantBase()
    store = QdrantDocumentVectorStore(base)
    document = _document(130, 2)

    await store.publish(document)
    await base.aclose()

    setup_client.create_collection.assert_not_called()
    assert client.upsert.await_count == 3
    upsert_calls = client.upsert.await_args_list
    assert [len(call.kwargs["points"]) for call in upsert_calls] == [64, 64, 2]
    points = [point for call in upsert_calls for point in call.kwargs["points"]]
    assert all(isinstance(point, models.PointStruct) for point in points)
    assert [point.payload["chunk_index"] for point in points] == list(range(130))
    assert [point.payload["text"] for point in points] == [
        f"row-{index}" for index in range(130)
    ]
    assert [point.vector for point in points] == [
        [float(index), float(index)] for index in range(130)
    ]
    assert [point.id for point in points] == [
        str(uuid5(NAMESPACE_URL, f"drive-7/item-9/generation-42/{index}"))
        for index in range(130)
    ]
    assert all(call.kwargs["wait"] is True for call in upsert_calls)
    client.close.assert_awaited_once_with()
    setup_factory.assert_called_once()
    runtime_factory.assert_called_once()


@pytest.mark.anyio
async def test_discard_deletes_only_points_from_requested_generation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, client, _, _ = _mock_clients(monkeypatch)
    base = QdrantBase()
    store = QdrantDocumentVectorStore(base)

    await store.discard("drive-7", "item-9", "generation-42")

    client.delete.assert_awaited_once()
    call = client.delete.await_args
    assert call.kwargs["collection_name"] == config.qdrant.collection
    assert call.kwargs["wait"] is True
    selector = call.kwargs["points_selector"]
    assert isinstance(selector, models.FilterSelector)
    assert selector.filter == models.Filter(
        must=[
            models.FieldCondition(
                key="drive_id", match=models.MatchValue(value="drive-7")
            ),
            models.FieldCondition(
                key="item_id", match=models.MatchValue(value="item-9")
            ),
            models.FieldCondition(
                key="generation_id", match=models.MatchValue(value="generation-42")
            ),
        ]
    )
    await base.aclose()


@pytest.mark.anyio
async def test_publish_failure_preserves_batch_diagnostics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.openai, "embedding_dimension", 2)
    _, client, _, _ = _mock_clients(monkeypatch)
    client.upsert.side_effect = [None, RuntimeError("Qdrant unavailable")]
    base = QdrantBase()
    store = QdrantDocumentVectorStore(base)
    document = _document(70, 2)

    with pytest.raises(QdrantUploadFailure) as raised:
        await store.publish(document)

    assert raised.value.diagnostics == {
        "total_point_count": 70,
        "failed_batch_index": 2,
        "failed_batch_point_count": 6,
        "completed_batch_count": 1,
        "exception_type": "RuntimeError",
    }
    await base.aclose()


@pytest.mark.anyio
async def test_stores_share_one_base_without_constructing_additional_clients(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.openai, "embedding_dimension", 2)
    _, runtime_client, setup_factory, runtime_factory = _mock_clients(monkeypatch)
    base = QdrantBase()

    first = QdrantDocumentVectorStore(base)
    second = QdrantDocumentVectorStore(base)
    document = _document(1, 2)

    await first.publish(document)
    await second.publish(document)

    setup_factory.assert_called_once()
    runtime_factory.assert_called_once()
    assert runtime_client.upsert.await_count == 2
    await base.aclose()
