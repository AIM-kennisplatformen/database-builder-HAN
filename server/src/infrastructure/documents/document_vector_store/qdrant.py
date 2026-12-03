"""Qdrant SDK adapter for generation-scoped document passages."""

from typing import override
from uuid import NAMESPACE_URL, uuid5

from qdrant_client import models
from qdrant_client.http.exceptions import UnexpectedResponse

from config import config
from domain.exceptions.document_ingest_errors import QdrantUploadFailure
from domain.models.documents.content_preparation import EmbeddedChunk, IngestedDocument
from domain.ports.documents.document_vector_store import DocumentVectorStore
from infrastructure.documents.document_vector_store.qdrant_base import QdrantBase

_POINTS_PER_BATCH = 64


class QdrantDocumentVectorStore(DocumentVectorStore):
    """Publish deterministic point IDs under a fresh per-document generation."""

    def __init__(self, base: QdrantBase) -> None:
        self._base: QdrantBase = base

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
                _ = await self._base.client.upsert(
                    collection_name=self._base.collection,
                    points=points,
                    wait=True,
                )
            except Exception as exc:
                if isinstance(exc, UnexpectedResponse):
                    status_code = exc.status_code
                else:
                    status_code = None
                raise QdrantUploadFailure(
                    total_point_count=total_point_count,
                    failed_batch_index=batch_index,
                    failed_batch_point_count=len(chunks),
                    completed_batch_count=batch_index - 1,
                    cause=exc,
                    http_status=status_code,
                ) from exc

    @staticmethod
    def _point(document: IngestedDocument, chunk: EmbeddedChunk) -> models.PointStruct:
        expected_dimension = config.openai.embedding_dimension
        if len(chunk.vector) != expected_dimension:
            raise ValueError(
                f"Embedding dimension {len(chunk.vector)} does not match configured dimension {expected_dimension}"
            )
        return models.PointStruct(
            id=str(
                uuid5(
                    NAMESPACE_URL,
                    f"{document.drive_id}/{document.item_id}/{document.generation_id}/{chunk.index}",
                )
            ),
            vector=list(chunk.vector),
            payload={
                "drive_id": document.drive_id,
                "item_id": document.item_id,
                "title": document.title,
                "generation_id": document.generation_id,
                "chunk_index": chunk.index,
                "text": chunk.text,
                "page_number": chunk.page_number,
                "sheet_name": chunk.sheet_name,
            },
        )

    @override
    async def discard(self, drive_id: str, item_id: str, generation_id: str) -> None:
        try:
            _ = await self._base.client.delete(
                collection_name=self._base.collection,
                points_selector=models.FilterSelector(
                    filter=models.Filter(
                        must=[
                            models.FieldCondition(
                                key="drive_id", match=models.MatchValue(value=drive_id)
                            ),
                            models.FieldCondition(
                                key="item_id", match=models.MatchValue(value=item_id)
                            ),
                            models.FieldCondition(
                                key="generation_id",
                                match=models.MatchValue(value=generation_id),
                            ),
                        ]
                    )
                ),
                wait=True,
            )
        except UnexpectedResponse as exc:
            if exc.status_code != 404:
                raise
