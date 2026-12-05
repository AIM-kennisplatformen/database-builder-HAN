from collections.abc import AsyncIterator
from contextlib import aclosing, closing
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from psycopg import AsyncConnection, sql
from psycopg.conninfo import make_conninfo
from psycopg_pool import AsyncConnectionPool
from qdrant_client import models
from typedb.driver import TransactionType

from config import config
from infrastructure.documents.vector_store.qdrant_base import QdrantBase
from infrastructure.shared.typedb.client import TypeDbClient
from migrations.typedb.migrate import migrate


@pytest.fixture(scope="session", name="_verify_test_database")
def verify_test_database() -> None:
    for store, name in (
        ("PostgreSQL database", config.postgres.db),
        ("Qdrant collection", config.qdrant.collection),
        ("TypeDB database", config.typedb.database),
    ):
        if not name.endswith("_test"):
            raise RuntimeError(f"An isolated test {store} is required, got: {name!r}")


@pytest.fixture(name="_reset_qdrant")
async def reset_qdrant(_verify_test_database: None) -> None:
    async with aclosing(QdrantBase()) as base:
        _ = await base.client.delete(
            collection_name=base.collection,
            points_selector=models.FilterSelector(filter=models.Filter()),
            wait=True,
        )


@pytest.fixture(name="_reset_typedb")
def reset_typedb(_verify_test_database: None) -> None:
    with closing(TypeDbClient()) as typedb_client:
        _ = migrate(typedb_client, "up")
        with typedb_client.sync_transaction(TransactionType.WRITE) as transaction:
            _ = transaction.query(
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


@pytest.fixture(name="_migrate_postgres")
def migrate_postgres(_verify_test_database: None) -> None:
    config_file = Path(__file__).resolve().parents[3] / "alembic.ini"

    command.upgrade(
        AlembicConfig(file_=config_file),
        "head",
    )


@pytest.fixture(name="_reset_postgres")
async def reset_postgres(
    postgres_conninfo: str,
    _migrate_postgres: None,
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
