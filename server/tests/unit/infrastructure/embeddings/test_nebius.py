from unittest.mock import AsyncMock

import anyio
import httpx
import pytest
from openai import (
    APIResponseValidationError,
    APIStatusError,
    AsyncOpenAI,
    BadRequestError,
    RateLimitError,
)
from openai.types.create_embedding_response import CreateEmbeddingResponse

from config import config
from domain.exceptions.document_ingest_errors import EmbeddingRequestFailure
from infrastructure.embeddings.nebius import NebiusDocumentVectorizer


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


def _client_with_outcomes(
    monkeypatch: pytest.MonkeyPatch, *outcomes: object
) -> tuple[AsyncOpenAI, AsyncMock]:
    client = AsyncOpenAI(
        api_key="test-key",
        base_url=config.openai.host.rstrip("/"),
        max_retries=0,
    )
    create = AsyncMock(side_effect=list(outcomes))
    monkeypatch.setattr(client.embeddings, "create", create)
    return client, create


def _status_error(
    status_code: int,
    *,
    headers: dict[str, str] | None = None,
    body: object | None = None,
) -> APIStatusError:
    request = httpx.Request("POST", f"{config.openai.host.rstrip('/')}/embeddings")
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
async def test_vectorize_passes_batch_to_openai_sdk_and_restores_index_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.openai, "api_key", "test-key")
    monkeypatch.setattr(config.openai, "host", "https://openai.example/v1/")
    monkeypatch.setattr(config.openai, "embedding_model", "qwen/example")
    monkeypatch.setattr(config.openai, "embedding_dimension", 4096)
    client, create = _client_with_outcomes(
        monkeypatch, _embedding_response(reverse=True)
    )
    vectorizer = NebiusDocumentVectorizer(client)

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
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.openai, "api_key", "")
    client, create = _client_with_outcomes(monkeypatch, _embedding_response())
    vectorizer = NebiusDocumentVectorizer(client)

    with pytest.raises(RuntimeError, match="OPENAI__API_KEY"):
        await vectorizer.vectorize(("passage",))
    await vectorizer.aclose()

    create.assert_not_awaited()


@pytest.mark.anyio
async def test_sdk_response_validation_error_is_propagated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.openai, "api_key", "test-key")
    response = httpx.Response(
        200,
        request=httpx.Request("POST", "https://openai.example/v1/embeddings"),
    )
    validation_error = APIResponseValidationError(
        response=response,
        body={"unexpected": []},
    )
    client, _ = _client_with_outcomes(monkeypatch, validation_error)
    vectorizer = NebiusDocumentVectorizer(client)

    with pytest.raises(APIResponseValidationError) as error:
        await vectorizer.vectorize(("passage",))
    await vectorizer.aclose()

    assert error.value is validation_error


@pytest.mark.anyio
async def test_incomplete_embedding_batch_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.openai, "api_key", "test-key")
    client, _ = _client_with_outcomes(
        monkeypatch, _embedding_response_with_vectors([[0.5] * 4096])
    )
    vectorizer = NebiusDocumentVectorizer(client)

    with pytest.raises(ValueError, match="different number"):
        await vectorizer.vectorize(("first", "second"))
    await vectorizer.aclose()


@pytest.mark.anyio
async def test_http_failure_is_reported_as_domain_error_with_sdk_cause(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.openai, "api_key", "test-key")
    sdk_error = _status_error(503)
    client, _ = _client_with_outcomes(monkeypatch, sdk_error)
    vectorizer = NebiusDocumentVectorizer(client)

    with pytest.raises(EmbeddingRequestFailure) as error:
        await vectorizer.vectorize(("passage",))
    await vectorizer.aclose()

    assert error.value.status_code == 503
    assert error.value.attempt_count == 1
    assert error.value.__cause__ is sdk_error


@pytest.mark.anyio
async def test_rate_limit_retries_after_retry_after_and_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.openai, "api_key", "test-key")
    monkeypatch.setattr(config.openai, "embedding_dimension", 2)
    rate_limit = _status_error(429, headers={"Retry-After": "0"})
    client, create = _client_with_outcomes(
        monkeypatch,
        rate_limit,
        _embedding_response_with_vectors([[0.25, 0.75]]),
    )
    vectorizer = NebiusDocumentVectorizer(client)

    try:
        vectors = await vectorizer.vectorize(("passage",))
    finally:
        await vectorizer.aclose()

    assert create.await_count == 2
    assert vectors == ((0.25, 0.75),)


@pytest.mark.anyio
async def test_rate_limit_body_hint_controls_retry_delay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.openai, "api_key", "test-key")
    monkeypatch.setattr(config.openai, "embedding_dimension", 2)
    sleep_calls: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleep_calls.append(delay)

    monkeypatch.setattr(anyio, "sleep", fake_sleep)
    client, create = _client_with_outcomes(
        monkeypatch,
        _status_error(
            429,
            body={"error": {"message": "Retry the request after 2 sec."}},
        ),
        _embedding_response_with_vectors([[0.25, 0.75]]),
    )
    vectorizer = NebiusDocumentVectorizer(client)

    try:
        assert await vectorizer.vectorize(("passage",)) == ((0.25, 0.75),)
    finally:
        await vectorizer.aclose()

    assert create.await_count == 2
    assert sleep_calls == [2.0]


@pytest.mark.anyio
async def test_long_retry_after_is_honored_beyond_fallback_delay_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.openai, "api_key", "test-key")
    monkeypatch.setattr(config.openai, "embedding_dimension", 2)
    sleep_calls: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleep_calls.append(delay)

    monkeypatch.setattr(anyio, "sleep", fake_sleep)
    client, create = _client_with_outcomes(
        monkeypatch,
        _status_error(429, headers={"Retry-After": "203"}),
        _embedding_response_with_vectors([[0.25, 0.75]]),
    )
    vectorizer = NebiusDocumentVectorizer(client)

    try:
        assert await vectorizer.vectorize(("passage",)) == ((0.25, 0.75),)
    finally:
        await vectorizer.aclose()

    assert create.await_count == 2
    assert sleep_calls == [203.0]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("headers", "body"),
    [
        ({"Retry-After": "999"}, None),
        (None, {"error": {"message": "Retry the request after 999 sec."}}),
    ],
)
async def test_retry_hints_are_capped_at_600_seconds(
    monkeypatch: pytest.MonkeyPatch,
    headers: dict[str, str] | None,
    body: object | None,
) -> None:
    monkeypatch.setattr(config.openai, "api_key", "test-key")
    monkeypatch.setattr(config.openai, "embedding_dimension", 2)
    sleep_calls: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleep_calls.append(delay)

    monkeypatch.setattr(anyio, "sleep", fake_sleep)
    client, create = _client_with_outcomes(
        monkeypatch,
        _status_error(429, headers=headers, body=body),
        _embedding_response_with_vectors([[0.25, 0.75]]),
    )
    vectorizer = NebiusDocumentVectorizer(client)

    try:
        assert await vectorizer.vectorize(("passage",)) == ((0.25, 0.75),)
    finally:
        await vectorizer.aclose()

    assert create.await_count == 2
    assert sleep_calls == [600.0]


@pytest.mark.anyio
async def test_repeated_rate_limits_stop_after_five_sdk_attempts_and_filter_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.openai, "api_key", "test-key")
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
    client, create = _client_with_outcomes(
        monkeypatch, rate_limit, rate_limit, rate_limit, rate_limit, rate_limit
    )
    vectorizer = NebiusDocumentVectorizer(client)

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
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.openai, "api_key", "test-key")
    bad_request = _status_error(400)
    client, create = _client_with_outcomes(monkeypatch, bad_request)
    vectorizer = NebiusDocumentVectorizer(client)

    with pytest.raises(EmbeddingRequestFailure) as error:
        await vectorizer.vectorize(("passage",))
    await vectorizer.aclose()

    assert error.value.status_code == 400
    assert isinstance(error.value.__cause__, BadRequestError)
    assert create.await_count == 1


@pytest.mark.anyio
async def test_empty_input_returns_without_calling_openai_sdk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.openai, "api_key", "test-key")
    client, create = _client_with_outcomes(monkeypatch, _embedding_response())
    vectorizer = NebiusDocumentVectorizer(client)

    assert await vectorizer.vectorize(()) == ()
    await vectorizer.aclose()

    create.assert_not_awaited()
