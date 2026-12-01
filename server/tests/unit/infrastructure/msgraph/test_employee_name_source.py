from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import httpx
import pytest
from kiota_abstractions.authentication.anonymous_authentication_provider import (
    AnonymousAuthenticationProvider,
)
from msgraph.graph_request_adapter import GraphRequestAdapter
from msgraph.graph_service_client import GraphServiceClient

from infrastructure.msgraph.employee_source import EmployeeNameSourceMsGraph


@asynccontextmanager
async def graph_client(
    transport: httpx.AsyncBaseTransport,
) -> AsyncGenerator[GraphServiceClient]:
    async with httpx.AsyncClient(transport=transport) as http:
        adapter = GraphRequestAdapter(AnonymousAuthenticationProvider(), client=http)
        adapter.base_url = "https://graph.microsoft.com/v1.0"
        yield GraphServiceClient(request_adapter=adapter)


@pytest.mark.anyio
async def test_employee_lookup_includes_inactive_members_and_preserves_surname_order() -> (
    None
):
    requests: list[httpx.Request] = []
    next_link = "https://graph.microsoft.com/v1.0/users?$skiptoken=next"

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.params.get("$skiptoken") == "next":
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": "inactive-1",
                            "givenName": "Noor",
                            "surname": "Vries de",
                            "accountEnabled": False,
                        }
                    ]
                },
            )
        if request.url.path == "/v1.0/users":
            assert request.url.params["$filter"] == "userType eq 'Member'"
            assert "accountEnabled" in request.url.params["$select"].split(",")
            return httpx.Response(200, json={"value": [], "@odata.nextLink": next_link})
        assert request.url.path == "/v1.0/users/inactive-1"
        return httpx.Response(
            200,
            json={
                "id": "inactive-1",
                "givenName": "Noor",
                "surname": "Vries de",
                "displayName": "Noor de Vries",
                "accountEnabled": False,
            },
        )

    async with graph_client(httpx.MockTransport(respond)) as client:
        source = EmployeeNameSourceMsGraph(client)
        assert await source.find_employees("Noor de Vries") == []
        employees = await source.find_employees(" NOOR  Vries de ")
        assert len(employees) == 1
        employee = employees[0]
        assert employee.id == "inactive-1"
        assert employee.given_name == "Noor"
        assert employee.surname == "Vries de"
        assert employee.display_name == "Noor de Vries"
        assert employee.account_enabled is False

    assert [request.url.path for request in requests] == [
        "/v1.0/users",
        "/v1.0/users",
        "/v1.0/users/inactive-1",
    ]


@pytest.mark.anyio
async def test_employee_lookup_returns_ambiguity_without_selecting_a_profile() -> None:
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.url.path == "/v1.0/users"
        return httpx.Response(
            200,
            json={
                "value": [
                    {"id": "employee-1", "givenName": "Noor", "surname": "Vries de"},
                    {"id": "employee-2", "givenName": "Noor", "surname": "Vries de"},
                ]
            },
        )

    async with graph_client(httpx.MockTransport(respond)) as client:
        source = EmployeeNameSourceMsGraph(client)
        matches = await source.find_employees("Noor Vries de")

    assert {employee.id for employee in matches} == {"employee-1", "employee-2"}
    assert len(requests) == 1
