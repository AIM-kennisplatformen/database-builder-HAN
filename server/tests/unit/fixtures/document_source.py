from collections.abc import AsyncIterator

import httpx
import pytest
from kiota_abstractions.authentication.anonymous_authentication_provider import (
    AnonymousAuthenticationProvider,
)
from msgraph.graph_request_adapter import GraphRequestAdapter
from msgraph.graph_service_client import GraphServiceClient

from infrastructure.documents.source import DocumentSourceMsGraph


@pytest.fixture
def graph_requests() -> list[httpx.Request]:
    return []


@pytest.fixture
async def graph_client(
    graph_requests: list[httpx.Request],
) -> AsyncIterator[GraphServiceClient]:
    async def deny_graph_request(request: httpx.Request) -> httpx.Response:
        pytest.fail(
            f"Unexpected outbound Graph request: {request.method} {request.url}"
        )

    async def capture_graph_request(request: httpx.Request) -> None:
        graph_requests.append(request)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(deny_graph_request),
        event_hooks={"request": [capture_graph_request]},
    ) as http_client:
        adapter = GraphRequestAdapter(
            AnonymousAuthenticationProvider(), client=http_client
        )
        adapter.base_url = "https://graph.microsoft.com/v1.0"
        yield GraphServiceClient(request_adapter=adapter)


@pytest.fixture
async def document_source(
    graph_client: GraphServiceClient,
) -> AsyncIterator[DocumentSourceMsGraph]:
    source = DocumentSourceMsGraph(graph_client)
    try:
        yield source
    finally:
        await source.aclose()
