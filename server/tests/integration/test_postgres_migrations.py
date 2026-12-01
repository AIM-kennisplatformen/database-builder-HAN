from collections.abc import Iterator
from functools import partial
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from psycopg import Connection, sql
from psycopg.conninfo import make_conninfo
from sqlalchemy.exc import OperationalError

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


def alembic_config() -> AlembicConfig:
    return AlembicConfig(
        toml_file=Path(__file__).resolve().parents[2] / "pyproject.toml"
    )


def target_conninfo(database_name: str) -> str:
    settings = config.postgres
    return make_conninfo(
        dbname=database_name,
        user=settings.user,
        password=settings.password,
        host=settings.host,
        port=settings.port,
    )


def test_upgrade_creates_missing_database_and_preserves_existing_data(
    missing_database: tuple[Connection, str],
) -> None:
    maintenance, database_name = missing_database
    cursor = maintenance.execute(
        "SELECT 1 FROM pg_database WHERE datname = %s", (database_name,)
    )
    assert cursor.fetchone() is None
    migration_config = alembic_config()
    expected_head = ScriptDirectory.from_config(migration_config).get_current_head()

    expected_tables = {
        "operation_runs",
        "employee_sync_staging",
        "graph_provenance",
        "ubwfris_snapshots",
        "ubwfris_ib_rows",
        "ubwfris_rha_rows",
        "document_ingest_file_runs",
        "document_source_records",
    }
    tables_query = """SELECT tablename FROM pg_tables
                      WHERE schemaname = 'public' AND tablename <> 'alembic_version'"""
    command.upgrade(migration_config, "head")

    with Connection.connect(target_conninfo(database_name)) as connection:
        cursor = connection.execute(tables_query)
        assert {row[0] for row in cursor.fetchall()} == expected_tables

    command.downgrade(migration_config, "015_document_file_history")
    command.upgrade(migration_config, "head")

    with Connection.connect(target_conninfo(database_name)) as connection:
        cursor = connection.execute("SELECT version_num FROM alembic_version")
        assert cursor.fetchone() == (expected_head,)
        cursor = connection.execute(tables_query)
        assert {row[0] for row in cursor.fetchall()} == expected_tables
        _ = connection.execute("CREATE TABLE migration_marker (value TEXT NOT NULL)")
        _ = connection.execute(
            "INSERT INTO migration_marker (value) VALUES (%s)", ("preserved",)
        )

    command.upgrade(migration_config, "head")

    with Connection.connect(target_conninfo(database_name)) as connection:
        cursor = connection.execute("SELECT value FROM migration_marker")
        assert cursor.fetchall() == [("preserved",)]
        cursor = connection.execute("SELECT version_num FROM alembic_version")
        assert cursor.fetchone() == (expected_head,)


@pytest.mark.parametrize("operation", ["current", "downgrade"])
def test_other_commands_do_not_create_missing_database(
    missing_database: tuple[Connection, str], operation: str
) -> None:
    maintenance, database_name = missing_database
    migration_command = (
        command.current
        if operation == "current"
        else partial(command.downgrade, revision="base")
    )
    migration_config = alembic_config()
    with pytest.raises(OperationalError, match="does not exist"):
        migration_command(migration_config)
    cursor = maintenance.execute(
        "SELECT 1 FROM pg_database WHERE datname = %s", (database_name,)
    )
    assert cursor.fetchone() is None
