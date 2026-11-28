from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from kiota_abstractions.authentication.anonymous_authentication_provider import (
    AnonymousAuthenticationProvider,
)
from msgraph.graph_request_adapter import GraphRequestAdapter
from msgraph.graph_service_client import GraphServiceClient
from psycopg import AsyncConnection, sql
from psycopg.conninfo import make_conninfo

import main
from config import config


@pytest.fixture(scope="session")
def _verify_test_database() -> None:
    if not config.postgres.db.endswith("_test"):
        raise RuntimeError(
            f"An isolated test database is required, got: {config.postgres.db!r}"
        )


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

    class FakeQdrantStore:
        async def aclose(self) -> None:
            return None

    class FakeTypeDbStore:
        def close(self) -> None:
            return None

    monkeypatch.setattr(main, "QdrantDocumentVectorStore", FakeQdrantStore)
    monkeypatch.setattr(main, "TypeDbIngestedDocumentStore", FakeTypeDbStore)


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


@pytest.fixture(scope="session")
def _migrate_database(_verify_test_database: None) -> None:
    config_file = Path(__file__).resolve().parents[2] / "pyproject.toml"

    command.upgrade(
        AlembicConfig(toml_file=config_file),
        "head",
    )


@pytest.fixture
async def _reset_database(
    _migrate_database: None,
    postgres_conninfo: str,
) -> None:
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
    _anonymous_graph_client: None, _reset_database: None
) -> AsyncIterator[httpx.AsyncClient]:
    async with (
        main.app.router.lifespan_context(main.app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app),
            base_url="http://test",
        ) as client,
    ):
        yield client


@pytest.fixture
async def database(
    api_client: httpx.AsyncClient,
    postgres_conninfo: str,
) -> AsyncIterator[AsyncConnection]:
    _ = api_client
    async with await AsyncConnection.connect(
        postgres_conninfo, autocommit=True
    ) as connection:
        yield connection
