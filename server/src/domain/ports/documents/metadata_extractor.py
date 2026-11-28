"""Interface for optional extraction of targeted document metadata."""

from typing import Protocol

from domain.models.documents.content_preparation import DocumentSection

MetadataValue = str | int | float | bool | None


class MetadataExtractor(Protocol):
    async def extract(
        self, sections: tuple[DocumentSection, ...], fields: tuple[str, ...]
    ) -> dict[str, MetadataValue]: ...
