"""Source contract for document discovery, inventory, and content."""

from typing import Protocol

from domain.ports.documents.document_content_source import DocumentContentSource
from domain.ports.documents.document_metadata_source import DocumentRefreshSource
from domain.ports.documents.group_drive_source import GroupDriveSource


class DocumentSource(
    GroupDriveSource, DocumentRefreshSource, DocumentContentSource, Protocol
):
    """Provide the source facts and bytes needed by document ingestion."""
