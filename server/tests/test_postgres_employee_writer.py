import asyncio
from typing import cast
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from psycopg_pool import AsyncConnectionPool

from domain.ports.employees.employee_store import EmployeeSyncCounts
from infrastructure.postgres.employee_writer import EmployeeWriterPostgres


def test_published_employee_summary_serializes_count_field_names() -> None:
    cursor = MagicMock()
    cursor.execute = AsyncMock()
    cursor.fetchone = AsyncMock(return_value=("running",))
    cursor.fetchall = AsyncMock(return_value=[])

    connection = MagicMock()
    connection.cursor.return_value.__aenter__.return_value = cursor
    connection.transaction.return_value.__aenter__.return_value = None
    pool = MagicMock()
    pool.connection.return_value.__aenter__.return_value = connection
    run_id = uuid4()

    counts = asyncio.run(
        EmployeeWriterPostgres(cast(AsyncConnectionPool, pool)).publish_sync(run_id)
    )

    assert counts == EmployeeSyncCounts(0, 0, 0)
    summary_update = cursor.execute.await_args_list[-1]
    assert summary_update.args[1][0] == (
        '{"created_count": 0, "updated_count": 0, "unchanged_count": 0}'
    )
