from collections.abc import Sequence

from azure.core.credentials import TokenCredential
from azure.core.credentials_async import AsyncTokenCredential
from msgraph._request_builders import (
    DriveCollectionRequestBuilder,
    GroupCollectionRequestBuilder,
    TeamCollectionRequestBuilder,
    UserCollectionRequestBuilder,
    UserItemRequestBuilder,
)
from msgraph.graph_request_adapter import GraphRequestAdapter

class GraphServiceClient:
    def __init__(
        self,
        credentials: TokenCredential | AsyncTokenCredential | None = ...,
        scopes: Sequence[str] | None = ...,
        request_adapter: GraphRequestAdapter | None = ...,
    ) -> None: ...
    @property
    def drives(self) -> DriveCollectionRequestBuilder: ...
    @property
    def groups(self) -> GroupCollectionRequestBuilder: ...
    @property
    def teams(self) -> TeamCollectionRequestBuilder: ...
    @property
    def users(self) -> UserCollectionRequestBuilder: ...
    @property
    def me(self) -> UserItemRequestBuilder: ...
