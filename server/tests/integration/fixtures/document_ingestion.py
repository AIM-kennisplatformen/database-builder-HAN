import tarfile
from collections.abc import AsyncIterator
from contextlib import aclosing
from pathlib import Path
from uuid import UUID

import anyio
import httpx
import pytest
from huggingface_hub import constants as huggingface_constants
from psycopg_pool import AsyncConnectionPool
from vcr.cassette import Cassette

from config import config
from domain.models.documents.ingestion.models import (
    DocumentFileIngestSelection,
    ProcessingStatus,
)
from domain.models.documents.ingestion.operation import DocumentDiscoverySummary
from infrastructure.documents.vector_store.qdrant_base import QdrantBase
from infrastructure.documents.vector_store.typedb import (
    TypeDbIngestedDocumentStore,
)
from infrastructure.documents.writer.postgres import DocumentWriterPostgres
from state import get_application_state


@pytest.fixture(scope="session")
def document_tokenizer_cache(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cache = tmp_path_factory.mktemp("document-tokenizer")
    archive_path = (
        Path(__file__).resolve().parent / "tokenizer" / "all-MiniLM-L6-v2.tar.gz"
    )

    with tarfile.open(archive_path) as archive:
        archive.extractall(cache, filter="data")

    return cache


@pytest.fixture(name="_offline_document_tokenizer")
def offline_document_tokenizer(
    monkeypatch: pytest.MonkeyPatch,
    document_tokenizer_cache: Path,
) -> None:
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("HF_HUB_CACHE", str(document_tokenizer_cache))
    monkeypatch.setattr(huggingface_constants, "HF_HUB_OFFLINE", True)
    monkeypatch.setattr(
        huggingface_constants, "HF_HUB_CACHE", str(document_tokenizer_cache)
    )


@pytest.fixture(name="_document_ingestion_http")
def document_ingestion_http(
    _offline_document_tokenizer: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config.openai, "api_key", "test-embedding-key")


@pytest.fixture
async def orphan_document_operation(
    request: pytest.FixtureRequest,
    _reset_postgres: None,
    postgres_conninfo: str,
) -> UUID | None:
    if request.node.get_closest_marker("orphan_document_operation") is None:
        return None

    pool: AsyncConnectionPool = AsyncConnectionPool(postgres_conninfo, open=False)

    async with pool:
        writer = DocumentWriterPostgres(pool)
        operation_id = await writer.begin_ingestion("operator", "group-1")
        await writer.start_processing(
            operation_id,
            (
                DocumentFileIngestSelection(
                    "drive-1",
                    "item-1",
                    "report-1.docx",
                    "c-tag-1",
                    "content-v2",
                    (ProcessingStatus.NEW,),
                    ("selected",),
                ),
            ),
            DocumentDiscoverySummary(processed_count=1),
        )

    return operation_id


@pytest.fixture
def ingested_document_store(
    api_client: httpx.AsyncClient,
) -> TypeDbIngestedDocumentStore:
    _ = api_client

    store = get_application_state().ingested_document_store
    assert isinstance(store, TypeDbIngestedDocumentStore)
    return store


@pytest.fixture
async def qdrant_base(
    api_client: httpx.AsyncClient,
) -> AsyncIterator[QdrantBase]:
    _ = api_client

    async with aclosing(QdrantBase()) as base:
        yield base


@pytest.fixture
def pause_embedding_request(
    monkeypatch: pytest.MonkeyPatch,
    vcr: Cassette,
) -> tuple[anyio.Event, anyio.Event]:
    _ = vcr

    reached = anyio.Event()
    resume = anyio.Event()
    send_request = httpx.AsyncHTTPTransport.handle_async_request

    async def pause_first_embedding(
        transport: httpx.AsyncHTTPTransport, request: httpx.Request
    ) -> httpx.Response:
        if request.url.path.endswith("/embeddings") and not reached.is_set():
            reached.set()
            await resume.wait()

        return await send_request(transport, request)

    monkeypatch.setattr(
        httpx.AsyncHTTPTransport, "handle_async_request", pause_first_embedding
    )

    return reached, resume
