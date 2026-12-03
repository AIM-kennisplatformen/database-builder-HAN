"""Source contract for document discovery, inventory, and content."""

from typing import Protocol

from domain.ports.documents.content_source import DocumentContentSource
from domain.ports.documents.group_drive_source import GroupDriveSource
from domain.ports.documents.metadata_source import DocumentRefreshSource


class DocumentSource(
    GroupDriveSource, DocumentRefreshSource, DocumentContentSource, Protocol
):
    """Provide the source facts and bytes needed by document ingestion."""
