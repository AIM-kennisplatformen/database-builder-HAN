"""Coordinate UBW FRIS imports with PostgreSQL runs and TypeDB data."""

from collections.abc import Sequence
from dataclasses import replace
from json import dumps
from typing import Literal, cast
from uuid import UUID

import anyio
from psycopg import sql
from psycopg_pool import AsyncConnectionPool

from domain.models.employee import Employee
from domain.models.person import Person
from domain.models.ubwfris import (
    IbRow,
    RhaRow,
    UbwfrisFailureSummary,
    UbwfrisSuccessSummary,
)
from domain.use_cases.employee_resolution import (
    EmployeeResolver,
    normalize_employee_name,
)
from infrastructure.postgres.json_serialization import record_to_json
from infrastructure.postgres.ubwfris_writer import (
    UBWFRIS_RESET_LOCKS,
    IbWriterPostgres,
    RhaWriterPostgres,
    interrupt_ubwfris_snapshots,
    pool_transaction,
)
from infrastructure.typedb.knowledge_graph import (
    KnowledgeGraphTypeDb,
    UbwfrisResolvedRow,
)


class UbwfrisWriterTypeDb[T: IbRow | RhaRow]:
    """Stage an import in request memory and publish all graph facts atomically."""

    def __init__(
        self,
        pool: AsyncConnectionPool,
        graph: KnowledgeGraphTypeDb,
        resolver: EmployeeResolver,
        row_type: Literal["ib", "rha"],
    ) -> None:
        self._pool: AsyncConnectionPool = pool
        self._graph: KnowledgeGraphTypeDb = graph
        self._resolver: EmployeeResolver = resolver
        self._row_type: Literal["ib", "rha"] = row_type
        self._runs: IbWriterPostgres | RhaWriterPostgres = (
            IbWriterPostgres(pool) if row_type == "ib" else RhaWriterPostgres(pool)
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
            # Persist the intended outcome before the cross-store commit so startup
            # can reconcile a graph commit whose PostgreSQL completion was interrupted.
            async with self._pool.connection() as connection:
                _ = await connection.execute(
                    "UPDATE operation_runs SET summary = %s::jsonb WHERE id = %s AND status = 'running'",
                    (dumps(record_to_json(summary)), operation_id),
                )
            async with pool_transaction(self._pool) as connection:
                _ = await connection.execute(
                    "SELECT pg_advisory_xact_lock(7368369943385156101)"
                )
                cursor = await connection.execute(
                    "SELECT status FROM ubwfris_snapshots WHERE id = %s AND row_type = %s FOR UPDATE",
                    (snapshot_id, self._row_type),
                )
                if await cursor.fetchone() != ("running",):
                    raise RuntimeError("UBWFRIS snapshot is not running")
                cursor = await connection.execute(
                    "SELECT status FROM operation_runs WHERE id = %s FOR UPDATE",
                    (operation_id,),
                )
                if await cursor.fetchone() != ("running",):
                    raise RuntimeError("UBWFRIS operation is not running")
                await self._graph.publish_workbook(
                    self._row_type,
                    snapshot_id,
                    self._rows_by_snapshot.get(snapshot_id, []),
                )
                _ = await connection.execute(
                    "UPDATE ubwfris_snapshots SET status = 'complete' WHERE id = %s AND row_type = %s",
                    (snapshot_id, self._row_type),
                )
                _ = await connection.execute(
                    "UPDATE operation_runs SET status = 'complete', finished_at = now(), failure_code = NULL WHERE id = %s",
                    (operation_id,),
                )
            _ = self._rows_by_snapshot.pop(snapshot_id, None)

    async def discard_snapshot(self, snapshot_id: str) -> None:
        with anyio.CancelScope(shield=True):
            _ = self._rows_by_snapshot.pop(snapshot_id, None)
            if await self._graph.has_workbook(self._row_type, snapshot_id):
                await reconcile_workbook(self._pool, self._row_type, snapshot_id)
                return
            await self._runs.discard_snapshot(snapshot_id)

    async def fail_operation(
        self,
        operation_id: UUID,
        failure_code: str,
        summary: UbwfrisFailureSummary,
        *,
        interrupted: bool = False,
    ) -> None:
        await self._runs.fail_operation(
            operation_id, failure_code, summary, interrupted=interrupted
        )

    async def delete_all_snapshots(self, row_type: Literal["ib", "rha"]) -> bool:
        with anyio.CancelScope(shield=True):
            async with pool_transaction(self._pool) as connection:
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
                    "SELECT id FROM ubwfris_snapshots WHERE row_type = %s",
                    (row_type,),
                )
                snapshots = cast(list[tuple[str]], await cursor.fetchall())
                await self._graph.delete_workbooks(
                    row_type, [snapshot[0] for snapshot in snapshots]
                )
                for table in (
                    f"ubwfris_{row_type}_rows",
                    f"ubwfris_{row_type}_rows_staging",
                ):
                    _ = await connection.execute(
                        sql.SQL("DELETE FROM {}").format(sql.Identifier(table))
                    )
                _ = await connection.execute(
                    "DELETE FROM ubwfris_snapshots WHERE row_type = %s", (row_type,)
                )
                _ = await connection.execute(
                    "DELETE FROM operation_runs WHERE kind = %s",
                    (f"ubwfris.{row_type}",),
                )
        return True


async def reconcile_workbook(
    pool: AsyncConnectionPool, row_type: Literal["ib", "rha"], snapshot_id: str
) -> None:
    async with pool.connection() as connection, connection.transaction():
        _ = await connection.execute(
            "UPDATE ubwfris_snapshots SET status = 'complete' WHERE id = %s AND row_type = %s",
            (snapshot_id, row_type),
        )
        _ = await connection.execute(
            """UPDATE operation_runs SET status = 'complete', finished_at = now(), failure_code = NULL
               WHERE kind = %s AND domain_ids->>'snapshot_id' = %s AND status = 'running'
                 AND summary ? 'created_rows'""",
            (f"ubwfris.{row_type}", snapshot_id),
        )


async def interrupt_ubwfris_imports(
    pool: AsyncConnectionPool, graph: KnowledgeGraphTypeDb
) -> None:
    async with pool.connection() as connection:
        cursor = await connection.execute(
            "SELECT id, row_type FROM ubwfris_snapshots WHERE status = 'running'"
        )
        snapshots = cast(
            list[tuple[str, Literal["ib", "rha"]]], await cursor.fetchall()
        )
    for snapshot_id, row_type in snapshots:
        if await graph.has_workbook(row_type, snapshot_id):
            await reconcile_workbook(pool, row_type, snapshot_id)
    await interrupt_ubwfris_snapshots(pool)
