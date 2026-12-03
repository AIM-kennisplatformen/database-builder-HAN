"""Fetch active HAN group members and their employee profiles from Graph."""

from typing import ClassVar, cast, override
from urllib.parse import urlencode

from httpx import Response
from kiota_abstractions.base_request_configuration import RequestConfiguration
from kiota_abstractions.native_response_handler import NativeResponseHandler
from kiota_http.middleware.options import ResponseHandlerOption
from msgraph.graph_service_client import GraphServiceClient
from pydantic import BaseModel, ConfigDict, Field

from domain.models.employee import (
    Employee,
)
from domain.ports.employees.name_source import EmployeeNameSource
from domain.use_cases.employee_resolution import normalize_employee_name
from infrastructure.employees.msgraph_profile import (
    GraphEmployeeProfile,
    fetch_employee,
)
from infrastructure.shared.msgraph import (
    RepeatedGraphNextLinkError,
    validate_graph_url,
)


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
        return [
            await fetch_employee(
                self._client, next(iter(profiles)), include_account_enabled=True
            )
        ]
