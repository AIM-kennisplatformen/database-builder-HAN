"""Compose Microsoft Graph discovery, inventory, and content adapters."""

from collections.abc import AsyncIterator
from typing import override

from msgraph.graph_service_client import GraphServiceClient

from domain.models.documents.content_preparation import SourceFile
from domain.models.documents.metadata_selection import MetadataSelection
from domain.ports.documents.drive_browse_source import DocumentDriveItem
from domain.ports.documents.group_drive_source import GroupDriveLocation, UserGroup
from domain.ports.documents.metadata_source import DocumentMetadataScan
from domain.ports.documents.source import DocumentSource
from infrastructure.documents.content_source import (
    DocumentContentSourceMsGraph,
)
from infrastructure.documents.drive_browse_source import (
    DocumentDriveBrowseSourceMsGraph,
)
from infrastructure.documents.group_drive_source import GroupDriveSourceMsGraph
from infrastructure.documents.metadata_source.msgraph import (
    DocumentMetadataSourceSharePoint,
)


class DocumentSourceMsGraph(DocumentSource):
    """Share one Graph client across source responsibilities and own downloads."""

    def __init__(self, client: GraphServiceClient) -> None:
        self._groups: GroupDriveSourceMsGraph = GroupDriveSourceMsGraph(client)
        self._browse: DocumentDriveBrowseSourceMsGraph = (
            DocumentDriveBrowseSourceMsGraph(client)
        )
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
    async def get_accessible_item(
        self, location: GroupDriveLocation, item_id: str
    ) -> DocumentDriveItem | None:
        return await self._browse.get_accessible_item(location, item_id)

    @override
    async def get_accessible_drive_root(
        self, location: GroupDriveLocation
    ) -> DocumentDriveItem | None:
        return await self._browse.get_accessible_drive_root(location)

    @override
    async def get_accessible_file_ancestors(
        self, location: GroupDriveLocation, item_id: str
    ) -> tuple[DocumentDriveItem, ...] | None:
        return await self._browse.get_accessible_file_ancestors(location, item_id)

    @override
    async def can_access_item(self, location: GroupDriveLocation, item_id: str) -> bool:
        return await self._browse.can_access_item(location, item_id)

    @override
    def stream_folder_children(
        self, location: GroupDriveLocation, folder_path: tuple[str, ...]
    ) -> AsyncIterator[DocumentDriveItem]:
        return self._browse.stream_folder_children(location, folder_path)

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
