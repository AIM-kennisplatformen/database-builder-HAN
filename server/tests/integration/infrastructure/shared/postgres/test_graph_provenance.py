from contextlib import closing
from typing import cast
from uuid import uuid4

import httpx
import pytest
from psycopg import AsyncConnection
from typedb.driver import (
    Credentials,
    DriverOptions,
    DriverTlsConfig,
    TransactionType,
    TypeDB,
)

from config import config
from infrastructure.shared.typedb.client import TypeDbClient
from infrastructure.shared.typedb.query import execute, rows


@pytest.mark.anyio
async def test_person_accepts_multiple_postgres_provenance_sources(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
) -> None:
    _ = api_client
    person_id = str(uuid4())
    with closing(TypeDbClient()) as typedb_client:
        with typedb_client.sync_transaction(TransactionType.WRITE) as transaction:
            execute(
                transaction,
                "given $id: string; insert $person isa person, has person_id == $id;",
                [{"id": person_id}],
            )
            transaction.commit()
        with typedb_client.sync_transaction(TransactionType.READ) as transaction:
            people = list(
                rows(
                    transaction,
                    "given $id: string; match $person isa person, has person_id == $id; select $person;",
                    [{"id": person_id}],
                )
            )
            assert len(people) == 1

    settings = config.typedb
    tls = (
        DriverTlsConfig.enabled_with_native_root_ca()
        if settings.tls_enabled
        else DriverTlsConfig.disabled()
    )
    with closing(
        TypeDB.driver(
            f"{settings.host}:{settings.port_rpc}",
            Credentials(settings.username, settings.password),
            DriverOptions(tls),
        )
    ) as driver:
        schema = cast(str, driver.databases.get(settings.database).type_schema())  # pyright: ignore[reportUnknownMemberType]
    for label in (
        "provenance",
        "annotation_provenance",
        "microsoft_profile_provenance",
        "ubwfris_snapshot_provenance",
        "ubwfris_row_provenance",
        "document_version_provenance",
    ):
        assert f"relation {label}" not in schema

    await postgres.execute(
        """INSERT INTO graph_provenance
             (source_type, source_id, row_number, fact_type, fact_id)
           VALUES ('annotation', 'annotation-one', 0, 'person', %s),
                  ('annotation', 'annotation-two', 0, 'person', %s)""",
        (person_id, person_id),
    )
    cursor = await postgres.execute(
        """SELECT source_id, fact_id FROM graph_provenance
           WHERE source_type = 'annotation' AND fact_type = 'person'
           ORDER BY source_id"""
    )
    assert await cursor.fetchall() == [
        ("annotation-one", person_id),
        ("annotation-two", person_id),
    ]
