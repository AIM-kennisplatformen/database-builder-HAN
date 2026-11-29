from typing import Self

from httpx import Response
from kiota_abstractions.base_request_configuration import RequestConfiguration
from msgraph.generated.drives.item.items.item.delta.delta_request_builder import (
    DeltaRequestBuilder,
)
from msgraph.generated.groups.item.transitive_members.graph_user.graph_user_request_builder import (
    GraphUserRequestBuilder,
)

class RequestBuilder:
    async def get(
        self,
        request_configuration: RequestConfiguration[object]
        | RequestConfiguration[
            GraphUserRequestBuilder.GraphUserRequestBuilderGetQueryParameters
        ]
        | RequestConfiguration[
            UserItemRequestBuilder.UserItemRequestBuilderGetQueryParameters
        ]
        | None = ...,
    ) -> object | None: ...
    def with_url(self, raw_url: str) -> Self: ...

class ContentRequestBuilder(RequestBuilder):
    async def get(
        self, request_configuration: RequestConfiguration[object] | None = ...
    ) -> bytes | Response | None: ...

class DriveCollectionRequestBuilder:
    def by_drive_id(self, drive_id: str) -> DriveRequestBuilder: ...

class DriveRequestBuilder(RequestBuilder):
    @property
    def items(self) -> DriveItemsRequestBuilder: ...
    @property
    def root(self) -> RequestBuilder: ...

class DriveItemsRequestBuilder:
    def by_drive_item_id(self, item_id: str) -> DriveItemRequestBuilder: ...

class DriveItemRequestBuilder(RequestBuilder):
    @property
    def delta(self) -> DeltaRequestBuilder: ...
    @property
    def content(self) -> ContentRequestBuilder: ...

class GroupCollectionRequestBuilder:
    def by_group_id(self, group_id: str) -> GroupRequestBuilder: ...

class GroupRequestBuilder:
    @property
    def drives(self) -> RequestBuilder: ...
    @property
    def transitive_members(self) -> TransitiveMembersRequestBuilder: ...

class TransitiveMembersRequestBuilder:
    @property
    def graph_user(self) -> GraphUserRequestBuilder: ...

class UserCollectionRequestBuilder:
    def by_user_id(self, user_id: str) -> UserItemRequestBuilder: ...

class UserItemRequestBuilder(RequestBuilder):
    async def get(
        self,
        request_configuration: RequestConfiguration[object]
        | RequestConfiguration[UserItemRequestBuilderGetQueryParameters]
        | None = ...,
    ) -> UserItemResponse | None: ...
    @property
    def member_of(self) -> RequestBuilder: ...
    class UserItemRequestBuilderGetQueryParameters:
        def __init__(self, *, select: list[str] | None = ...) -> None: ...

class UserItemResponse:
    id: str | None

class TeamCollectionRequestBuilder:
    def by_team_id(self, team_id: str) -> TeamRequestBuilder: ...

class TeamRequestBuilder:
    @property
    def channels(self) -> ChannelCollectionRequestBuilder: ...

class ChannelCollectionRequestBuilder(RequestBuilder):
    def by_channel_id(self, channel_id: str) -> ChannelRequestBuilder: ...

class ChannelRequestBuilder:
    @property
    def files_folder(self) -> RequestBuilder: ...
