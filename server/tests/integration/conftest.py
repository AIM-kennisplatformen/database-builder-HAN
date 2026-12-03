import tarfile
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing, asynccontextmanager, closing
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

import anyio
import httpx
import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from huggingface_hub import constants as huggingface_constants
from kiota_abstractions.authentication.anonymous_authentication_provider import (
    AnonymousAuthenticationProvider,
)
from msgraph.graph_request_adapter import GraphRequestAdapter
from msgraph.graph_service_client import GraphServiceClient
from psycopg import AsyncConnection, sql
from psycopg.conninfo import make_conninfo
from psycopg_pool import AsyncConnectionPool
from qdrant_client import models
from typedb.driver import TransactionType
from vcr.cassette import Cassette
from vcr.request import Request as VcrRequest

import main
from config import config
from domain.models.documents.document_ingestion import (
    DocumentFileIngestSelection,
    ProcessingStatus,
)
from domain.models.documents.ingestion_operation import DocumentDiscoverySummary
from infrastructure.documents.document_vector_store.qdrant_base import QdrantBase
from infrastructure.documents.document_vector_store.typedb import (
    TypeDbIngestedDocumentStore,
)
from infrastructure.documents.document_writer.postgres import DocumentWriterPostgres
from infrastructure.shared.typedb.base import TypeDbBase
from migrations.typedb.migrate import migrate


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "orphan_document_operation: seed an orphan before application startup",
    )


@pytest.fixture(scope="session")
def _verify_test_database() -> None:
    for store, name in (
        ("PostgreSQL database", config.postgres.db),
        ("Qdrant collection", config.qdrant.collection),
        ("TypeDB database", config.typedb.database),
    ):
        if not name.endswith("_test"):
            raise RuntimeError(f"An isolated test {store} is required, got: {name!r}")


@pytest.fixture
def _anonymous_graph_client(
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
async def _reset_qdrant(_verify_test_database: None) -> None:
    async with aclosing(QdrantBase()) as base:
        _ = await base.client.delete(
            collection_name=base.collection,
            points_selector=models.FilterSelector(filter=models.Filter()),
            wait=True,
        )


@pytest.fixture
def _reset_typedb(_verify_test_database: None) -> None:
    with closing(TypeDbBase()) as base:
        _ = migrate(base, "up")
        with base.sync_transaction(TransactionType.WRITE) as transaction:
            _ = transaction.query(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
                "match $instance isa! $type; not { $instance isa typedb_migration; }; "
                + "not { $instance isa typedb_migration_revision; }; delete $instance;"
            ).resolve()
            transaction.commit()


@pytest.fixture(scope="session")
def postgres_conninfo(
    _verify_test_database: None,
) -> str:
    return make_conninfo(
        dbname=config.postgres.db,
        user=config.postgres.user,
        password=config.postgres.password,
        host=config.postgres.host,
        port=config.postgres.port,
    )


@pytest.fixture
async def _reset_postgres(
    postgres_conninfo: str,
) -> None:
    config_file = Path(__file__).resolve().parents[2] / "pyproject.toml"

    command.upgrade(
        AlembicConfig(toml_file=config_file),
        "head",
    )

    async with await AsyncConnection.connect(postgres_conninfo) as connection:
        cursor = await connection.execute(
            """
            SELECT tablename
            FROM pg_tables
            WHERE schemaname = 'public'
              AND tablename <> 'alembic_version'
            """
        )

        tables = await cursor.fetchall()

        if tables:
            await connection.execute(
                sql.SQL("TRUNCATE TABLE {} RESTART IDENTITY").format(
                    sql.SQL(", ").join(
                        sql.Identifier("public", table_name) for (table_name,) in tables
                    )
                )
            )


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


@pytest.fixture(scope="session")
def document_tokenizer_cache(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cache = tmp_path_factory.mktemp("document-tokenizer")
    archive_path = (
        Path(__file__).resolve().parents[1]
        / "fixtures/tokenizer/all-MiniLM-L6-v2.tar.gz"
    )

    with tarfile.open(archive_path) as archive:
        archive.extractall(cache, filter="data")

    return cache


@pytest.fixture
def _offline_document_tokenizer(
    monkeypatch: pytest.MonkeyPatch,
    document_tokenizer_cache: Path,
) -> None:
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("HF_HUB_CACHE", str(document_tokenizer_cache))
    monkeypatch.setattr(huggingface_constants, "HF_HUB_OFFLINE", True)
    monkeypatch.setattr(
        huggingface_constants, "HF_HUB_CACHE", str(document_tokenizer_cache)
    )


@pytest.fixture
def _document_ingestion_http(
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

    return main.app.state.ingested_document_store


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


@pytest.fixture
async def postgres_pool(
    _reset_postgres: None,
    postgres_conninfo: str,
) -> AsyncIterator[AsyncConnectionPool]:
    pool: AsyncConnectionPool = AsyncConnectionPool(postgres_conninfo, open=False)
    async with pool:
        yield pool


@pytest.fixture
async def postgres(
    postgres_conninfo: str,
) -> AsyncIterator[AsyncConnection]:
    async with await AsyncConnection.connect(
        postgres_conninfo, autocommit=True
    ) as connection:
        yield connection
