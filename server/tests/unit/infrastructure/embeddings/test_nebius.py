import json
from collections.abc import AsyncIterator, Callable
from typing import cast
from unittest.mock import AsyncMock, create_autospec

import httpx
import pytest
from openai import (
    APIResponseValidationError,
    APIStatusError,
    AsyncOpenAI,
    BadRequestError,
    RateLimitError,
)
from openai._base_client import get_platform
from openai.types.create_embedding_response import CreateEmbeddingResponse
from vcr.cassette import Cassette

from domain.exceptions.document_ingest_errors import EmbeddingRequestFailure
from infrastructure.documents.document_vectorizer import NebiusDocumentVectorizer


def _embedding_response(*, reverse: bool = False) -> CreateEmbeddingResponse:
    data = [
        {"index": 0, "embedding": [0.25] * 4096, "object": "embedding"},
        {"index": 1, "embedding": [0.75] * 4096, "object": "embedding"},
    ]
    if reverse:
        data.reverse()
    return CreateEmbeddingResponse.model_validate(
        {
            "data": data,
            "model": "test-embedding-model",
            "object": "list",
            "usage": {"prompt_tokens": 2, "total_tokens": 2},
        }
    )


def _embedding_response_with_vectors(
    vectors: list[list[float]],
) -> CreateEmbeddingResponse:
    return CreateEmbeddingResponse.model_validate(
        {
            "data": [
                {"index": index, "embedding": vector, "object": "embedding"}
                for index, vector in enumerate(vectors)
            ],
            "model": "test-embedding-model",
            "object": "list",
            "usage": {"prompt_tokens": len(vectors), "total_tokens": len(vectors)},
        }
    )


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


def _status_error(
    status_code: int,
    *,
    headers: dict[str, str] | None = None,
    body: object | None = None,
) -> APIStatusError:
    request = httpx.Request("POST", "https://openai.example/v1/embeddings")
    response = httpx.Response(
        status_code,
        headers=headers,
        request=request,
        json=body if body is not None else {"error": {"message": "request failed"}},
    )
    error_body = response.json()
    if status_code == 429:
        return RateLimitError(f"HTTP {status_code}", response=response, body=error_body)
    return BadRequestError(f"HTTP {status_code}", response=response, body=error_body)


@pytest.mark.anyio
@pytest.mark.block_network
@pytest.mark.vcr
@pytest.mark.default_cassette("nebius_embedding_success")
async def test_vectorize_replays_embedding_response_from_openai_sdk(
    recorded_openai_client: AsyncOpenAI,
    recorded_requests: list[httpx.Request],
    vcr: Cassette,
) -> None:
    vectorizer = NebiusDocumentVectorizer(
        recorded_openai_client,
        api_key="test-key",
        model="test-embedding-model",
        dimension=2,
    )

    try:
        vectors = await vectorizer.vectorize(("probe",))
    finally:
        await vectorizer.aclose()

    assert vectors == ((0.125, 0.875),)
    assert vcr.all_played
    assert len(recorded_requests) == 1
    assert recorded_requests[0].method == "POST"
    assert recorded_requests[0].url.path == "/v1/embeddings"
    assert json.loads(recorded_requests[0].content) == {
        "input": ["probe"],
        "model": "test-embedding-model",
        "encoding_format": "float",
    }


@pytest.mark.anyio
@pytest.mark.block_network
@pytest.mark.vcr
@pytest.mark.default_cassette("nebius_embedding_service_error")
async def test_vectorize_maps_replayed_openai_service_error(
    recorded_openai_client: AsyncOpenAI,
    recorded_requests: list[httpx.Request],
    vcr: Cassette,
) -> None:
    vectorizer = NebiusDocumentVectorizer(
        recorded_openai_client,
        api_key="test-key",
        model="test-embedding-model",
        dimension=2,
    )

    try:
        with pytest.raises(EmbeddingRequestFailure) as error:
            await vectorizer.vectorize(("failure",))
    finally:
        await vectorizer.aclose()

    assert error.value.status_code == 503
    assert error.value.attempt_count == 1
    assert vcr.all_played
    assert len(recorded_requests) == 1
    assert recorded_requests[0].method == "POST"
    assert recorded_requests[0].url.path == "/v1/embeddings"
    assert json.loads(recorded_requests[0].content) == {
        "input": ["failure"],
        "model": "test-embedding-model",
        "encoding_format": "float",
    }


@pytest.mark.anyio
async def test_vectorize_passes_batch_to_openai_sdk_and_restores_index_order(
    openai_client: AsyncOpenAI,
    vectorizer_factory: Callable[..., NebiusDocumentVectorizer],
) -> None:
    create = cast(AsyncMock, openai_client.embeddings.create)
    create.return_value = _embedding_response(reverse=True)
    vectorizer = vectorizer_factory(
        api_key="test-key", model="qwen/example", dimension=4096
    )

    try:
        vectors = await vectorizer.vectorize(("first passage", "second passage"))
    finally:
        await vectorizer.aclose()

    create.assert_awaited_once_with(
        model="qwen/example",
        input=["first passage", "second passage"],
        encoding_format="float",
    )
    assert len(vectors) == 2
    assert len(vectors[0]) == 4096
    assert len(vectors[1]) == 4096
    assert vectors[0][0] == 0.25
    assert vectors[1][0] == 0.75


@pytest.mark.anyio
async def test_missing_api_key_fails_before_calling_openai_sdk(
    openai_client: AsyncOpenAI,
    vectorizer_factory: Callable[..., NebiusDocumentVectorizer],
) -> None:
    create = cast(AsyncMock, openai_client.embeddings.create)
    create.return_value = _embedding_response()
    vectorizer = vectorizer_factory(api_key="", model="qwen/example", dimension=4096)

    with pytest.raises(RuntimeError, match="OPENAI__API_KEY"):
        await vectorizer.vectorize(("passage",))
    await vectorizer.aclose()

    create.assert_not_awaited()


@pytest.mark.anyio
async def test_sdk_response_validation_error_is_propagated(
    openai_client: AsyncOpenAI,
    vectorizer_factory: Callable[..., NebiusDocumentVectorizer],
) -> None:
    response = httpx.Response(
        200,
        request=httpx.Request("POST", "https://openai.example/v1/embeddings"),
    )
    validation_error = APIResponseValidationError(
        response=response,
        body={"unexpected": []},
    )
    create = cast(AsyncMock, openai_client.embeddings.create)
    create.side_effect = validation_error
    vectorizer = vectorizer_factory(
        api_key="test-key", model="qwen/example", dimension=4096
    )

    with pytest.raises(APIResponseValidationError) as error:
        await vectorizer.vectorize(("passage",))
    await vectorizer.aclose()

    assert error.value is validation_error


@pytest.mark.anyio
async def test_incomplete_embedding_batch_is_rejected(
    openai_client: AsyncOpenAI,
    vectorizer_factory: Callable[..., NebiusDocumentVectorizer],
) -> None:
    create = cast(AsyncMock, openai_client.embeddings.create)
    create.return_value = _embedding_response_with_vectors([[0.5] * 4096])
    vectorizer = vectorizer_factory(
        api_key="test-key", model="qwen/example", dimension=4096
    )

    with pytest.raises(ValueError, match="different number"):
        await vectorizer.vectorize(("first", "second"))
    await vectorizer.aclose()


@pytest.mark.anyio
async def test_http_failure_is_reported_as_domain_error_with_sdk_cause(
    openai_client: AsyncOpenAI,
    vectorizer_factory: Callable[..., NebiusDocumentVectorizer],
) -> None:
    sdk_error = _status_error(503)
    create = cast(AsyncMock, openai_client.embeddings.create)
    create.side_effect = sdk_error
    vectorizer = vectorizer_factory(
        api_key="test-key", model="qwen/example", dimension=4096
    )

    with pytest.raises(EmbeddingRequestFailure) as error:
        await vectorizer.vectorize(("passage",))
    await vectorizer.aclose()

    assert error.value.status_code == 503
    assert error.value.attempt_count == 1
    assert error.value.__cause__ is sdk_error


@pytest.mark.anyio
async def test_rate_limit_retries_after_retry_after_and_succeeds(
    openai_client: AsyncOpenAI,
    vectorizer_factory: Callable[..., NebiusDocumentVectorizer],
) -> None:
    rate_limit = _status_error(429, headers={"Retry-After": "0"})
    create = cast(AsyncMock, openai_client.embeddings.create)
    create.side_effect = [rate_limit, _embedding_response_with_vectors([[0.25, 0.75]])]
    vectorizer = vectorizer_factory(
        api_key="test-key", model="qwen/example", dimension=2
    )

    try:
        vectors = await vectorizer.vectorize(("passage",))
    finally:
        await vectorizer.aclose()

    assert create.await_count == 2
    assert vectors == ((0.25, 0.75),)


@pytest.mark.anyio
async def test_rate_limit_body_hint_controls_retry_delay(
    openai_client: AsyncOpenAI,
    vectorizer_factory: Callable[..., NebiusDocumentVectorizer],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleep = AsyncMock()
    monkeypatch.setattr(
        "infrastructure.documents.document_vectorizer.anyio.sleep", sleep
    )
    create = cast(AsyncMock, openai_client.embeddings.create)
    create.side_effect = [
        _status_error(
            429, body={"error": {"message": "Retry the request after 2 sec."}}
        ),
        _embedding_response_with_vectors([[0.25, 0.75]]),
    ]
    vectorizer = vectorizer_factory(
        api_key="test-key", model="qwen/example", dimension=2
    )

    try:
        assert await vectorizer.vectorize(("passage",)) == ((0.25, 0.75),)
    finally:
        await vectorizer.aclose()

    assert create.await_count == 2
    sleep.assert_awaited_once_with(2.0)


@pytest.mark.anyio
async def test_long_retry_after_is_honored_beyond_fallback_delay_cap(
    openai_client: AsyncOpenAI,
    vectorizer_factory: Callable[..., NebiusDocumentVectorizer],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleep = AsyncMock()
    monkeypatch.setattr(
        "infrastructure.documents.document_vectorizer.anyio.sleep", sleep
    )
    create = cast(AsyncMock, openai_client.embeddings.create)
    create.side_effect = [
        _status_error(429, headers={"Retry-After": "203"}),
        _embedding_response_with_vectors([[0.25, 0.75]]),
    ]
    vectorizer = vectorizer_factory(
        api_key="test-key", model="qwen/example", dimension=2
    )

    try:
        assert await vectorizer.vectorize(("passage",)) == ((0.25, 0.75),)
    finally:
        await vectorizer.aclose()

    assert create.await_count == 2
    sleep.assert_awaited_once_with(203.0)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("headers", "body"),
    [
        ({"Retry-After": "999"}, None),
        (None, {"error": {"message": "Retry the request after 999 sec."}}),
    ],
)
async def test_retry_hints_are_capped_at_600_seconds(
    headers: dict[str, str] | None,
    body: object | None,
    openai_client: AsyncOpenAI,
    vectorizer_factory: Callable[..., NebiusDocumentVectorizer],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleep = AsyncMock()
    monkeypatch.setattr(
        "infrastructure.documents.document_vectorizer.anyio.sleep", sleep
    )
    create = cast(AsyncMock, openai_client.embeddings.create)
    create.side_effect = [
        _status_error(429, headers=headers, body=body),
        _embedding_response_with_vectors([[0.25, 0.75]]),
    ]
    vectorizer = vectorizer_factory(
        api_key="test-key", model="qwen/example", dimension=2
    )

    try:
        assert await vectorizer.vectorize(("passage",)) == ((0.25, 0.75),)
    finally:
        await vectorizer.aclose()

    assert create.await_count == 2
    sleep.assert_awaited_once_with(600.0)


@pytest.mark.anyio
async def test_repeated_rate_limits_stop_after_five_sdk_attempts_and_filter_headers(
    openai_client: AsyncOpenAI,
    vectorizer_factory: Callable[..., NebiusDocumentVectorizer],
) -> None:
    rate_limit = _status_error(
        429,
        headers={
            "Retry-After": "0",
            "X-RateLimit-Limit-Requests": "100",
            "X-RateLimit-Remaining-Tokens": "0",
            "X-Request-Id": "private-request-id",
            "Authorization": "Bearer private-key",
        },
    )
    create = cast(AsyncMock, openai_client.embeddings.create)
    create.side_effect = [rate_limit, rate_limit, rate_limit, rate_limit, rate_limit]
    vectorizer = vectorizer_factory(
        api_key="test-key", model="qwen/example", dimension=4096
    )

    with pytest.raises(EmbeddingRequestFailure) as error:
        await vectorizer.vectorize(("passage",))
    await vectorizer.aclose()

    assert error.value.status_code == 429
    assert error.value.attempt_count == 5
    assert error.value.rate_limit_headers == {
        "retry-after": "0",
        "x-ratelimit-limit-requests": "100",
        "x-ratelimit-remaining-tokens": "0",
    }
    assert isinstance(error.value.__cause__, RateLimitError)
    assert create.await_count == 5


@pytest.mark.anyio
async def test_non_rate_limit_client_error_is_not_retried(
    openai_client: AsyncOpenAI,
    vectorizer_factory: Callable[..., NebiusDocumentVectorizer],
) -> None:
    bad_request = _status_error(400)
    create = cast(AsyncMock, openai_client.embeddings.create)
    create.side_effect = bad_request
    vectorizer = vectorizer_factory(
        api_key="test-key", model="qwen/example", dimension=4096
    )

    with pytest.raises(EmbeddingRequestFailure) as error:
        await vectorizer.vectorize(("passage",))
    await vectorizer.aclose()

    assert error.value.status_code == 400
    assert isinstance(error.value.__cause__, BadRequestError)
    assert create.await_count == 1


@pytest.mark.anyio
async def test_empty_input_returns_without_calling_openai_sdk(
    openai_client: AsyncOpenAI,
    vectorizer_factory: Callable[..., NebiusDocumentVectorizer],
) -> None:
    create = cast(AsyncMock, openai_client.embeddings.create)
    create.return_value = _embedding_response()
    vectorizer = vectorizer_factory(
        api_key="test-key", model="qwen/example", dimension=4096
    )

    assert await vectorizer.vectorize(()) == ()
    await vectorizer.aclose()

    create.assert_not_awaited()
