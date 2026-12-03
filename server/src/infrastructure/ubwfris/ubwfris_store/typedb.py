"""Coordinate UBW FRIS imports with PostgreSQL runs and TypeDB data."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import asdict, replace
from json import dumps
from typing import Literal, cast
from uuid import UUID

import anyio
from psycopg import AsyncConnection, sql
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from domain.models.employee import Employee
from domain.models.person import Person
from domain.models.ubwfris import (
    IbRow,
    RhaRow,
    UbwfrisFailureSummary,
    UbwfrisSuccessSummary,
)
from domain.ports.ubwfris.ubwfris_store import UbwfrisWriter
from domain.use_cases.employee_resolution import (
    EmployeeResolver,
    normalize_employee_name,
)
from infrastructure.shared.postgres.graph_provenance import (
    GraphProvenanceRecord,
    finalize_publication,
    graph_publication_connection,
)
from infrastructure.shared.postgres.json_serialization import record_to_json
from infrastructure.ubwfris.ubwfris_store.postgres import (
    UBWFRIS_RESET_LOCKS,
    IbWriterPostgres,
    RhaWriterPostgres,
    interrupt_ubwfris_snapshots,
)
from infrastructure.ubwfris.ubwfris_store.workbook_graph import (
    UbwfrisResolvedRow,
    WorkbookGraphTypeDb,
)


class UbwfrisWriterTypeDb[T: IbRow | RhaRow]:
    """Resolve accepted source rows and publish all graph facts atomically."""

    def __init__(
        self,
        pool: AsyncConnectionPool,
        graph: WorkbookGraphTypeDb,
        resolver: EmployeeResolver,
        row_type: Literal["ib", "rha"],
        recover_employee_publications: Callable[[AsyncConnection], Awaitable[None]],
    ) -> None:
        self._recover_employee_publications: Callable[
            [AsyncConnection], Awaitable[None]
        ] = recover_employee_publications
        self._pool: AsyncConnectionPool = pool
        self._graph: WorkbookGraphTypeDb = graph
        self._resolver: EmployeeResolver = resolver
        self._row_type: Literal["ib", "rha"] = row_type
        self._runs: UbwfrisWriter[T] = cast(
            UbwfrisWriter[T],
            IbWriterPostgres(pool) if row_type == "ib" else RhaWriterPostgres(pool),
        )
        self._rows_by_snapshot: dict[str, list[UbwfrisResolvedRow]] = {}

    async def begin_operation(
        self, operation_id: UUID, principal_id: str, snapshot_id: str
    ) -> None:
        await self._runs.begin_operation(operation_id, principal_id, snapshot_id)

    async def begin_snapshot(self, snapshot_id: str) -> None:
        await self._runs.begin_snapshot(snapshot_id)

    async def _resolve_person_name(
        self, name: str, people_by_name: dict[str, list[Person]]
    ) -> tuple[Person | None, Employee | None, str]:
        normalized_name = normalize_employee_name(name)
        if normalized_name not in people_by_name:
            people_by_name[normalized_name] = await self._graph.find_people(name)
        people = people_by_name[normalized_name]
        if len(people) == 1:
            return people[0], None, "matched"
        employee = await self._resolver.resolve_employee(name)
        return None, employee, self._resolver.resolution_status(name)

    async def _resolve_row(
        self, row: T, people_by_name: dict[str, list[Person]]
    ) -> UbwfrisResolvedRow:
        person = None
        if isinstance(row, RhaRow):
            person = await self._graph.get_person_for_ubwfris_identity(
                row.employee_number
            )
        employee = None
        employee_status = "matched"
        if person is None:
            person, employee, employee_status = await self._resolve_person_name(
                row.employee_name, people_by_name
            )
        manager = None
        manager_person = None
        manager_status = "unmatched"
        if isinstance(row, RhaRow):
            manager_person, manager, manager_status = await self._resolve_person_name(
                row.project_manager, people_by_name
            )
        return UbwfrisResolvedRow(
            row,
            employee,
            manager,
            employee_status,
            manager_status,
            person,
            manager_person,
        )

    async def stage_ubwfris_rows(self, snapshot_id: str, rows: Sequence[T]) -> int:
        _ = await self._runs.stage_ubwfris_rows(snapshot_id, rows)
        resolved_rows = self._rows_by_snapshot.setdefault(snapshot_id, [])
        people_by_name: dict[str, list[Person]] = {}
        for row in rows:
            resolved_rows.append(await self._resolve_row(row, people_by_name))
        ids_by_employee_number: dict[str, set[str]] = {}
        for resolved in resolved_rows:
            if isinstance(resolved.row, RhaRow) and resolved.employee is not None:
                ids_by_employee_number.setdefault(
                    resolved.row.employee_number, set()
                ).add(resolved.employee.id)
        self._rows_by_snapshot[snapshot_id] = [
            replace(
                resolved,
                employee=None,
                employee_resolution="conflicting_employee_number",
            )
            if isinstance(resolved.row, RhaRow)
            and len(ids_by_employee_number.get(resolved.row.employee_number, set())) > 1
            else resolved
            for resolved in resolved_rows
        ]
        return len(rows)

    async def publish_snapshot(
        self, snapshot_id: str, operation_id: UUID, summary: UbwfrisSuccessSummary
    ) -> None:
        with anyio.CancelScope(shield=True):
            async with graph_publication_connection(self._pool) as connection:
                await self._recover_employee_publications(connection)
                cursor = await connection.execute(
                    "SELECT status FROM ubwfris_snapshots WHERE id = %s AND row_type = %s",
                    (snapshot_id, self._row_type),
                )
                if await cursor.fetchone() != ("running",):
                    raise RuntimeError("UBWFRIS snapshot is not running")
                cursor = await connection.execute(
                    """UPDATE operation_runs SET summary = %s::jsonb
                       WHERE id = %s AND status = 'running' RETURNING id""",
                    (dumps(record_to_json(summary)), operation_id),
                )
                if await cursor.fetchone() is None:
                    raise RuntimeError("UBWFRIS operation is not running")

                def prepare_publication(
                    resolutions: Mapping[int, dict[str, object]],
                    profiles: Sequence[GraphProvenanceRecord],
                ) -> None:
                    anyio.from_thread.run(
                        _prepare_workbook,
                        connection,
                        self._row_type,
                        snapshot_id,
                        resolutions,
                        profiles,
                    )

                _ = await self._graph.publish_workbook(
                    self._row_type,
                    snapshot_id,
                    self._rows_by_snapshot.get(snapshot_id, []),
                    prepare_publication,
                )
                async with connection.transaction():
                    await _complete_workbook(connection, self._row_type, snapshot_id)
            _ = self._rows_by_snapshot.pop(snapshot_id, None)

    async def discard_snapshot(self, snapshot_id: str) -> None:
        with anyio.CancelScope(shield=True):
            if await reconcile_workbook(
                self._pool,
                self._graph,
                self._row_type,
                snapshot_id,
                self._recover_employee_publications,
            ):
                _ = self._rows_by_snapshot.pop(snapshot_id, None)
                return
            await self._runs.discard_snapshot(snapshot_id)
            _ = self._rows_by_snapshot.pop(snapshot_id, None)

    async def fail_operation(
        self,
        operation_id: UUID,
        failure_code: str,
        summary: UbwfrisFailureSummary,
        *,
        interrupted: bool = False,
    ) -> None:
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """SELECT 1 FROM ubwfris_snapshots AS snapshot
                   JOIN operation_runs AS operation
                     ON operation.kind = 'ubwfris.' || snapshot.row_type
                    AND operation.domain_ids->>'snapshot_id' = snapshot.id
                   WHERE operation.id = %s AND snapshot.status = 'running'
                     AND snapshot.graph_publication_id IS NOT NULL""",
                (operation_id,),
            )
            if await cursor.fetchone() is not None:
                return
        await self._runs.fail_operation(
            operation_id, failure_code, summary, interrupted=interrupted
        )

    async def delete_all_snapshots(self, row_type: Literal["ib", "rha"]) -> bool:
        with anyio.CancelScope(shield=True):
            async with graph_publication_connection(self._pool) as connection:
                await self._recover_employee_publications(connection)
                async with connection.transaction():
                    _ = await connection.execute(
                        "SELECT pg_advisory_xact_lock(%s)",
                        (UBWFRIS_RESET_LOCKS[row_type],),
                    )
                    cursor = await connection.execute(
                        "SELECT EXISTS (SELECT 1 FROM operation_runs WHERE kind = %s AND status = 'running') OR EXISTS (SELECT 1 FROM ubwfris_snapshots WHERE row_type = %s AND status = 'running')",
                        (f"ubwfris.{row_type}", row_type),
                    )
                    if await cursor.fetchone() != (False,):
                        return False
                    cursor = await connection.execute(
                        """WITH own AS MATERIALIZED (
                             SELECT DISTINCT fact_type, fact_id FROM workbook_fact_support
                             WHERE source_type = %s
                           ), other AS MATERIALIZED (
                             SELECT fact_type, fact_id FROM workbook_fact_support
                             WHERE source_type <> %s
                             UNION SELECT fact_type, fact_id FROM graph_provenance
                             UNION SELECT profile->>'fact_type', profile->>'fact_id'
                             FROM ubwfris_snapshots,
                               jsonb_array_elements(pending_graph_profiles) AS profile
                           )
                           SELECT own.fact_type, own.fact_id FROM own
                           LEFT JOIN other USING (fact_type, fact_id)
                           WHERE other.fact_id IS NULL""",
                        (f"ubwfris.{row_type}", f"ubwfris.{row_type}"),
                    )
                    facts = cast(list[tuple[str, str]], await cursor.fetchall())
                    await self._graph.delete_workbook_facts(facts)
                    _ = await connection.execute(
                        sql.SQL("DELETE FROM {}").format(
                            sql.Identifier(f"ubwfris_{row_type}_rows")
                        )
                    )
                    _ = await connection.execute(
                        "DELETE FROM ubwfris_snapshots WHERE row_type = %s", (row_type,)
                    )
                    _ = await connection.execute(
                        "DELETE FROM operation_runs WHERE kind = %s",
                        (f"ubwfris.{row_type}",),
                    )
        return True


async def _prepare_workbook(
    connection: AsyncConnection,
    row_type: Literal["ib", "rha"],
    snapshot_id: str,
    resolutions: Mapping[int, dict[str, object]],
    profiles: Sequence[GraphProvenanceRecord],
) -> None:
    representative = next(
        (
            cast(str, fact["id"])
            for resolution in resolutions.values()
            for fact in cast(list[dict[str, object]], resolution["facts"])
            if fact["type"] == f"{row_type}_hours_declaration"
        ),
        None,
    )
    if representative is None:
        raise RuntimeError("Workbook publication has no declaration witness")
    async with connection.transaction():
        cursor = await connection.execute(
            sql.SQL("""UPDATE {} AS source SET resolution = prepared.resolution
               FROM jsonb_to_recordset(%s) AS prepared(row_number INTEGER, resolution JSONB)
               WHERE source.snapshot_id = %s AND source.row_number = prepared.row_number""").format(
                sql.Identifier(f"ubwfris_{row_type}_rows")
            ),
            (
                Jsonb(
                    [
                        {"row_number": number, "resolution": resolution}
                        for number, resolution in resolutions.items()
                    ]
                ),
                snapshot_id,
            ),
        )
        if cursor.rowcount != len(resolutions):
            raise RuntimeError("Workbook resolution did not match every accepted row")
        cursor = await connection.execute(
            sql.SQL("SELECT count(*) FROM {} WHERE snapshot_id = %s").format(
                sql.Identifier(f"ubwfris_{row_type}_rows")
            ),
            (snapshot_id,),
        )
        if await cursor.fetchone() != (len(resolutions),):
            raise RuntimeError("Workbook resolution is missing accepted rows")
        cursor = await connection.execute(
            """UPDATE ubwfris_snapshots SET graph_publication_id = %s,
                 pending_graph_profiles = %s WHERE id = %s AND row_type = %s
                 AND status = 'running' RETURNING id""",
            (
                representative,
                Jsonb([asdict(record) for record in profiles]),
                snapshot_id,
                row_type,
            ),
        )
        if await cursor.fetchone() is None:
            raise RuntimeError("UBWFRIS snapshot is not running")


async def _complete_workbook(
    connection: AsyncConnection, row_type: Literal["ib", "rha"], snapshot_id: str
) -> None:
    cursor = await connection.execute(
        """SELECT graph_publication_id, pending_graph_profiles FROM ubwfris_snapshots
           WHERE id = %s AND row_type = %s AND status = 'running' FOR UPDATE""",
        (snapshot_id, row_type),
    )
    row = cast(
        tuple[str | None, list[dict[str, object]] | None] | None,
        await cursor.fetchone(),
    )
    if row is None or row[0] is None or row[1] is None:
        raise RuntimeError("Workbook publication has no durable resolution")
    profiles = [
        GraphProvenanceRecord(
            cast(str, record["source_type"]),
            cast(str, record["source_id"]),
            cast(int, record["row_number"]),
            cast(str, record["fact_type"]),
            cast(str, record["fact_id"]),
        )
        for record in row[1]
    ]
    await finalize_publication(connection, f"ubwfris.{row_type}", profiles)
    _ = await connection.execute(
        """UPDATE ubwfris_snapshots SET status = 'complete', pending_graph_profiles = NULL
           WHERE id = %s AND row_type = %s""",
        (snapshot_id, row_type),
    )
    _ = await connection.execute(
        """UPDATE operation_runs SET status = 'complete', finished_at = clock_timestamp(),
           failure_code = NULL WHERE kind = %s AND domain_ids->>'snapshot_id' = %s
             AND status = 'running' AND summary ? 'created_rows'""",
        (f"ubwfris.{row_type}", snapshot_id),
    )


async def reconcile_workbook(
    pool: AsyncConnectionPool,
    graph: WorkbookGraphTypeDb,
    row_type: Literal["ib", "rha"],
    snapshot_id: str,
    recover_employee_publications: Callable[[AsyncConnection], Awaitable[None]],
) -> bool:
    """Finalize saved resolutions only when their atomic graph write committed."""
    async with graph_publication_connection(pool) as connection:
        await recover_employee_publications(connection)
        cursor = await connection.execute(
            "SELECT status, graph_publication_id FROM ubwfris_snapshots WHERE id = %s AND row_type = %s",
            (snapshot_id, row_type),
        )
        row = cast(tuple[str, str | None] | None, await cursor.fetchone())
        if row is None:
            return False
        if row[0] == "complete":
            return True
        if row[1] is None:
            return False
        async with connection.transaction():
            if await graph.has_workbook(row_type, row[1]):
                await _complete_workbook(connection, row_type, snapshot_id)
                return True
            _ = await connection.execute(
                sql.SQL(
                    "UPDATE {} SET resolution = NULL WHERE snapshot_id = %s"
                ).format(sql.Identifier(f"ubwfris_{row_type}_rows")),
                (snapshot_id,),
            )
            _ = await connection.execute(
                """UPDATE ubwfris_snapshots SET graph_publication_id = NULL,
                   pending_graph_profiles = NULL WHERE id = %s AND row_type = %s""",
                (snapshot_id, row_type),
            )
        return False


async def interrupt_ubwfris_imports(
    pool: AsyncConnectionPool,
    graph: WorkbookGraphTypeDb,
    recover_employee_publications: Callable[[AsyncConnection], Awaitable[None]],
) -> None:
    async with pool.connection() as connection:
        cursor = await connection.execute(
            "SELECT id, row_type FROM ubwfris_snapshots WHERE status = 'running'"
        )
        snapshots = cast(
            list[tuple[str, Literal["ib", "rha"]]], await cursor.fetchall()
        )
    for snapshot_id, row_type in snapshots:
        _ = await reconcile_workbook(
            pool, graph, row_type, snapshot_id, recover_employee_publications
        )
    await interrupt_ubwfris_snapshots(pool)
