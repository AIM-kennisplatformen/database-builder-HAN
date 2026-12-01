"""Coordinate PostgreSQL sync runs and atomic TypeDB employee publication."""

from json import dumps
from typing import override
from uuid import UUID

import anyio
from psycopg_pool import AsyncConnectionPool

from domain.models.employee import (
    Employee,
    EmployeeSyncFailureSummary,
    EmployeeSyncSuccessSummary,
)
from domain.ports.employees.employee_store import (
    EmployeeSyncCounts,
    EmployeeWriteOutcome,
    EmployeeWriter,
)
from infrastructure.postgres.employee_writer import (
    EMPLOYEE_RESET_LOCK,
    EmployeeSyncRunStorePostgres,
    employee_transaction,
)
from infrastructure.postgres.json_serialization import record_to_json
from infrastructure.typedb.knowledge_graph import KnowledgeGraphTypeDb


class EmployeeWriterTypeDb(EmployeeSyncRunStorePostgres, EmployeeWriter):
    """Retain run metadata in PostgreSQL while publishing employee data in TypeDB."""

    def __init__(self, pool: AsyncConnectionPool, graph: KnowledgeGraphTypeDb) -> None:
        super().__init__(pool)
        self._graph: KnowledgeGraphTypeDb = graph
        self._employees_by_run: dict[UUID, dict[str, Employee]] = {}

    @override
    async def stage_employee(
        self, run_id: UUID, employee: Employee
    ) -> EmployeeWriteOutcome:
        async with employee_transaction(self._pool) as (_, cursor):
            _ = await cursor.execute(
                "SELECT status FROM employee_sync_runs WHERE id = %s FOR UPDATE",
                (run_id,),
            )
            if await cursor.fetchone() != ("running",):
                raise RuntimeError("Employee sync run is not active")
            employee = Employee(
                id=employee.id,
                display_name=employee.display_name,
                given_name=employee.given_name,
                surname=employee.surname,
                mail=employee.mail,
                employment_details=employee.employment_details,
                self_reported_details=employee.self_reported_details,
                account_enabled=True,
            )
            self._employees_by_run.setdefault(run_id, {})[employee.id] = employee
            return await self._graph.employee_write_outcome(employee)

    @override
    async def publish_sync(self, run_id: UUID) -> EmployeeSyncCounts:
        counts = EmployeeSyncCounts(0, 0, 0)
        with anyio.CancelScope(shield=True):
            async with employee_transaction(self._pool) as (_, cursor):
                _ = await cursor.execute(
                    "SELECT status FROM employee_sync_runs WHERE id = %s FOR UPDATE",
                    (run_id,),
                )
                if await cursor.fetchone() != ("running",):
                    raise RuntimeError("Employee sync run is not active")
                _ = await cursor.execute(
                    "SELECT pg_advisory_xact_lock(7368369943385156101)"
                )
                employees = list(self._employees_by_run.get(run_id, {}).values())
                counts = await self._graph.publish_employees(employees)
                _ = await cursor.execute(
                    "UPDATE employee_sync_runs SET status = 'complete', finished_at = now() WHERE id = %s",
                    (run_id,),
                )
                _ = await cursor.execute(
                    """UPDATE operation_runs SET status = 'complete', finished_at = now(),
                       summary = %s::jsonb, failure_code = NULL WHERE id = %s""",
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
            _ = self._employees_by_run.pop(run_id, None)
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
            _ = self._employees_by_run.pop(run_id, None)
            await super().discard_sync(
                run_id,
                interrupted=interrupted,
                failure_code=failure_code,
                summary=summary,
            )

    async def delete_all_employee_data(self) -> bool:
        with anyio.CancelScope(shield=True):
            async with employee_transaction(self._pool) as (_, cursor):
                _ = await cursor.execute(
                    "SELECT pg_advisory_xact_lock(%s)", (EMPLOYEE_RESET_LOCK,)
                )
                _ = await cursor.execute(
                    "SELECT EXISTS (SELECT 1 FROM operation_runs WHERE kind = 'employee.sync' AND status = 'running') OR EXISTS (SELECT 1 FROM employee_sync_runs WHERE status = 'running')"
                )
                if await cursor.fetchone() != (False,):
                    return False
                await self._graph.delete_employees()
                _ = await cursor.execute("DELETE FROM employee_sync_runs")
                _ = await cursor.execute(
                    "DELETE FROM operation_runs WHERE kind = 'employee.sync'"
                )
        return True
