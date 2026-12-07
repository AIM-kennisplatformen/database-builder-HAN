import json
from collections.abc import AsyncGenerator
from contextlib import aclosing, asynccontextmanager
from time import monotonic
from urllib.parse import unquote, urlsplit

import anyio
import httpx
import pytest
from kiota_abstractions.authentication.anonymous_authentication_provider import (
    AnonymousAuthenticationProvider,
)
from msgraph.graph_request_adapter import GraphRequestAdapter
from msgraph.graph_service_client import GraphServiceClient
from msgraph_core.graph_client_factory import GraphClientFactory
from pydantic import ValidationError
from vcr.cassette import Cassette

from domain.models.employee import (
    Employee,
    EmployeeSelfReportedDetails,
    EmploymentDetails,
)
from domain.ports.employees.source import (
    EmployeeStreamItem,
    EmployeeSyncActivity,
    EmployeeSyncPhase,
)
from infrastructure.employees.source import EmployeeSourceMsGraph
from infrastructure.shared.msgraph import RepeatedGraphNextLinkError

GROUP_ID = "group-example"
MEMBER_PATH = f"/v1.0/groups/{GROUP_ID}/transitiveMembers/microsoft.graph.user"
GRAPH_URL = "https://graph.microsoft.com"


@asynccontextmanager
async def graph_client(
    transport: httpx.AsyncBaseTransport | None = None,
    *,
    requests: list[httpx.Request] | None = None,
    middleware: bool = False,
) -> AsyncGenerator[GraphServiceClient]:
    async def capture(request: httpx.Request) -> None:
        if requests is not None:
            requests.append(request)

    async with httpx.AsyncClient(
        transport=transport, event_hooks={"request": [capture]}
    ) as http:
        if middleware:
            GraphClientFactory.create_with_default_middleware(client=http)
        adapter = GraphRequestAdapter(AnonymousAuthenticationProvider(), client=http)
        adapter.base_url = f"{GRAPH_URL}/v1.0"
        yield GraphServiceClient(request_adapter=adapter)


def build_employee_source(
    client: GraphServiceClient,
    *,
    profile_batch_size: int = 10,
    profile_retries: int = 3,
    profile_batch_interval_seconds: float = 1.0,
) -> EmployeeSourceMsGraph:
    return EmployeeSourceMsGraph(
        client,
        GROUP_ID,
        profile_batch_size=profile_batch_size,
        profile_retries=profile_retries,
        profile_batch_interval_seconds=profile_batch_interval_seconds,
    )


async def stream_records(
    source: EmployeeSourceMsGraph, limit: int | None
) -> AsyncGenerator[EmployeeStreamItem]:
    async with aclosing(source.stream_employees(limit)) as updates:
        async for update in updates:
            if isinstance(update, EmployeeStreamItem):
                yield update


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
        source = build_employee_source(client)
        async with aclosing(stream_records(source, limit)) as stream:
            assert requests == []
            paths = [MEMBER_PATH, "/v1.0/$batch"]
            for item in expected:
                assert await anext(stream) == item
            with pytest.raises(StopAsyncIteration):
                await anext(stream)
            assert [request.url.path for request in requests] == paths
            assert requests[0].headers["ConsistencyLevel"] == "eventual"
            assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("limit", "top", "expected_ids", "request_count"),
    [
        (None, "999", ["one", "two", "three"], 4),
        (1, "1", ["one"], 2),
        (2, "2", ["one", "two"], 2),
        (3, "3", ["one", "two", "three"], 4),
        (1000, "999", ["one", "two", "three"], 4),
        (10**30, "999", ["one", "two", "three"], 4),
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
        if request.url.path == "/v1.0/$batch":
            assert request.method == "POST"
            entries = json.loads(request.content)["requests"]
            return httpx.Response(
                200,
                json={
                    "responses": [
                        {
                            "id": entry["id"],
                            "status": 200,
                            "body": {
                                "id": unquote(
                                    urlsplit(entry["url"]).path.rsplit("/", 1)[-1]
                                )
                            },
                        }
                        for entry in reversed(entries)
                    ]
                },
            )
        pytest.fail(f"Unexpected Graph request: {request.url}")

    async with graph_client(httpx.MockTransport(respond)) as client:
        source = build_employee_source(client)
        async with aclosing(stream_records(source, limit)) as stream:
            items = [item async for item in stream]

    assert [item.employee.id for item in items] == expected_ids
    assert [(item.total, item.available) for item in items] == [
        (len(expected_ids), 3)
    ] * len(expected_ids)
    expected_paths = [
        MEMBER_PATH,
        "/v1.0/$batch",
        MEMBER_PATH,
        "/v1.0/$batch",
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
        source = build_employee_source(client)
        async with aclosing(stream_records(source, limit)) as stream:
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
        source = build_employee_source(client)
        async with aclosing(stream_records(source, None)) as stream:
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
        assert request.url.path == "/v1.0/$batch"
        return httpx.Response(
            200, json={"responses": [{"id": "1", "status": 200, "body": profile}]}
        )

    async with graph_client(httpx.MockTransport(respond)) as client:
        source = build_employee_source(client)
        async with aclosing(stream_records(source, None)) as stream:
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
        source = build_employee_source(client)
        async with aclosing(stream_records(source, None)) as stream:
            with pytest.raises(ValueError, match=r"outside the v1\.0 API"):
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
        source = build_employee_source(client)
        async with aclosing(stream_records(source, None)) as stream:
            with pytest.raises(RepeatedGraphNextLinkError):
                await anext(stream)


@pytest.mark.anyio
async def test_employee_source_propagates_transport_failure() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline transport failure", request=request)

    async with graph_client(httpx.MockTransport(respond)) as client:
        source = build_employee_source(client)
        async with aclosing(stream_records(source, None)) as stream:
            with pytest.raises(httpx.ConnectError, match="offline transport failure"):
                await anext(stream)


@pytest.mark.anyio
async def test_employee_source_batches_profiles_and_stops_fetching_on_close() -> None:
    batches: list[list[dict[str, str]]] = []
    batch_started_at: list[float] = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == MEMBER_PATH:
            return httpx.Response(
                200,
                json={"@odata.count": 45, "value": [{"id": str(i)} for i in range(45)]},
            )
        assert request.method == "POST"
        assert request.url.path == "/v1.0/$batch"
        entries = json.loads(request.content)["requests"]
        assert 1 <= len(entries) <= 20
        assert all(entry["method"] == "GET" for entry in entries)
        batches.append(entries)
        batch_started_at.append(monotonic())
        return httpx.Response(
            200,
            json={
                "responses": [
                    {
                        "id": entry["id"],
                        "status": 200,
                        "body": {"id": urlsplit(entry["url"]).path.rsplit("/", 1)[-1]},
                    }
                    for entry in reversed(entries)
                ]
            },
        )

    async with graph_client(httpx.MockTransport(respond)) as client:
        source = build_employee_source(
            client, profile_batch_size=3, profile_batch_interval_seconds=0.1
        )
        async with aclosing(stream_records(source, None)) as stream:
            items = [await anext(stream) for _ in range(4)]
        assert [item.employee.id for item in items] == ["0", "1", "2", "3"]
        assert [len(batch) for batch in batches] == [3, 3]
        assert batch_started_at[1] - batch_started_at[0] >= 0.09
        for entry in batches[0]:
            assert set(httpx.URL(entry["url"]).params["$select"].split(",")) == {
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
            }
        await anyio.lowlevel.checkpoint()
        assert len(batches) == 2


@pytest.mark.anyio
@pytest.mark.parametrize("status", [429, 503, 504])
async def test_employee_source_retries_only_failed_subrequests(status: int) -> None:
    batches: list[list[str]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == MEMBER_PATH:
            return httpx.Response(
                200, json={"@odata.count": 2, "value": [{"id": "one"}, {"id": "two"}]}
            )
        entries = json.loads(request.content)["requests"]
        batches.append([entry["id"] for entry in entries])
        if len(batches) == 1:
            return httpx.Response(
                200,
                json={
                    "responses": [
                        {
                            "id": "2",
                            "status": status,
                            "headers": {"retry-after": "0"},
                            "body": {},
                        },
                        {"id": "1", "status": 200, "body": {"id": "one"}},
                    ]
                },
            )
        assert batches[-1] == ["2"]
        return httpx.Response(
            200, json={"responses": [{"id": "2", "status": 200, "body": {"id": "two"}}]}
        )

    async with graph_client(httpx.MockTransport(respond)) as client:
        source = build_employee_source(client)
        async with aclosing(stream_records(source, None)) as stream:
            items = [item async for item in stream]
    assert [item.employee.id for item in items] == ["one", "two"]
    assert batches == [["1", "2"], ["2"]]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("status", "profile_retries", "expected_attempts"),
    [
        (400, 2, 1),
        (403, 2, 1),
        (404, 2, 1),
        (429, 2, 3),
        (503, 2, 3),
        (504, 2, 3),
        (429, 0, 1),
    ],
)
async def test_employee_source_bounds_subrequest_retries_and_yields_earlier_success(
    status: int,
    profile_retries: int,
    expected_attempts: int,
) -> None:
    batches: list[list[str]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == MEMBER_PATH:
            return httpx.Response(
                200, json={"@odata.count": 2, "value": [{"id": "one"}, {"id": "two"}]}
            )
        entries = json.loads(request.content)["requests"]
        batches.append([entry["id"] for entry in entries])
        responses: list[dict[str, object]] = [
            {
                "id": "2",
                "status": status,
                "headers": {"Retry-After": "0"},
                "body": {"error": {"code": "failed"}},
            }
        ]
        if len(batches) == 1:
            responses.append({"id": "1", "status": 200, "body": {"id": "one"}})
        return httpx.Response(200, json={"responses": responses})

    async with graph_client(httpx.MockTransport(respond)) as client:
        source = build_employee_source(client, profile_retries=profile_retries)
        async with aclosing(stream_records(source, None)) as stream:
            assert (await anext(stream)).employee.id == "one"
            with pytest.raises(ValueError, match="subrequest returned HTTP"):
                await anext(stream)
    assert len(batches) == expected_attempts
    assert all(batch == ["2"] for batch in batches[1:])


@pytest.mark.anyio
async def test_employee_source_retries_throttled_outer_batch_response() -> None:
    attempts = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        target = request.url.path == "/v1.0/$batch"
        if target:
            attempts += 1
            if attempts == 1:
                return httpx.Response(
                    429,
                    headers={"Retry-After": "1"},
                    json={"error": {"code": "retry"}},
                )
        if request.url.path == MEMBER_PATH:
            return httpx.Response(
                200, json={"@odata.count": 1, "value": [{"id": "one"}]}
            )
        return httpx.Response(
            200, json={"responses": [{"id": "1", "status": 200, "body": {"id": "one"}}]}
        )

    async with graph_client(httpx.MockTransport(respond), middleware=True) as client:
        source = build_employee_source(client)
        async with aclosing(stream_records(source, None)) as stream:
            assert [item.employee.id async for item in stream] == ["one"]
    assert attempts == 2


@pytest.mark.anyio
@pytest.mark.parametrize("headers", [{"Retry-After": "1"}, {"retry-after": "1"}, {}])
async def test_employee_source_can_cancel_retry_wait_without_more_requests(
    headers: dict[str, str],
) -> None:
    batch_count = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal batch_count
        if request.url.path == MEMBER_PATH:
            return httpx.Response(
                200, json={"@odata.count": 1, "value": [{"id": "one"}]}
            )
        batch_count += 1
        return httpx.Response(
            200,
            json={
                "responses": [
                    {"id": "1", "status": 429, "headers": headers, "body": {}}
                ]
            },
        )

    async with graph_client(httpx.MockTransport(respond)) as client:
        source = build_employee_source(client)
        async with aclosing(source.stream_employees(None)) as stream:
            assert await anext(stream) == EmployeeSyncActivity(
                EmployeeSyncPhase.LISTING_MEMBERS
            )
            assert await anext(stream) == EmployeeSyncActivity(
                EmployeeSyncPhase.FETCHING_PROFILES, batch_size=1
            )
            retry = await anext(stream)
            assert isinstance(retry, EmployeeSyncActivity)
            assert retry.retry_deadline_seconds is not None
            assert 0 < retry.retry_deadline_seconds - anyio.current_time() <= 1
            assert retry == EmployeeSyncActivity(
                EmployeeSyncPhase.RETRYING_PROFILES,
                batch_size=1,
                retry_attempt=1,
                retry_delay_seconds=1,
                http_statuses=(429,),
                reason="retryable_http_status",
                retry_deadline_seconds=retry.retry_deadline_seconds,
            )
            assert batch_count == 1
            with anyio.move_on_after(0.05) as scope:
                await anext(stream)
            assert scope.cancel_called
        assert batch_count == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    "responses",
    [
        [],
        [{"id": "unknown", "status": 200, "body": {"id": "one"}}],
        [
            {"id": "1", "status": 200, "body": {"id": "one"}},
            {"id": "1", "status": 200, "body": {"id": "one"}},
        ],
        [{"id": "1", "status": "200", "body": {"id": "one"}}],
    ],
)
async def test_employee_source_rejects_malformed_batch_responses(
    responses: list[dict[str, object]],
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == MEMBER_PATH:
            return httpx.Response(
                200, json={"@odata.count": 1, "value": [{"id": "one"}]}
            )
        return httpx.Response(200, json={"responses": responses})

    async with graph_client(httpx.MockTransport(respond)) as client:
        source = build_employee_source(client)
        async with aclosing(stream_records(source, None)) as stream:
            with pytest.raises((ValueError, ValidationError)):
                await anext(stream)


@pytest.mark.anyio
async def test_employee_source_waits_for_longest_subrequest_retry_after() -> None:
    attempts: list[float] = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == MEMBER_PATH:
            return httpx.Response(
                200, json={"@odata.count": 2, "value": [{"id": "one"}, {"id": "two"}]}
            )
        attempts.append(monotonic())
        if len(attempts) == 1:
            return httpx.Response(
                200,
                json={
                    "responses": [
                        {
                            "id": "1",
                            "status": 429,
                            "headers": {"Retry-After": "0"},
                            "body": {},
                        },
                        {
                            "id": "2",
                            "status": 429,
                            "headers": {"Retry-After": "1"},
                            "body": {},
                        },
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "responses": [
                    {"id": "1", "status": 200, "body": {"id": "one"}},
                    {"id": "2", "status": 200, "body": {"id": "two"}},
                ]
            },
        )

    async with graph_client(httpx.MockTransport(respond)) as client:
        source = build_employee_source(client)
        with anyio.fail_after(3):
            async with aclosing(stream_records(source, None)) as stream:
                assert [item.employee.id async for item in stream] == ["one", "two"]
    assert len(attempts) == 2
    assert attempts[1] - attempts[0] >= 1


@pytest.mark.anyio
async def test_employee_source_honors_http_date_retry_after_until_cancelled() -> None:
    from datetime import UTC, datetime, timedelta
    from email.utils import format_datetime

    batch_count = 0
    retry_date = format_datetime(
        datetime.now(UTC) + timedelta(seconds=300), usegmt=True
    )

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal batch_count
        if request.url.path == MEMBER_PATH:
            return httpx.Response(
                200, json={"@odata.count": 1, "value": [{"id": "one"}]}
            )
        batch_count += 1
        return httpx.Response(
            200,
            json={
                "responses": [
                    {
                        "id": "1",
                        "status": 429,
                        "headers": {"Retry-After": retry_date},
                        "body": {},
                    }
                ]
            },
        )

    async with graph_client(httpx.MockTransport(respond)) as client:
        source = build_employee_source(client)
        with anyio.move_on_after(0.05) as scope:
            async with aclosing(stream_records(source, None)) as stream:
                await anext(stream)
        assert scope.cancel_called
        assert batch_count == 1


@pytest.mark.anyio
async def test_employee_source_replays_read_only_batch_on_remote_protocol_error() -> (
    None
):
    bodies: list[bytes] = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == MEMBER_PATH:
            return httpx.Response(
                200, json={"@odata.count": 1, "value": [{"id": "one"}]}
            )
        bodies.append(request.content)
        if len(bodies) == 1:
            raise httpx.RemoteProtocolError("Connection closed", request=request)
        return httpx.Response(
            200, json={"responses": [{"id": "1", "status": 200, "body": {"id": "one"}}]}
        )

    async with graph_client(httpx.MockTransport(respond)) as client:
        source = build_employee_source(client)
        async with aclosing(stream_records(source, None)) as stream:
            assert [item.employee.id async for item in stream] == ["one"]
    assert len(bodies) == 2
    assert bodies[0] == bodies[1]
