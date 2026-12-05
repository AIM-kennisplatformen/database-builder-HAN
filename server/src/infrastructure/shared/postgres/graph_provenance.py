"""Retain source ownership separately from the graph's domain facts."""

from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from typing import Any, cast

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

GRAPH_PUBLICATION_LOCK = 7368369943385156101


async def _connect(pool: AsyncConnectionPool, *, autocommit: bool) -> AsyncConnection:
    conninfo = pool.conninfo
    if not isinstance(conninfo, str):
        value = conninfo()
        conninfo = value if isinstance(value, str) else await value
    options = pool.kwargs
    if options is not None and not isinstance(options, dict):
        resolved = options()
        options = resolved if isinstance(resolved, dict) else await resolved
    kwargs = cast(dict[str, Any], options).copy() if options is not None else {}
    _ = kwargs.pop("autocommit", None)
    return await AsyncConnection.connect(conninfo, autocommit=autocommit, **kwargs)


@asynccontextmanager
async def graph_publication_connection(
    pool: AsyncConnectionPool,
) -> AsyncGenerator[AsyncConnection]:
    """Keep the shared graph lock across separately durable SQL phases."""
    async with await _connect(pool, autocommit=True) as connection:
        _ = await connection.execute(
            "SELECT pg_advisory_lock(%s)", (GRAPH_PUBLICATION_LOCK,)
        )
        try:
            yield connection
        finally:
            _ = await connection.execute(
                "SELECT pg_advisory_unlock(%s)", (GRAPH_PUBLICATION_LOCK,)
            )


@dataclass(frozen=True)
class GraphProvenanceRecord:
    source_type: str
    source_id: str
    row_number: int
    fact_type: str
    fact_id: str


async def add_records(
    connection: AsyncConnection, records: Sequence[GraphProvenanceRecord]
) -> None:
    if not records:
        return
    _ = await connection.execute(
        """INSERT INTO graph_provenance
             (source_type, source_id, row_number, fact_type, fact_id)
           SELECT source_type, source_id, row_number, fact_type, fact_id
           FROM jsonb_to_recordset(%s) AS source(
             source_type TEXT, source_id TEXT, row_number INTEGER,
             fact_type TEXT, fact_id TEXT)
           ON CONFLICT DO NOTHING""",
        (Jsonb([asdict(record) for record in records]),),
    )


async def load_profile_facts(
    pool: AsyncConnectionPool, graph_id: str
) -> dict[str, set[str]]:
    profiles = await load_profiles_facts(pool, [graph_id])
    return profiles.get(graph_id, {})


async def load_profiles_facts(
    pool: AsyncConnectionPool, graph_ids: Sequence[str] | None = None
) -> dict[str, dict[str, set[str]]]:
    async with await _connect(pool, autocommit=True) as connection:
        return await query_profiles_facts(connection, graph_ids)


async def query_profiles_facts(
    connection: AsyncConnection, graph_ids: Sequence[str] | None
) -> dict[str, dict[str, set[str]]]:
    cursor = await connection.execute(
        """SELECT source_id, fact_type, fact_id FROM graph_provenance
           WHERE source_type = 'microsoft_graph' AND (%s::text[] IS NULL OR source_id = ANY(%s))""",
        (
            list(graph_ids) if graph_ids is not None else None,
            list(graph_ids) if graph_ids is not None else None,
        ),
    )
    profiles: dict[str, dict[str, set[str]]] = {}
    for source_id, kind, fact_id in cast(
        list[tuple[str, str, str]], await cursor.fetchall()
    ):
        profiles.setdefault(source_id, {}).setdefault(kind, set()).add(fact_id)
    return profiles


async def finalize_publication(
    connection: AsyncConnection,
    source_type: str,
    records: Sequence[GraphProvenanceRecord],
) -> None:
    profile_ids = list(
        {
            record.source_id
            for record in records
            if record.source_type == "microsoft_graph"
        }
    )
    if profile_ids:
        if source_type.startswith("ubwfris."):
            cursor = await connection.execute(
                "SELECT DISTINCT source_id FROM graph_provenance WHERE source_type = 'microsoft_graph' AND source_id = ANY(%s)",
                (profile_ids,),
            )
            existing_ids = {row[0] for row in await cursor.fetchall()}
            records = [
                record
                for record in records
                if record.source_type != "microsoft_graph"
                or record.source_id not in existing_ids
            ]
        else:
            _ = await connection.execute(
                "DELETE FROM graph_provenance WHERE source_type = 'microsoft_graph' AND source_id = ANY(%s)",
                (profile_ids,),
            )
    await add_records(connection, records)
