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
    EmployeeSelfReportedDetails,
    EmploymentDetails,
)
from domain.ports.employees.employee_source import EmployeeSource, EmployeeStreamItem
from domain.ports.employees.name_source import EmployeeNameSource
from domain.use_cases.employee_resolution import normalize_employee_name
from infrastructure.msgraph.base import RepeatedGraphNextLinkError, validate_graph_url


class GraphGroupMember(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=True)

    id: str = Field(min_length=1)


class GraphGroupMemberPage(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=True)

    value: list[GraphGroupMember]
    count: int | None = Field(default=None, alias="@odata.count", ge=0)
    next_link: str | None = Field(default=None, alias="@odata.nextLink")


class GraphEmployeeProfile(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=True)

    id: str = Field(min_length=1)
    display_name: str | None = Field(default=None, alias="displayName")
    given_name: str | None = Field(default=None, alias="givenName")
    surname: str | None = None
    mail: str | None = None
    company_name: str | None = Field(default=None, alias="companyName")
    department: str | None = None
    job_title: str | None = Field(default=None, alias="jobTitle")
    skills: list[str] | None = None
    responsibilities: list[str] | None = None
    interests: list[str] | None = None
    account_enabled: bool | None = Field(default=None, alias="accountEnabled")


GRAPH_EMPLOYEE_PROFILE_FIELDS = (
    "id",
    "displayName",
    "givenName",
    "surname",
    "mail",
    "companyName",
    "department",
    "jobTitle",
    "skills",
    "responsibilities",
    "interests",
)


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
        request = self.client.users.by_user_id(member_id)
        query = request.UserItemRequestBuilderGetQueryParameters(
            select=[
                *GRAPH_EMPLOYEE_PROFILE_FIELDS,
                *(["accountEnabled"] if include_account_enabled else []),
            ]
        )
        response = cast(
            Response | None,
            await request.get(
                request_configuration=RequestConfiguration(
                    query_parameters=query,
                    options=[ResponseHandlerOption(NativeResponseHandler())],
                )
            ),
        )
        if response is None:
            raise ValueError("Graph returned no employee profile")

        profile = GraphEmployeeProfile.model_validate_json(response.content)
        if profile.id != member_id:
            raise ValueError("Graph profile id differs from group member id")
        return Employee(
            id=profile.id,
            display_name=profile.display_name,
            given_name=profile.given_name,
            surname=profile.surname,
            mail=profile.mail,
            employment_details=EmploymentDetails(
                company_name=profile.company_name,
                department=profile.department,
                job_title=profile.job_title,
            ),
            self_reported_details=EmployeeSelfReportedDetails(
                skills=profile.skills,
                responsibilities=profile.responsibilities,
                interests=profile.interests,
            ),
            account_enabled=profile.account_enabled,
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


class GraphEmployeeNamePage(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=True)

    value: list[GraphEmployeeProfile]
    next_link: str | None = Field(default=None, alias="@odata.nextLink")


class EmployeeNameSourceMsGraph(EmployeeNameSource):
    """Read a directory once per import and fetch exact matching member profiles."""

    def __init__(self, client: GraphServiceClient) -> None:
        self._client: GraphServiceClient = client
        self._profiles_by_name: dict[str, dict[str, GraphEmployeeProfile]] | None = None

    async def _load_names(self) -> dict[str, dict[str, GraphEmployeeProfile]]:
        profiles_by_name: dict[str, dict[str, GraphEmployeeProfile]] = {}
        query = urlencode(
            {
                "$filter": "userType eq 'Member'",
                "$select": "id,givenName,surname,accountEnabled",
                "$top": 999,
            }
        )
        next_url: str | None = f"https://graph.microsoft.com/v1.0/users?{query}"
        seen_urls: set[str] = set()
        while next_url is not None:
            validate_graph_url(next_url)
            if next_url in seen_urls:
                raise RepeatedGraphNextLinkError()
            seen_urls.add(next_url)
            response = cast(
                Response | None,
                await self._client.users.with_url(next_url).get(
                    request_configuration=RequestConfiguration(
                        options=[ResponseHandlerOption(NativeResponseHandler())]
                    )
                ),
            )
            if response is None:
                raise ValueError("Graph returned no employee lookup page")
            _ = response.raise_for_status()
            page = GraphEmployeeNamePage.model_validate_json(response.content)
            for profile in page.value:
                if profile.given_name and profile.surname:
                    name = normalize_employee_name(
                        f"{profile.given_name} {profile.surname}"
                    )
                    profiles_by_name.setdefault(name, {})[profile.id] = profile
            next_url = page.next_link
        return profiles_by_name

    @override
    async def find_employees(self, name: str) -> list[Employee]:
        if self._profiles_by_name is None:
            self._profiles_by_name = await self._load_names()
        profiles = self._profiles_by_name.get(normalize_employee_name(name), {})
        if len(profiles) != 1:
            return [
                Employee(
                    id=profile.id,
                    given_name=profile.given_name,
                    surname=profile.surname,
                    account_enabled=profile.account_enabled,
                )
                for profile in profiles.values()
            ]
        employee_source = EmployeeSourceMsGraph(self._client, "")
        return [
            await employee_source.fetch_employee(
                next(iter(profiles)), include_account_enabled=True
            )
        ]
