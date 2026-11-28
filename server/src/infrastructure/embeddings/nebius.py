"""Nebius embedding adapter for document passages."""

import re
from typing import override

import anyio
import httpx
from openai import APIStatusError, AsyncOpenAI
from openai.types import CreateEmbeddingResponse

from config import config
from domain.exceptions.document_ingest_errors import EmbeddingRequestFailure
from domain.ports.documents.document_vectorizer import DocumentVectorizer

_MAX_ATTEMPTS = 5
_INITIAL_RETRY_DELAY_SECONDS = 1.0
_MAX_RETRY_DELAY_SECONDS = 30.0
_MAX_RETRY_AFTER_SECONDS = 600.0
_RETRY_AFTER_BODY = re.compile(r"\bafter\s+(\d+)\s+sec\b", re.IGNORECASE)
_RATE_LIMIT_HEADER_NAMES = frozenset(
    {
        "retry-after",
        "x-ratelimit-limit-requests",
        "x-ratelimit-limit-tokens",
        "x-ratelimit-remaining-requests",
        "x-ratelimit-remaining-tokens",
        "x-ratelimit-reset-requests",
        "x-ratelimit-reset-tokens",
    }
)
_MAX_PERSISTED_HEADER_LENGTH = 128


class NebiusDocumentVectorizer(DocumentVectorizer):
    """Request ordered batch embeddings through the OpenAI SDK."""

    def __init__(self, client: AsyncOpenAI | None = None) -> None:
        self._api_key: str = config.openai.api_key
        self._client: AsyncOpenAI = client or AsyncOpenAI(
            api_key=self._api_key or "missing-openai-api-key",
            base_url=config.openai.host,
            max_retries=0,
            timeout=httpx.Timeout(60.0, connect=10.0),
        )
        self._model: str = config.openai.embedding_model
        self._dimension: int = config.openai.embedding_dimension

    @override
    async def vectorize(self, texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        if not texts:
            return ()
        if not self._api_key:
            raise RuntimeError("OPENAI__API_KEY is required")

        result = await self._create_embeddings_with_rate_limit_retry(texts)
        if len(result.data) != len(texts):
            raise ValueError(
                "Nebius returned a different number of embeddings than inputs"
            )

        ordered: list[tuple[float, ...] | None] = [None] * len(texts)
        for item in result.data:
            if item.index < 0 or item.index >= len(texts):
                raise ValueError("Nebius returned an out-of-range embedding index")
            if ordered[item.index] is not None:
                raise ValueError("Nebius returned a duplicate embedding index")
            if len(item.embedding) != self._dimension:
                raise ValueError(
                    "Nebius embedding dimension does not match configured dimension"
                )
            ordered[item.index] = tuple(item.embedding)

        if any(vector is None for vector in ordered):
            raise ValueError("Nebius did not return an embedding for every input")
        return tuple(vector for vector in ordered if vector is not None)

    async def _create_embeddings_with_rate_limit_retry(
        self, texts: tuple[str, ...]
    ) -> CreateEmbeddingResponse:
        retry_delay = _INITIAL_RETRY_DELAY_SECONDS
        for attempt in range(_MAX_ATTEMPTS):
            try:
                return await self._client.embeddings.create(
                    model=self._model,
                    input=list(texts),
                    encoding_format="float",
                )
            except APIStatusError as exc:
                if exc.status_code == 429 and attempt < _MAX_ATTEMPTS - 1:
                    await anyio.sleep(
                        _retry_delay(
                            exc.response.headers, _error_body_text(exc), retry_delay
                        )
                    )
                    retry_delay = min(retry_delay * 2, _MAX_RETRY_DELAY_SECONDS)
                    continue
                raise EmbeddingRequestFailure(
                    exc.status_code,
                    attempt + 1,
                    _safe_rate_limit_headers(exc.response.headers),
                    f"Embedding request returned HTTP {exc.status_code}",
                ) from exc
        raise RuntimeError("Embedding request did not run")

    @override
    async def aclose(self) -> None:
        await self._client.close()


def _retry_delay(headers: httpx.Headers, body: str, fallback: float) -> float:
    retry_after = headers["Retry-After"].strip() if "Retry-After" in headers else ""
    if retry_after.isdecimal():
        return min(float(retry_after), _MAX_RETRY_AFTER_SECONDS)
    match = _RETRY_AFTER_BODY.search(body)
    if match is not None:
        return min(float(match.group(1)), _MAX_RETRY_AFTER_SECONDS)
    return fallback


def _error_body_text(error: APIStatusError) -> str:
    return str(error.body) if error.body is not None else ""


def _safe_rate_limit_headers(headers: httpx.Headers) -> dict[str, str]:
    return {
        name: headers[name][:_MAX_PERSISTED_HEADER_LENGTH]
        for name in sorted(_RATE_LIMIT_HEADER_NAMES)
        if name in headers
    }
