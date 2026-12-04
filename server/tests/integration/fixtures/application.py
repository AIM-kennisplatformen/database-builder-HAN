from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit
from uuid import UUID

import httpx
import pytest
from kiota_abstractions.authentication.anonymous_authentication_provider import (
    AnonymousAuthenticationProvider,
)
from msgraph.graph_request_adapter import GraphRequestAdapter
from msgraph.graph_service_client import GraphServiceClient
from vcr.request import Request as VcrRequest

import main
from config import config


@pytest.fixture(name="_anonymous_graph_client")
def anonymous_graph_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def deny_graph_request(request: httpx.Request) -> httpx.Response:
        pytest.fail(f"Unexpected outbound HTTP request: {request.method} {request.url}")

    @asynccontextmanager
    async def graph_client() -> AsyncGenerator[GraphServiceClient]:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(deny_graph_request)
        ) as http_client:
            adapter = GraphRequestAdapter(
                AnonymousAuthenticationProvider(),
                client=http_client,
            )
            adapter.base_url = "https://graph.microsoft.com/v1.0"

            yield GraphServiceClient(request_adapter=adapter)

    monkeypatch.setattr(main, "graph_client", graph_client)


@pytest.fixture
def vcr_config(vcr_config: dict[str, object]) -> dict[str, object]:
    def filter_qdrant_request(request: VcrRequest) -> VcrRequest | None:
        uri = getattr(request, "uri", None)
        if not isinstance(uri, str):
            return request
        url = urlsplit(uri)
        if (
            url.scheme == ("https" if config.qdrant.https else "http")
            and url.hostname == config.qdrant.host
            and (url.port or (443 if url.scheme == "https" else 80))
            == config.qdrant.port_http
        ):
            return None
        return request

    return {**vcr_config, "before_record_request": filter_qdrant_request}


@pytest.fixture
async def api_client(
    _anonymous_graph_client: None,
    _reset_postgres: None,
    _reset_qdrant: None,
    _reset_typedb: None,
    orphan_document_operation: UUID | None,
) -> AsyncIterator[httpx.AsyncClient]:
    _ = orphan_document_operation

    async with (
        main.app.router.lifespan_context(main.app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app),
            base_url="http://test",
        ) as client,
    ):
        yield client
