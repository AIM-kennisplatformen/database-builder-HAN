"""Compose Microsoft Graph discovery, inventory, and content adapters."""

from collections.abc import AsyncIterator
from typing import override

from msgraph.graph_service_client import GraphServiceClient

from domain.models.documents.content_preparation import SourceFile
from domain.models.documents.metadata_selection import MetadataSelection
from domain.ports.documents.document_metadata_source import DocumentMetadataScan
from domain.ports.documents.document_source import DocumentSource
from domain.ports.documents.group_drive_source import GroupDriveLocation, UserGroup
from infrastructure.documents.document_content_source import (
    DocumentContentSourceMsGraph,
)
from infrastructure.documents.document_metadata_source.msgraph import (
    DocumentMetadataSourceSharePoint,
)
from infrastructure.documents.group_drive_source import GroupDriveSourceMsGraph


class DocumentSourceMsGraph(DocumentSource):
    """Share one Graph client across source responsibilities and own downloads."""

    def __init__(self, client: GraphServiceClient) -> None:
        self._groups: GroupDriveSourceMsGraph = GroupDriveSourceMsGraph(client)
        self._metadata: DocumentMetadataSourceSharePoint = (
            DocumentMetadataSourceSharePoint(client)
        )
        self._content: DocumentContentSourceMsGraph = DocumentContentSourceMsGraph(
            client
        )

    @override
    def stream_user_groups(self, user_id: str) -> AsyncIterator[UserGroup]:
        return self._groups.stream_user_groups(user_id)

    @override
    def stream_group_drive_locations(
        self, group_id: str
    ) -> AsyncIterator[GroupDriveLocation]:
        return self._groups.stream_group_drive_locations(group_id)

    @override
    async def scan_metadata(
        self,
        drive_id: str,
        selection: MetadataSelection,
        root_item_id: str,
        cursor: str | None,
        capture_relative_paths: bool = False,
    ) -> DocumentMetadataScan:
        return await self._metadata.scan_metadata(
            drive_id, selection, root_item_id, cursor, capture_relative_paths
        )

    @override
    async def get_content_version(self, drive_id: str, item_id: str) -> str | None:
        return await self._content.get_content_version(drive_id, item_id)

    @override
    async def download(
        self, principal_id: str, drive_id: str, item_id: str, filename: str
    ) -> SourceFile:
        return await self._content.download(principal_id, drive_id, item_id, filename)

    @override
    async def aclose(self) -> None:
        await self._content.aclose()
