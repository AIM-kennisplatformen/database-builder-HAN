"""Fetch active HAN group members and their employee profiles from Graph."""

from collections.abc import AsyncGenerator, AsyncIterator
from typing import ClassVar, cast, override
from urllib.parse import quote, urlencode

from httpx import Response
from kiota_abstractions.base_request_configuration import RequestConfiguration
from kiota_abstractions.native_response_handler import NativeResponseHandler
from kiota_http.middleware.options import ResponseHandlerOption
from msgraph.generated.groups.item.transitive_members.graph_user.graph_user_request_builder import (
    GraphUserRequestBuilder,
)
from msgraph.graph_service_client import GraphServiceClient
from pydantic import BaseModel, ConfigDict, Field

from domain.models.employee import (
    Employee,
)
from domain.ports.employees.employee_source import EmployeeSource, EmployeeStreamItem
from infrastructure.employees.msgraph_profile import fetch_employee
from infrastructure.shared.msgraph import (
    RepeatedGraphNextLinkError,
    validate_graph_url,
)


class GraphGroupMember(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=True)

    id: str = Field(min_length=1)


class GraphGroupMemberPage(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=True)

    value: list[GraphGroupMember]
    count: int | None = Field(default=None, alias="@odata.count", ge=0)
    next_link: str | None = Field(default=None, alias="@odata.nextLink")


class EmployeeSourceMsGraph(EmployeeSource):
    def __init__(self, client: GraphServiceClient, group_id: str) -> None:
        self.client: GraphServiceClient = client
        self.group_id: str = group_id

    def _first_page_url(self, limit: int | None) -> str:
        query = urlencode(
            {
                "$count": "true",
                "$select": "id,accountEnabled,userType",
                "$filter": "accountEnabled eq true and userType eq 'Member'",
                "$top": min(limit or 999, 999),
            }
        )
        return (
            "https://graph.microsoft.com/v1.0/groups/"
            f"{quote(self.group_id, safe='')}/transitiveMembers/microsoft.graph.user?{query}"
        )

    async def fetch_employee(
        self, member_id: str, *, include_account_enabled: bool = False
    ) -> Employee:
        return await fetch_employee(
            self.client, member_id, include_account_enabled=include_account_enabled
        )

    async def _stream_member_pages(
        self, members: GraphUserRequestBuilder, limit: int | None
    ) -> AsyncIterator[GraphGroupMemberPage]:
        next_page_url: str | None = self._first_page_url(limit)
        seen_urls: set[str] = set()
        while next_page_url is not None:
            page_url = next_page_url
            validate_graph_url(page_url)
            if page_url in seen_urls:
                raise RepeatedGraphNextLinkError()
            seen_urls.add(page_url)
            page = await self._get_member_page(members, page_url)
            yield page
            next_page_url = page.next_link

    async def _get_member_page(
        self, members: GraphUserRequestBuilder, page_url: str
    ) -> GraphGroupMemberPage:
        config = RequestConfiguration(
            query_parameters=GraphUserRequestBuilder.GraphUserRequestBuilderGetQueryParameters(),
            options=[ResponseHandlerOption(NativeResponseHandler())],
        )
        config.headers.add("ConsistencyLevel", "eventual")
        response = cast(
            Response | None,
            await members.with_url(page_url).get(request_configuration=config),
        )
        if response is None:
            raise ValueError("Graph returned no member page")
        return GraphGroupMemberPage.model_validate_json(response.content)

    @staticmethod
    def _member_counts(
        page: GraphGroupMemberPage, limit: int | None
    ) -> tuple[int, int]:
        if page.count is None:
            raise ValueError("Graph did not return a group member count")
        available = page.count
        return (min(available, limit) if limit is not None else available, available)

    @override
    async def stream_employees(
        self, limit: int | None
    ) -> AsyncGenerator[EmployeeStreamItem]:
        if limit is not None and limit < 1:
            raise ValueError("limit must be positive")

        members = self.client.groups.by_group_id(
            self.group_id
        ).transitive_members.graph_user
        processed = 0
        total: int | None = None
        available = 0
        async for page in self._stream_member_pages(members, limit):
            if total is None:
                total, available = self._member_counts(page, limit)
            for member in page.value:
                employee = await self.fetch_employee(member.id)
                processed += 1
                yield EmployeeStreamItem(employee, total, available)
                if limit is not None and processed >= limit:
                    return
