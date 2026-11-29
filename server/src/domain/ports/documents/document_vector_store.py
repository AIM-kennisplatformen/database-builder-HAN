"""Interfaces for publishing document chunks to vector and graph stores."""

from typing import Protocol

from domain.models.documents.content_preparation import (
    IngestedDocument,
    PublishedDocumentGeneration,
)


class DocumentVectorStore(Protocol):
    async def publish(self, document: IngestedDocument) -> None: ...

    async def discard(
        self, drive_id: str, item_id: str, generation_id: str
    ) -> None: ...


class IngestedDocumentStore(Protocol):
    async def get_active_generation(
        self, drive_id: str, item_id: str
    ) -> PublishedDocumentGeneration | None: ...

    async def mark_ingested(self, document: IngestedDocument) -> None: ...
