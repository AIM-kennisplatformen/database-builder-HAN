"""Alembic connection setup for the HAN PostgreSQL database."""

from typing import cast

import psycopg
from alembic import command, context
from psycopg import sql
from psycopg.errors import DuplicateDatabase, UniqueViolation
from sqlalchemy import create_engine
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

from config import config


def _is_upgrade() -> bool:
    command_spec = cast(object, getattr(context.config.cmd_opts, "cmd", None))
    if isinstance(command_spec, tuple) and command_spec:
        return command_spec[0] is command.upgrade
    # Programmatic Alembic commands expose their real migration callback here.
    context.configure(dialect_name="postgresql")
    callback = cast(object, context.get_context().opts.get("fn"))
    callback_module = cast(object, getattr(callback, "__module__", None))
    callback_name = cast(object, getattr(callback, "__name__", None))
    return callback_module == command.__name__ and callback_name == "upgrade"


def _create_database_if_missing(url: URL) -> None:
    database_name = url.database
    if not database_name:
        return
    maintenance_database = "template1" if database_name == "postgres" else "postgres"
    with psycopg.connect(
        host=url.host,
        port=url.port,
        user=url.username,
        password=url.password,
        dbname=maintenance_database,
        autocommit=True,
    ) as connection:
        query = "SELECT EXISTS (SELECT 1 FROM pg_database WHERE datname = %s)"
        if connection.execute(query, (database_name,)).fetchone() == (True,):
            return
        try:
            connection.execute(
                sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name))
            )
        except DuplicateDatabase, UniqueViolation:
            if connection.execute(query, (database_name,)).fetchone() != (True,):
                raise


def run_migrations_online() -> None:
    url = URL.create(
        drivername="postgresql+psycopg",
        username=config.postgres.user,
        password=config.postgres.password,
        host=config.postgres.host,
        port=config.postgres.port,
        database=config.postgres.db,
    )
    engine = create_engine(url, poolclass=NullPool)
    try:
        try:
            connection = engine.connect()
        except OperationalError:
            if not _is_upgrade():
                raise
            _create_database_if_missing(url)
            connection = engine.connect()
        with connection:
            context.configure(connection=connection, target_metadata=None)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    raise RuntimeError("Run migrations with a PostgreSQL connection")
run_migrations_online()
