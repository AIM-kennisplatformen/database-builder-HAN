from collections.abc import AsyncIterator, Callable
from unittest.mock import create_autospec

import httpx
import pytest
from openai import (
    AsyncOpenAI,
)
from openai._base_client import get_platform

from infrastructure.documents.vectorizer import NebiusDocumentVectorizer


@pytest.fixture
async def openai_client() -> AsyncIterator[AsyncOpenAI]:
    def deny_request(request: httpx.Request) -> httpx.Response:
        pytest.fail(f"Unexpected outbound HTTP request: {request.method} {request.url}")

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(deny_request))
    client = AsyncOpenAI(
        api_key="test-key",
        base_url="https://openai.example/v1",
        max_retries=0,
        timeout=2.0,
        http_client=http_client,
    )
    create = create_autospec(client.embeddings.create)
    client.embeddings.create = create
    try:
        yield client
    finally:
        await client.close()


@pytest.fixture
def recorded_requests() -> list[httpx.Request]:
    return []


@pytest.fixture
async def recorded_openai_client(
    recorded_requests: list[httpx.Request],
) -> AsyncIterator[AsyncOpenAI]:
    def deny_request(request: httpx.Request) -> httpx.Response:
        pytest.fail(f"Unexpected outbound HTTP request: {request.method} {request.url}")

    async def capture_request(request: httpx.Request) -> None:
        recorded_requests.append(request)

    http_client = httpx.AsyncClient(
        transport=httpx.MockTransport(deny_request),
        event_hooks={"request": [capture_request]},
    )
    client = AsyncOpenAI(
        api_key="test-key",
        base_url="https://openai.example/v1",
        max_retries=0,
        timeout=2.0,
        http_client=http_client,
    )
    # Avoid the OpenAI SDK's first-request platform probe hanging under this test runtime.
    client._platform = get_platform()  # pyright: ignore[reportPrivateUsage]
    try:
        yield client
    finally:
        await client.close()


@pytest.fixture
def vectorizer_factory(
    openai_client: AsyncOpenAI,
) -> Callable[..., NebiusDocumentVectorizer]:
    def build_vectorizer(
        *,
        api_key: str,
        model: str,
        dimension: int,
    ) -> NebiusDocumentVectorizer:
        return NebiusDocumentVectorizer(
            openai_client,
            api_key=api_key,
            model=model,
            dimension=dimension,
        )

    return build_vectorizer
