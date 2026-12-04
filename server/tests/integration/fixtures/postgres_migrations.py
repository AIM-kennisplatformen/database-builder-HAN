from collections.abc import Iterator
from uuid import uuid4

import pytest
from psycopg import Connection, sql
from psycopg.conninfo import make_conninfo

from config import config


@pytest.fixture
def missing_database(
    monkeypatch: pytest.MonkeyPatch, _verify_test_database: None
) -> Iterator[tuple[Connection, str]]:
    settings = config.postgres
    database_name = f'han_alembic_{uuid4().hex}-"quoted"_test'
    monkeypatch.setattr(settings, "db", database_name)
    maintenance_conninfo = make_conninfo(
        dbname="postgres",
        user=settings.user,
        password=settings.password,
        host=settings.host,
        port=settings.port,
    )
    with Connection.connect(maintenance_conninfo, autocommit=True) as maintenance:
        try:
            yield maintenance, database_name
        finally:
            cursor = maintenance.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s", (database_name,)
            )
            if cursor.fetchone() is not None:
                _ = maintenance.execute(
                    sql.SQL("DROP DATABASE {} WITH (FORCE)").format(
                        sql.Identifier(database_name)
                    )
                )
