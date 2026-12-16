from collections.abc import AsyncIterator
from typing import cast, override
from urllib.parse import quote

from httpx import Response
from kiota_abstractions.base_request_configuration import RequestConfiguration
from kiota_abstractions.native_response_handler import NativeResponseHandler
from kiota_http.middleware.options import ResponseHandlerOption
from msgraph.graph_service_client import GraphServiceClient
from pydantic import BaseModel, Field, ValidationError

from domain.ports.documents.drive_browse_source import (
    DocumentDriveBrowseSource,
    DocumentDriveItem,
)
from domain.ports.documents.group_drive_source import GroupDriveLocation
from infrastructure.shared.msgraph import (
    RepeatedGraphNextLinkError,
    raise_for_graph_error,
    validate_graph_url,
)


class GraphDriveChild(BaseModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    folder: dict[str, object] | None = None
    file: dict[str, object] | None = None


class GraphDriveChildrenPage(BaseModel):
    value: list[GraphDriveChild]
    next_link: str | None = Field(default=None, alias="@odata.nextLink")


class GraphDriveItemParent(BaseModel):
    id: str | None = None
    drive_id: str | None = Field(default=None, alias="driveId")


class GraphDriveAccessItem(BaseModel):
    id: str | None = None
    name: str | None = None
    folder: dict[str, object] | None = None
    file: dict[str, object] | None = None
    remote_item: dict[str, object] | None = Field(default=None, alias="remoteItem")
    deleted: dict[str, object] | None = None
    parent_reference: GraphDriveItemParent | None = Field(
        default=None, alias="parentReference"
    )


class DocumentDriveBrowseSourceMsGraph(DocumentDriveBrowseSource):
    def __init__(self, client: GraphServiceClient) -> None:
        self.client: GraphServiceClient = client

    @override
    async def can_access_item(self, location: GroupDriveLocation, item_id: str) -> bool:
        return await self._get_accessible_item(location, item_id) is not None

    async def get_accessible_file_name(self, drive_id: str, item_id: str) -> str | None:
        """Check a known file identity directly with the delegated reader."""
        if drive_id in {"", ".", ".."} or item_id in {"", ".", ".."}:
            return None
        item = await self._get_access_item(drive_id, item_id)
        if item is None or item.file is None or item.folder is not None:
            return None
        return item.name

    @override
    async def get_accessible_item(
        self, location: GroupDriveLocation, item_id: str
    ) -> DocumentDriveItem | None:
        item = await self._get_accessible_item(location, item_id)
        if item is None or item.name is None or not item.name.strip():
            return None
        return DocumentDriveItem(
            item_id, item.name, "folder" if item.folder is not None else "file"
        )

    @override
    async def get_accessible_drive_root(
        self, location: GroupDriveLocation
    ) -> DocumentDriveItem | None:
        if not location.drive_id or location.drive_id in {".", ".."}:
            return None
        if location.root_item_id != "root":
            root = await self.get_accessible_item(location, location.root_item_id)
            return root if root is not None and root.kind == "folder" else None
        item = await self._get_access_item(location.drive_id, "root", drive_root=True)
        if (
            item is None
            or item.folder is None
            or not item.id
            or not item.name
            or not item.name.strip()
        ):
            return None
        return DocumentDriveItem(item.id, item.name, "folder")

    @override
    async def get_accessible_file_ancestors(
        self, location: GroupDriveLocation, item_id: str
    ) -> tuple[DocumentDriveItem, ...] | None:
        if not item_id or item_id in {".", ".."}:
            return None
        root = await self.get_accessible_drive_root(location)
        if root is None:
            return None
        item = await self._get_access_item(location.drive_id, item_id)
        if item is None or item.file is None or item.folder is not None:
            return None
        folders: list[DocumentDriveItem] = []
        seen_ids = {item_id}
        while True:
            parent = item.parent_reference
            if (
                parent is None
                or parent.drive_id != location.drive_id
                or not parent.id
                or parent.id in {".", ".."}
                or parent.id in seen_ids
            ):
                return None
            if parent.id == root.item_id:
                return (root, *reversed(folders))
            seen_ids.add(parent.id)
            item = await self._get_access_item(location.drive_id, parent.id)
            if (
                item is None
                or item.folder is None
                or not item.name
                or not item.name.strip()
            ):
                return None
            folders.append(DocumentDriveItem(parent.id, item.name, "folder"))

    async def _get_accessible_item(
        self, location: GroupDriveLocation, item_id: str
    ) -> GraphDriveAccessItem | None:
        if (
            not item_id
            or item_id in {".", ".."}
            or location.root_item_id in {".", ".."}
            or location.drive_id in {".", ".."}
        ):
            return None
        seen_ids: set[str] = set()
        current_id = item_id
        target: GraphDriveAccessItem | None = None
        while current_id not in seen_ids:
            seen_ids.add(current_id)
            item = await self._get_access_item(location.drive_id, current_id)
            if item is None or (current_id != item_id and item.folder is None):
                return None
            if current_id == item_id:
                target = item
            if location.root_item_id == "root" or current_id == location.root_item_id:
                return target
            parent = item.parent_reference
            if (
                parent is None
                or parent.drive_id != location.drive_id
                or not parent.id
                or parent.id in {".", ".."}
            ):
                return None
            current_id = parent.id
        return None

    async def _get_access_item(
        self, drive_id: str, item_id: str, *, drive_root: bool = False
    ) -> GraphDriveAccessItem | None:
        url = (
            "https://graph.microsoft.com/v1.0/drives/"
            f"{quote(drive_id, safe='')}/items/{quote(item_id, safe='')}"
        )
        if drive_root:
            url = f"https://graph.microsoft.com/v1.0/drives/{quote(drive_id, safe='')}/root"
        response = cast(
            Response | None,
            await self.client.drives.by_drive_id(drive_id)
            .items.by_drive_item_id(item_id)
            .with_url(url)
            .get(
                request_configuration=RequestConfiguration(
                    options=[ResponseHandlerOption(NativeResponseHandler())]
                )
            ),
        )
        if response is None or response.status_code in {403, 404}:
            return None
        raise_for_graph_error(response, "Graph rejected the drive item access check")
        try:
            item = GraphDriveAccessItem.model_validate_json(response.content)
        except ValidationError:
            return None
        parent_drive_id = (
            item.parent_reference.drive_id
            if item.parent_reference is not None
            else None
        )
        if (
            not item.id
            or item.id in {".", ".."}
            or (not drive_root and item.id != item_id)
            or (item.folder is None and item.file is None)
            or item.remote_item is not None
            or item.deleted is not None
            or parent_drive_id not in {None, drive_id}
        ):
            return None
        return item

    @override
    async def stream_folder_children(
        self, location: GroupDriveLocation, folder_path: tuple[str, ...]
    ) -> AsyncIterator[DocumentDriveItem]:
        builder = (
            self.client.drives.by_drive_id(location.drive_id)
            .items.by_drive_item_id(location.root_item_id)
            .children
        )
        drive_id = quote(location.drive_id, safe="")
        root = (
            "root"
            if location.root_item_id == "root"
            else f"items/{quote(location.root_item_id, safe='')}"
        )
        root_url = f"https://graph.microsoft.com/v1.0/drives/{drive_id}/{root}"
        path = "/".join(quote(segment, safe="") for segment in folder_path)
        next_url: str | None = (
            f"{root_url}:/{path}:/children" if path else f"{root_url}/children"
        )
        seen_urls: set[str] = set()
        while next_url is not None:
            validate_graph_url(next_url)
            if next_url in seen_urls:
                raise RepeatedGraphNextLinkError
            seen_urls.add(next_url)
            response = cast(
                Response | None,
                await builder.with_url(next_url).get(
                    request_configuration=RequestConfiguration(
                        options=[ResponseHandlerOption(NativeResponseHandler())]
                    )
                ),
            )
            if response is None:
                raise ValueError("Graph returned no drive children page")
            raise_for_graph_error(response, "Graph rejected the drive children request")
            page = GraphDriveChildrenPage.model_validate_json(response.content)
            for item in page.value:
                if item.folder is not None:
                    yield DocumentDriveItem(item.id, item.name, "folder")
                elif item.file is not None:
                    yield DocumentDriveItem(item.id, item.name, "file")
            next_url = page.next_link
