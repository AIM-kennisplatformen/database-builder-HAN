from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Literal, Protocol

from domain.ports.documents.group_drive_source import GroupDriveLocation


@dataclass(frozen=True)
class DocumentDriveItem:
    item_id: str
    name: str
    kind: Literal["folder", "file"]


class DocumentDriveBrowseSource(Protocol):
    async def get_accessible_item(
        self, location: GroupDriveLocation, item_id: str
    ) -> DocumentDriveItem | None: ...

    async def get_accessible_drive_root(
        self, location: GroupDriveLocation
    ) -> DocumentDriveItem | None: ...

    async def get_accessible_file_ancestors(
        self, location: GroupDriveLocation, item_id: str
    ) -> tuple[DocumentDriveItem, ...] | None: ...

    async def can_access_item(
        self, location: GroupDriveLocation, item_id: str
    ) -> bool: ...

    def stream_folder_children(
        self, location: GroupDriveLocation, folder_path: tuple[str, ...]
    ) -> AsyncIterator[DocumentDriveItem]: ...
