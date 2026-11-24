from collections.abc import AsyncGenerator
from contextlib import aclosing, asynccontextmanager
from pathlib import Path

import httpx
import pytest
from kiota_abstractions.authentication.anonymous_authentication_provider import (
    AnonymousAuthenticationProvider,
)
from msgraph.graph_request_adapter import GraphRequestAdapter
from msgraph.graph_service_client import GraphServiceClient
from pydantic import ValidationError
from vcr.cassette import Cassette

from domain.models.employee import (
    Employee,
    EmployeeSelfReportedDetails,
    EmploymentDetails,
)
from domain.ports.employees.employee_source import EmployeeStreamItem
from infrastructure.msgraph.base import RepeatedGraphNextLinkError
from infrastructure.msgraph.employee_source import EmployeeSourceMsGraph

GROUP_ID = "group-example"
MEMBER_PATH = f"/v1.0/groups/{GROUP_ID}/transitiveMembers/microsoft.graph.user"
GRAPH_URL = "https://graph.microsoft.com"


@pytest.fixture
def vcr_config() -> dict[str, object]:
    return {
        "record_mode": "none",
        "filter_headers": ["authorization", "cookie", "proxy-authorization"],
        "filter_query_parameters": ["api_key", "access_token"],
        "match_on": ["method", "scheme", "host", "port", "path", "query", "body"],
        "allow_playback_repeats": False,
    }


@pytest.fixture(scope="module")
def vcr_cassette_dir() -> str:
    return str(Path(__file__).parents[3] / "fixtures" / "graph")


@asynccontextmanager
async def graph_client(
    transport: httpx.AsyncBaseTransport | None = None,
    *,
    requests: list[httpx.Request] | None = None,
) -> AsyncGenerator[GraphServiceClient]:
    async def capture(request: httpx.Request) -> None:
        if requests is not None:
            requests.append(request)

    async with httpx.AsyncClient(
        transport=transport, event_hooks={"request": [capture]}
    ) as http:
        adapter = GraphRequestAdapter(AnonymousAuthenticationProvider(), client=http)
        adapter.base_url = f"{GRAPH_URL}/v1.0"
        yield GraphServiceClient(request_adapter=adapter)


@pytest.mark.anyio
@pytest.mark.block_network
@pytest.mark.vcr
@pytest.mark.parametrize(
    "limit",
    [
        pytest.param(1, marks=pytest.mark.default_cassette("employee_source_limit_1")),
        pytest.param(2, marks=pytest.mark.default_cassette("employee_source_limit_2")),
    ],
)
async def test_employee_source_streams_employee_profiles(
    limit: int,
    vcr: Cassette,
) -> None:
    requests: list[httpx.Request] = []
    expected = [
        EmployeeStreamItem(
            Employee(
                id="employee-1",
                display_name="Redacted Employee 1",
                given_name="Redacted Given Name 1",
                surname="Redacted Surname",
                mail="employee-1@example.test",
                employment_details=EmploymentDetails(
                    "Redacted Company", "Redacted Department", "Redacted Role"
                ),
                self_reported_details=EmployeeSelfReportedDetails([], [], []),
            ),
            total=limit,
            available=7,
        ),
        EmployeeStreamItem(
            Employee(
                id="employee-2",
                display_name="Redacted Employee 2",
                given_name="Redacted Given Name 2",
                surname="Redacted Surname",
                mail="employee-2@example.test",
                employment_details=EmploymentDetails(
                    "Redacted Company", "Redacted Department", None
                ),
                self_reported_details=EmployeeSelfReportedDetails([], [], []),
            ),
            total=limit,
            available=7,
        ),
    ][:limit]

    async with graph_client(requests=requests) as client:
        source = EmployeeSourceMsGraph(client, GROUP_ID)
        async with aclosing(source.stream_employees(limit)) as stream:
            assert requests == []
            paths = [MEMBER_PATH]
            for item in expected:
                assert await anext(stream) == item
                paths.append(f"/v1.0/users/{item.employee.id}")
                assert [request.url.path for request in requests] == paths
            with pytest.raises(StopAsyncIteration):
                await anext(stream)
            assert [request.url.path for request in requests] == paths
            assert requests[0].headers["ConsistencyLevel"] == "eventual"
            assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("limit", "top", "expected_ids", "request_count"),
    [
        (None, "999", ["one", "two", "three"], 5),
        (1, "1", ["one"], 2),
        (2, "2", ["one", "two"], 3),
        (3, "3", ["one", "two", "three"], 5),
        (1000, "999", ["one", "two", "three"], 5),
    ],
)
async def test_employee_source_paginates_and_respects_limit(
    limit: int | None,
    top: str,
    expected_ids: list[str],
    request_count: int,
) -> None:
    next_link = f"{GRAPH_URL}{MEMBER_PATH}?%24skiptoken=page-2"
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) > 5:
            pytest.fail("Unexpected additional Graph request")
        if str(request.url) == next_link:
            return httpx.Response(200, json={"value": [{"id": "three"}]})
        if request.url.path == MEMBER_PATH:
            assert len(requests) == 1
            assert request.url.params["$top"] == top
            return httpx.Response(
                200,
                json={
                    "@odata.count": 3,
                    "@odata.nextLink": next_link,
                    "value": [{"id": "one"}, {"id": "two"}],
                },
            )
        if request.url.path in [
            f"/v1.0/users/{id_}" for id_ in ("one", "two", "three")
        ]:
            return httpx.Response(200, json={"id": request.url.path.rsplit("/", 1)[-1]})
        pytest.fail(f"Unexpected Graph request: {request.url}")

    async with graph_client(httpx.MockTransport(respond)) as client:
        source = EmployeeSourceMsGraph(client, GROUP_ID)
        async with aclosing(source.stream_employees(limit)) as stream:
            items = [item async for item in stream]

    assert [item.employee.id for item in items] == expected_ids
    assert [(item.total, item.available) for item in items] == [
        (len(expected_ids), 3)
    ] * len(expected_ids)
    expected_paths = [
        MEMBER_PATH,
        "/v1.0/users/one",
        "/v1.0/users/two",
        MEMBER_PATH,
        "/v1.0/users/three",
    ]
    assert [request.url.path for request in requests] == expected_paths[:request_count]
    assert all(
        request.headers["ConsistencyLevel"] == "eventual"
        for request in requests
        if request.url.path == MEMBER_PATH
    )


@pytest.mark.anyio
@pytest.mark.parametrize("limit", [0, -1])
async def test_employee_source_rejects_invalid_limit(limit: int) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        pytest.fail(f"Unexpected Graph request: {request.url}")

    async with graph_client(httpx.MockTransport(respond)) as client:
        source = EmployeeSourceMsGraph(client, GROUP_ID)
        async with aclosing(source.stream_employees(limit)) as stream:
            with pytest.raises(ValueError, match="limit must be positive"):
                await anext(stream)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("body", "error", "message"),
    [
        ({"value": []}, ValueError, "did not return a group member count"),
        ({"@odata.count": "1", "value": []}, ValidationError, None),
    ],
)
async def test_employee_source_rejects_invalid_member_page(
    body: dict[str, object],
    error: type[Exception],
    message: str | None,
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path == MEMBER_PATH
        return httpx.Response(200, json=body)

    async with graph_client(httpx.MockTransport(respond)) as client:
        source = EmployeeSourceMsGraph(client, GROUP_ID)
        async with aclosing(source.stream_employees(None)) as stream:
            with pytest.raises(error, match=message):
                await anext(stream)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("profile", "error", "message"),
    [
        ({"id": "other"}, ValueError, "profile id differs"),
        ({"id": "one", "skills": "Python"}, ValidationError, None),
    ],
)
async def test_employee_source_rejects_invalid_profile(
    profile: dict[str, object],
    error: type[Exception],
    message: str | None,
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == MEMBER_PATH:
            return httpx.Response(
                200, json={"@odata.count": 1, "value": [{"id": "one"}]}
            )
        assert request.url.path == "/v1.0/users/one"
        return httpx.Response(200, json=profile)

    async with graph_client(httpx.MockTransport(respond)) as client:
        source = EmployeeSourceMsGraph(client, GROUP_ID)
        async with aclosing(source.stream_employees(None)) as stream:
            with pytest.raises(error, match=message):
                await anext(stream)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "next_link",
    [
        "http://graph.microsoft.com/v1.0/users",
        "https://example.test/v1.0/users",
        "https://graph.microsoft.com/beta/users",
    ],
)
async def test_employee_source_rejects_invalid_next_link(next_link: str) -> None:
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert len(requests) == 1
        return httpx.Response(
            200, json={"@odata.count": 1, "value": [], "@odata.nextLink": next_link}
        )

    async with graph_client(httpx.MockTransport(respond)) as client:
        source = EmployeeSourceMsGraph(client, GROUP_ID)
        async with aclosing(source.stream_employees(None)) as stream:
            with pytest.raises(ValueError, match="outside the v1.0 API"):
                await anext(stream)


@pytest.mark.anyio
async def test_employee_source_rejects_repeated_next_link() -> None:
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert len(requests) == 1
        return httpx.Response(
            200,
            json={"@odata.count": 1, "value": [], "@odata.nextLink": str(request.url)},
        )

    async with graph_client(httpx.MockTransport(respond)) as client:
        source = EmployeeSourceMsGraph(client, GROUP_ID)
        async with aclosing(source.stream_employees(None)) as stream:
            with pytest.raises(RepeatedGraphNextLinkError):
                await anext(stream)


@pytest.mark.anyio
async def test_employee_source_propagates_transport_failure() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline transport failure", request=request)

    async with graph_client(httpx.MockTransport(respond)) as client:
        source = EmployeeSourceMsGraph(client, GROUP_ID)
        async with aclosing(source.stream_employees(None)) as stream:
            with pytest.raises(httpx.ConnectError, match="offline transport failure"):
                await anext(stream)
