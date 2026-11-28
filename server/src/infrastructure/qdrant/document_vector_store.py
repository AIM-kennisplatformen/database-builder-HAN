"""Qdrant REST adapter for generation-scoped document passages."""

from typing import override
from urllib.parse import quote
from uuid import NAMESPACE_URL, uuid5

import httpx

from config import config
from domain.exceptions.document_ingest_errors import QdrantUploadFailure
from domain.models.documents.content_preparation import EmbeddedChunk, IngestedDocument
from domain.ports.documents.document_vector_store import DocumentVectorStore

_POINTS_PER_BATCH = 64


class QdrantDocumentVectorStore(DocumentVectorStore):
    """Publish deterministic point IDs under a fresh per-document generation."""

    def __init__(self) -> None:
        self._collection: str = config.qdrant.collection
        base_url = f"http://{config.qdrant.host}:{config.qdrant.port_http}"
        headers = {"api-key": config.qdrant.api_key} if config.qdrant.api_key else {}
        timeout = httpx.Timeout(30.0, connect=5.0)
        with httpx.Client(
            base_url=base_url,
            headers=headers,
            timeout=timeout,
        ) as setup_client:
            collection_path = f"/collections/{quote(self._collection, safe='')}"
            response = setup_client.get(collection_path)
            if response.status_code != 200:
                if response.status_code != 404:
                    _ = response.raise_for_status()
                created = setup_client.put(
                    collection_path,
                    json={
                        "vectors": {
                            "size": config.openai.embedding_dimension,
                            "distance": "Cosine",
                        }
                    },
                )
                if created.status_code not in {200, 201, 409}:
                    _ = created.raise_for_status()
        self._client: httpx.AsyncClient = httpx.AsyncClient(
            base_url=base_url,
            headers=headers,
            timeout=timeout,
        )

    @override
    async def publish(self, document: IngestedDocument) -> None:
        if not document.chunks:
            raise ValueError("Cannot publish a document with no chunks")
        total_point_count = len(document.chunks)
        for batch_index, start in enumerate(
            range(0, total_point_count, _POINTS_PER_BATCH), start=1
        ):
            chunks = document.chunks[start : start + _POINTS_PER_BATCH]
            points = [self._point(document, chunk) for chunk in chunks]
            try:
                response = await self._client.put(
                    f"/collections/{quote(self._collection, safe='')}/points?wait=true",
                    json={"points": points},
                )
                _ = response.raise_for_status()
            except Exception as exc:
                http_status = None
                if isinstance(exc, httpx.HTTPStatusError):
                    http_status = exc.response.status_code
                raise QdrantUploadFailure(
                    total_point_count=total_point_count,
                    failed_batch_index=batch_index,
                    failed_batch_point_count=len(chunks),
                    completed_batch_count=batch_index - 1,
                    cause=exc,
                    http_status=http_status,
                ) from exc

    @staticmethod
    def _point(document: IngestedDocument, chunk: EmbeddedChunk) -> dict[str, object]:
        expected_dimension = config.openai.embedding_dimension
        if len(chunk.vector) != expected_dimension:
            raise ValueError(
                f"Embedding dimension {len(chunk.vector)} does not match configured dimension {expected_dimension}"
            )
        return {
            "id": str(
                uuid5(
                    NAMESPACE_URL,
                    f"{document.drive_id}/{document.item_id}/{document.generation_id}/{chunk.index}",
                )
            ),
            "vector": list(chunk.vector),
            "payload": {
                "drive_id": document.drive_id,
                "item_id": document.item_id,
                "title": document.title,
                "generation_id": document.generation_id,
                "chunk_index": chunk.index,
                "text": chunk.text,
                "page_number": chunk.page_number,
                "sheet_name": chunk.sheet_name,
            },
        }

    @override
    async def discard(self, drive_id: str, item_id: str, generation_id: str) -> None:
        response = await self._client.post(
            f"/collections/{quote(self._collection, safe='')}/points/delete?wait=true",
            json={
                "filter": {
                    "must": [
                        {"key": "drive_id", "match": {"value": drive_id}},
                        {"key": "item_id", "match": {"value": item_id}},
                        {
                            "key": "generation_id",
                            "match": {"value": generation_id},
                        },
                    ]
                }
            },
        )
        if response.status_code != 404:
            _ = response.raise_for_status()

    @override
    async def aclose(self) -> None:
        await self._client.aclose()
