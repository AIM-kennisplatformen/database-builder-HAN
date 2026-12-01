"""Persist employee synchronization orchestration in PostgreSQL."""

from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from json import dumps
from uuid import UUID, uuid4

import anyio
from psycopg import AsyncConnection, AsyncCursor
from psycopg_pool import AsyncConnectionPool

from domain.models.employee import EmployeeSyncDomainIds, EmployeeSyncFailureSummary
from infrastructure.postgres.json_serialization import record_to_json

EMPLOYEE_RESET_LOCK = 7368369943385156102


@asynccontextmanager
async def employee_transaction(
    pool: AsyncConnectionPool,
) -> AsyncGenerator[tuple[AsyncConnection, AsyncCursor]]:
    """Keep SQL cancellable and shield cursor/transaction/pool teardown."""
    stack = AsyncExitStack()
    try:
        connection = await stack.enter_async_context(pool.connection())
        _ = await stack.enter_async_context(connection.transaction())
        cursor = await stack.enter_async_context(connection.cursor())
    except BaseException as exc:
        with anyio.CancelScope(shield=True):
            _ = await stack.__aexit__(type(exc), exc, exc.__traceback__)
        raise

    try:
        yield connection, cursor
        await anyio.lowlevel.checkpoint()
    except BaseException as exc:
        with anyio.CancelScope(shield=True):
            _ = await stack.__aexit__(type(exc), exc, exc.__traceback__)
        raise
    else:
        with anyio.CancelScope(shield=True):
            _ = await stack.__aexit__(None, None, None)


class EmployeeSyncRunStorePostgres:
    """Own run metadata independently from the graph publication."""

    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool: AsyncConnectionPool = pool

    async def begin_sync(self, principal_id: str) -> UUID:
        run_id = uuid4()
        async with employee_transaction(self._pool) as (connection, _):
            _ = await connection.execute(
                "SELECT pg_advisory_xact_lock(%s)", (EMPLOYEE_RESET_LOCK,)
            )
            _ = await connection.execute(
                """INSERT INTO operation_runs
                   (id, principal_id, kind, status, domain_ids)
                   VALUES (%s, %s, 'employee.sync', 'running', %s::jsonb)""",
                (
                    run_id,
                    principal_id,
                    dumps(record_to_json(EmployeeSyncDomainIds(str(run_id)))),
                ),
            )
            _ = await connection.execute(
                "INSERT INTO employee_sync_runs (id, status) VALUES (%s, 'running')",
                (run_id,),
            )
        return run_id

    async def discard_sync(
        self,
        run_id: UUID,
        *,
        interrupted: bool = False,
        failure_code: str = "employee.sync_failed",
        summary: EmployeeSyncFailureSummary | None = None,
    ) -> None:
        status = "interrupted" if interrupted else "failed"
        code = "request_interrupted" if interrupted else failure_code
        with anyio.CancelScope(shield=True):
            async with employee_transaction(self._pool) as (_, cursor):
                _ = await cursor.execute(
                    """UPDATE operation_runs SET status = %s, finished_at = now(),
                       failure_code = %s, summary = COALESCE(%s::jsonb, summary)
                       WHERE id = %s AND status = 'running'""",
                    (
                        status,
                        code,
                        dumps(record_to_json(summary)) if summary is not None else None,
                        run_id,
                    ),
                )
                _ = await cursor.execute(
                    """UPDATE employee_sync_runs
                       SET status = %s, finished_at = now()
                       WHERE id = %s AND status = 'running'""",
                    (status, run_id),
                )

    async def interrupt_employee_sync_runs(self) -> None:
        """Mark unfinished run coordination as interrupted after a process restart."""
        async with employee_transaction(self._pool) as (_, cursor):
            _ = await cursor.execute(
                """UPDATE employee_sync_runs SET status = 'interrupted',
                   finished_at = now() WHERE status = 'running'"""
            )
            _ = await cursor.execute(
                """UPDATE operation_runs SET status = 'interrupted', finished_at = now(),
                   failure_code = 'process_interrupted'
                   WHERE kind = 'employee.sync' AND status = 'running'"""
            )
