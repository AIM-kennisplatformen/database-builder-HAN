"""Interface for downloading document content from an external source."""

from typing import Protocol

from domain.models.documents.content_preparation import SourceFile


class DocumentContentSource(Protocol):
    async def get_content_version(self, drive_id: str, item_id: str) -> str | None: ...

    async def download(
        self, principal_id: str, drive_id: str, item_id: str, filename: str
    ) -> SourceFile: ...

    async def aclose(self) -> None: ...
