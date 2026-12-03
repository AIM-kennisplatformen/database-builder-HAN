"""Coordinate durable employee publication and PostgreSQL source ownership."""

from json import dumps
from typing import cast, override
from uuid import UUID

import anyio
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from domain.models.employee import (
    Employee,
    EmployeeSelfReportedDetails,
    EmployeeSyncFailureSummary,
    EmployeeSyncSuccessSummary,
    EmploymentDetails,
)
from domain.ports.employees.employee_store import (
    EmployeeSyncCounts,
    EmployeeWriteOutcome,
    EmployeeWriter,
)
from infrastructure.employees.employee_store.postgres import (
    EMPLOYEE_RESET_LOCK,
    EmployeeSyncRunStorePostgres,
    employee_transaction,
)
from infrastructure.employees.employee_store.profile_publication import (
    EmployeeProfilePublicationTypeDb,
)
from infrastructure.shared.postgres.graph_provenance import (
    GraphProvenanceRecord,
    finalize_publication,
    graph_publication_connection,
    query_profiles_facts,
)
from infrastructure.shared.postgres.json_serialization import record_to_json


class EmployeeWriterTypeDb(EmployeeSyncRunStorePostgres, EmployeeWriter):
    """Retain replayable profiles until graph and source ownership are durable."""

    def __init__(
        self, pool: AsyncConnectionPool, graph: EmployeeProfilePublicationTypeDb
    ) -> None:
        super().__init__(pool)
        self._graph: EmployeeProfilePublicationTypeDb = graph

    @override
    async def stage_employee(
        self, run_id: UUID, employee: Employee
    ) -> EmployeeWriteOutcome:
        async with employee_transaction(self._pool) as (connection, cursor):
            _ = await cursor.execute(
                "SELECT status FROM operation_runs WHERE id = %s AND kind = 'employee.sync' FOR UPDATE",
                (run_id,),
            )
            if await cursor.fetchone() != ("running",):
                raise RuntimeError("Employee sync run is not active")
            employee = Employee(
                employee.id,
                employee.display_name,
                employee.given_name,
                employee.surname,
                employee.mail,
                employee.employment_details,
                employee.self_reported_details,
                True,
            )
            employment = employee.employment_details or EmploymentDetails()
            details = employee.self_reported_details or EmployeeSelfReportedDetails()
            _ = await cursor.execute(
                """INSERT INTO employee_sync_staging
                     (run_id, employee_id, display_name, given_name, surname, mail,
                      company_name, department, job_title, skills, responsibilities,
                      interests, account_enabled)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (run_id, employee_id) DO UPDATE SET
                     display_name = EXCLUDED.display_name, given_name = EXCLUDED.given_name,
                     surname = EXCLUDED.surname, mail = EXCLUDED.mail,
                     company_name = EXCLUDED.company_name, department = EXCLUDED.department,
                     job_title = EXCLUDED.job_title, skills = EXCLUDED.skills,
                     responsibilities = EXCLUDED.responsibilities, interests = EXCLUDED.interests,
                     account_enabled = EXCLUDED.account_enabled""",
                (
                    run_id,
                    employee.id,
                    employee.display_name,
                    employee.given_name,
                    employee.surname,
                    employee.mail,
                    employment.company_name,
                    employment.department,
                    employment.job_title,
                    details.skills,
                    details.responsibilities,
                    details.interests,
                    employee.account_enabled,
                ),
            )
            profile_facts = await query_profiles_facts(connection, [employee.id])
            return await self._graph.employee_write_outcome(
                employee, profile_facts.get(employee.id, {})
            )

    async def _load_employees(
        self, connection: AsyncConnection, run_id: UUID
    ) -> list[Employee]:
        cursor = await connection.execute(
            """SELECT employee_id, display_name, given_name, surname, mail,
                      company_name, department, job_title, skills, responsibilities,
                      interests, account_enabled
               FROM employee_sync_staging WHERE run_id = %s ORDER BY employee_id""",
            (run_id,),
        )
        employees: list[Employee] = []
        for row in await cursor.fetchall():
            values = cast(
                tuple[
                    str,
                    str | None,
                    str | None,
                    str | None,
                    str | None,
                    str | None,
                    str | None,
                    str | None,
                    list[str] | None,
                    list[str] | None,
                    list[str] | None,
                    bool | None,
                ],
                row,
            )
            employees.append(
                Employee(
                    *values[:5],
                    EmploymentDetails(*values[5:8]),
                    EmployeeSelfReportedDetails(*values[8:11]),
                    values[11],
                )
            )
        return employees

    async def _save_publication_counts(
        self, connection: AsyncConnection, run_id: UUID, counts: EmployeeSyncCounts
    ) -> None:
        _ = await connection.execute(
            "UPDATE operation_runs SET publication_counts = COALESCE(publication_counts, %s::jsonb) WHERE id = %s AND kind = 'employee.sync'",
            (
                dumps(
                    {
                        "created": counts.created,
                        "updated": counts.updated,
                        "unchanged": counts.unchanged,
                    }
                ),
                run_id,
            ),
        )

    async def _publish_run(
        self, connection: AsyncConnection, run_id: UUID, *, recovering: bool
    ) -> EmployeeSyncCounts:
        cursor = await connection.execute(
            "SELECT status, publish_requested, publication_counts FROM operation_runs WHERE id = %s AND kind = 'employee.sync'",
            (run_id,),
        )
        run = cast(
            tuple[str, bool, dict[str, int] | None] | None, await cursor.fetchone()
        )
        if run is None or (run[0] != "running" and not (recovering and run[1])):
            raise RuntimeError("Employee sync run is not active")
        employees = await self._load_employees(connection, run_id)
        _ = await connection.execute(
            "UPDATE operation_runs SET publish_requested = TRUE WHERE id = %s AND kind = 'employee.sync'",
            (run_id,),
        )
        protected_fact_ids = await self._protected_fact_ids(connection)
        provenance: list[GraphProvenanceRecord] = []
        commit_started = False

        def prepare_commit(result: EmployeeSyncCounts) -> None:
            nonlocal commit_started
            anyio.from_thread.run(
                self._save_publication_counts, connection, run_id, result
            )
            commit_started = True

        try:
            counts = await self._graph.publish_employees(
                employees, provenance, prepare_commit, protected_fact_ids
            )
        except BaseException:
            if not run[1] and not commit_started:
                async with connection.transaction():
                    _ = await connection.execute(
                        "UPDATE operation_runs SET publish_requested = FALSE, publication_counts = NULL WHERE id = %s AND kind = 'employee.sync'",
                        (run_id,),
                    )
                    _ = await connection.execute(
                        "DELETE FROM employee_sync_staging WHERE run_id = %s", (run_id,)
                    )
            raise
        if recovering and run[2] is not None:
            counts = EmployeeSyncCounts(
                run[2]["created"], run[2]["updated"], run[2]["unchanged"]
            )
        async with connection.transaction():
            await finalize_publication(connection, "employee.sync", provenance)
            _ = await connection.execute(
                """UPDATE operation_runs SET status = 'complete', publish_requested = FALSE,
                     finished_at = clock_timestamp(), summary = %s::jsonb,
                     failure_code = NULL WHERE id = %s AND kind = 'employee.sync'""",
                (
                    dumps(
                        record_to_json(
                            EmployeeSyncSuccessSummary(
                                counts.created, counts.updated, counts.unchanged
                            )
                        )
                    ),
                    run_id,
                ),
            )
            _ = await connection.execute(
                "DELETE FROM employee_sync_staging WHERE run_id = %s", (run_id,)
            )
        return counts

    async def _protected_fact_ids(self, connection: AsyncConnection) -> set[str]:
        cursor = await connection.execute(
            """SELECT fact_id FROM graph_provenance WHERE source_type <> 'microsoft_graph'
                 AND fact_type IN ('person', 'microsoft_identity', 'microsoft_association',
                   'contact_card', 'contact_association', 'employment', 'competency', 'responsibility', 'interest')
               UNION SELECT person.id FROM (
                 SELECT resolution FROM ubwfris_ib_rows
                 UNION ALL SELECT resolution FROM ubwfris_rha_rows
               ) AS source CROSS JOIN LATERAL (
                 VALUES (source.resolution->'employee'->>'person_id'),
                        (source.resolution->'manager'->>'person_id')
               ) AS person(id) WHERE person.id IS NOT NULL
               UNION SELECT profile->>'fact_id' FROM ubwfris_snapshots,
                 jsonb_array_elements(pending_graph_profiles) AS profile
               WHERE profile->>'fact_type' IN ('person', 'microsoft_identity',
                 'microsoft_association', 'contact_card', 'contact_association',
                 'employment', 'competency', 'responsibility', 'interest')"""
        )
        return {cast(str, row[0]) for row in await cursor.fetchall()}

    async def recover_publications(
        self, connection: AsyncConnection, exclude_run_id: UUID | None = None
    ) -> None:
        cursor = await connection.execute(
            "SELECT id FROM operation_runs WHERE kind = 'employee.sync' AND publish_requested AND id IS DISTINCT FROM %s ORDER BY started_at, id",
            (exclude_run_id,),
        )
        run_rows = cast(list[tuple[UUID]], await cursor.fetchall())
        for (run_id,) in run_rows:
            _ = await self._publish_run(connection, run_id, recovering=True)

    @override
    async def publish_sync(self, run_id: UUID) -> EmployeeSyncCounts:
        counts = EmployeeSyncCounts(0, 0, 0)
        with anyio.CancelScope(shield=True):
            async with graph_publication_connection(self._pool) as connection:
                await self.recover_publications(connection, run_id)
                counts = await self._publish_run(connection, run_id, recovering=False)
        return counts

    @override
    async def discard_sync(
        self,
        run_id: UUID,
        *,
        interrupted: bool = False,
        failure_code: str = "employee.sync_failed",
        summary: EmployeeSyncFailureSummary | None = None,
    ) -> None:
        with anyio.CancelScope(shield=True):
            await super().discard_sync(
                run_id,
                interrupted=interrupted,
                failure_code=failure_code,
                summary=summary,
            )
            async with employee_transaction(self._pool) as (_, cursor):
                _ = await cursor.execute(
                    """DELETE FROM employee_sync_staging WHERE run_id = %s
                       AND NOT EXISTS (SELECT 1 FROM operation_runs WHERE id = %s AND kind = 'employee.sync' AND publish_requested)
                       AND EXISTS (SELECT 1 FROM operation_runs WHERE id = %s AND kind = 'employee.sync')""",
                    (run_id, run_id, run_id),
                )

    @override
    async def interrupt_employee_sync_runs(self) -> None:
        with anyio.CancelScope(shield=True):
            async with graph_publication_connection(self._pool) as connection:
                await self.recover_publications(connection)
            await super().interrupt_employee_sync_runs()

    async def delete_all_employee_data(self) -> bool:
        with anyio.CancelScope(shield=True):
            async with graph_publication_connection(self._pool) as connection:
                await self.recover_publications(connection)
                async with connection.transaction():
                    _ = await connection.execute(
                        "SELECT pg_advisory_xact_lock(%s)", (EMPLOYEE_RESET_LOCK,)
                    )
                    cursor = await connection.execute(
                        "SELECT EXISTS (SELECT 1 FROM operation_runs WHERE kind = 'employee.sync' AND status = 'running')"
                    )
                    if await cursor.fetchone() != (False,):
                        return False
                    protected = await self._protected_fact_ids(connection)
                    await self._graph.delete_employees(protected)
                    _ = await connection.execute(
                        "DELETE FROM graph_provenance WHERE source_type = 'microsoft_graph'"
                    )
                    _ = await connection.execute(
                        "DELETE FROM operation_runs WHERE kind = 'employee.sync'"
                    )
        return True
