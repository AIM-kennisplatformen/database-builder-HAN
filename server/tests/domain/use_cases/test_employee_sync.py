from collections.abc import AsyncIterator
from contextlib import aclosing
from unittest.mock import call, create_autospec
from uuid import UUID, uuid4

import anyio
import pytest

from domain.exceptions.employee_sync_errors import (
    EmployeeSourceUnavailable,
    EmployeeStoreUnavailable,
    InvalidLimit,
    NoEmployeesFound,
)
from domain.models.employee import Employee, EmployeeSyncFailureSummary
from domain.ports.employees.employee_source import (
    EmployeeSource,
    EmployeeStreamItem,
)
from domain.ports.employees.employee_store import (
    EmployeeSyncCounts,
    EmployeeWriteOutcome,
    EmployeeWriter,
)
from domain.use_cases.employee_sync import (
    EmployeeSyncProgress,
    EmployeeSyncRequest,
    EmployeeSyncResult,
    EmployeeSyncStarted,
    sync_employees,
)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("limit", "total_count", "expected_counts"),
    [
        (None, 3, EmployeeSyncCounts(1, 1, 1)),
        (1, 1, EmployeeSyncCounts(1, 0, 0)),
        (2, 2, EmployeeSyncCounts(1, 1, 0)),
    ],
)
async def test_employee_sync_publishes_records(
    limit: int | None,
    total_count: int,
    expected_counts: EmployeeSyncCounts,
) -> None:
    principal_id = "operator"
    run_id = uuid4()

    employees = [Employee("created"), Employee("updated"), Employee("unchanged")]
    selected_employees = employees[:total_count]
    available_count = len(employees)

    expected_progress = [
        EmployeeSyncProgress(total_count, available_count, 1, 0, 0, run_id),
        EmployeeSyncProgress(total_count, available_count, 1, 1, 0, run_id),
        EmployeeSyncProgress(total_count, available_count, 1, 1, 1, run_id),
    ]

    async def stream_employees() -> AsyncIterator[EmployeeStreamItem]:
        for employee in selected_employees:
            yield EmployeeStreamItem(
                employee, total=total_count, available=available_count
            )

    source = create_autospec(EmployeeSource, instance=True, spec_set=True)
    source.stream_employees.return_value = stream_employees()

    writer = create_autospec(EmployeeWriter, instance=True, spec_set=True)
    writer.begin_sync.return_value = run_id
    writer.stage_employee.side_effect = [
        EmployeeWriteOutcome.CREATED,
        EmployeeWriteOutcome.UPDATED,
        EmployeeWriteOutcome.UNCHANGED,
    ][:total_count]
    writer.publish_sync.return_value = expected_counts

    async with aclosing(
        sync_employees(
            EmployeeSyncRequest(limit_count=limit),
            source,
            writer,
            principal_id,
        )
    ) as stream:
        events = [event async for event in stream]

    assert events == [
        EmployeeSyncStarted(run_id),
        *expected_progress[:total_count],
        EmployeeSyncResult(
            total_count,
            available_count,
            expected_counts.created,
            expected_counts.updated,
            expected_counts.unchanged,
            run_id,
        ),
    ]

    source.stream_employees.assert_called_once_with(limit)

    assert writer.mock_calls == [
        call.begin_sync(principal_id),
        *(call.stage_employee(run_id, employee) for employee in selected_employees),
        call.publish_sync(run_id),
    ]


@pytest.mark.anyio
@pytest.mark.parametrize("limit", [0, -1])
async def test_employee_sync_rejects_invalid_limit(limit: int) -> None:
    principal_id = "operator"

    source = create_autospec(EmployeeSource, instance=True, spec_set=True)
    writer = create_autospec(EmployeeWriter, instance=True, spec_set=True)

    async with aclosing(
        sync_employees(
            EmployeeSyncRequest(limit),
            source,
            writer,
            principal_id,
        )
    ) as events:
        with pytest.raises(InvalidLimit):
            await anext(events)

        assert source.mock_calls == []
        assert writer.mock_calls == []


@pytest.mark.anyio
async def test_employee_sync_discards_run_when_source_empty() -> None:
    principal_id = "operator"
    run_id = uuid4()

    employees: list[EmployeeStreamItem] = []

    async def stream_employees() -> AsyncIterator[EmployeeStreamItem]:
        for employee in employees:
            yield employee

    source = create_autospec(EmployeeSource, instance=True, spec_set=True)
    source.stream_employees.return_value = stream_employees()

    writer = create_autospec(EmployeeWriter, instance=True, spec_set=True)
    writer.begin_sync.return_value = run_id

    events = sync_employees(
        EmployeeSyncRequest(),
        source,
        writer,
        principal_id,
    )

    assert await anext(events) == EmployeeSyncStarted(run_id)

    with pytest.raises(NoEmployeesFound):
        await anext(events)

    source.stream_employees.assert_called_once_with(None)

    assert writer.mock_calls == [
        call.begin_sync(principal_id),
        call.discard_sync(
            run_id,
            interrupted=False,
            failure_code="employee.no_employees",
            summary=EmployeeSyncFailureSummary(
                processed_count=0,
                total_count=None,
                available_count=0,
                created_count=0,
                updated_count=0,
                unchanged_count=0,
                published=False,
                reason="No employees were found",
            ),
        ),
    ]


@pytest.mark.anyio
async def test_employee_sync_discards_run_when_source_fails() -> None:
    run_id = uuid4()
    employee = Employee("first")

    async def stream_employees() -> AsyncIterator[EmployeeStreamItem]:
        yield EmployeeStreamItem(employee, total=2, available=2)
        raise RuntimeError("source failed")

    source = create_autospec(EmployeeSource, instance=True, spec_set=True)
    source.stream_employees.return_value = stream_employees()

    writer = create_autospec(EmployeeWriter, instance=True, spec_set=True)
    writer.begin_sync.return_value = run_id
    writer.stage_employee.return_value = EmployeeWriteOutcome.CREATED

    async with aclosing(
        sync_employees(EmployeeSyncRequest(), source, writer, "operator")
    ) as events:
        assert await anext(events) == EmployeeSyncStarted(run_id)
        assert await anext(events) == EmployeeSyncProgress(
            total_count=2,
            available_count=2,
            created_count=1,
            updated_count=0,
            unchanged_count=0,
            operation_id=run_id,
        )
        with pytest.raises(EmployeeSourceUnavailable):
            await anext(events)

        assert writer.mock_calls == [
            call.begin_sync("operator"),
            call.stage_employee(run_id, employee),
            call.discard_sync(
                run_id,
                interrupted=False,
                failure_code="employee.source_unavailable",
                summary=EmployeeSyncFailureSummary(
                    processed_count=1,
                    total_count=2,
                    available_count=2,
                    created_count=1,
                    updated_count=0,
                    unchanged_count=0,
                    published=False,
                    reason="Employee source is unavailable",
                ),
            ),
        ]

        writer.discard_sync.assert_awaited_once()


@pytest.mark.anyio
async def test_employee_sync_discards_run_when_staging_fails() -> None:
    run_id = uuid4()
    employees = [Employee("first"), Employee("second")]
    source_closed = False

    async def stream_employees() -> AsyncIterator[EmployeeStreamItem]:
        nonlocal source_closed
        try:
            for employee in employees:
                yield EmployeeStreamItem(employee, total=2, available=2)
        finally:
            source_closed = True

    source = create_autospec(EmployeeSource, instance=True, spec_set=True)
    source.stream_employees.return_value = stream_employees()

    writer = create_autospec(EmployeeWriter, instance=True, spec_set=True)
    writer.begin_sync.return_value = run_id
    writer.stage_employee.side_effect = [
        EmployeeWriteOutcome.CREATED,
        RuntimeError("store failed"),
    ]

    async with aclosing(
        sync_employees(EmployeeSyncRequest(), source, writer, "operator")
    ) as events:
        assert await anext(events) == EmployeeSyncStarted(run_id)
        assert await anext(events) == EmployeeSyncProgress(
            total_count=2,
            available_count=2,
            created_count=1,
            updated_count=0,
            unchanged_count=0,
            operation_id=run_id,
        )
        with pytest.raises(EmployeeStoreUnavailable):
            await anext(events)

        assert source_closed
        assert writer.mock_calls == [
            call.begin_sync("operator"),
            call.stage_employee(run_id, employees[0]),
            call.stage_employee(run_id, employees[1]),
            call.discard_sync(
                run_id,
                interrupted=False,
                failure_code="employee.store_unavailable",
                summary=EmployeeSyncFailureSummary(
                    processed_count=1,
                    total_count=2,
                    available_count=2,
                    created_count=1,
                    updated_count=0,
                    unchanged_count=0,
                    published=False,
                    reason="Employee store is unavailable",
                ),
            ),
        ]

        writer.discard_sync.assert_awaited_once()


@pytest.mark.anyio
async def test_employee_sync_discards_run_when_publish_fails() -> None:
    run_id = uuid4()
    employee = Employee("first")

    async def stream_employees() -> AsyncIterator[EmployeeStreamItem]:
        yield EmployeeStreamItem(employee, total=1, available=1)

    source = create_autospec(EmployeeSource, instance=True, spec_set=True)
    source.stream_employees.return_value = stream_employees()

    writer = create_autospec(EmployeeWriter, instance=True, spec_set=True)
    writer.begin_sync.return_value = run_id
    writer.stage_employee.return_value = EmployeeWriteOutcome.CREATED
    writer.publish_sync.side_effect = RuntimeError("store failed")

    async with aclosing(
        sync_employees(EmployeeSyncRequest(), source, writer, "operator")
    ) as events:
        assert await anext(events) == EmployeeSyncStarted(run_id)
        assert await anext(events) == EmployeeSyncProgress(
            total_count=1,
            available_count=1,
            created_count=1,
            updated_count=0,
            unchanged_count=0,
            operation_id=run_id,
        )
        with pytest.raises(EmployeeStoreUnavailable):
            await anext(events)

        assert writer.mock_calls == [
            call.begin_sync("operator"),
            call.stage_employee(run_id, employee),
            call.publish_sync(run_id),
            call.discard_sync(
                run_id,
                interrupted=False,
                failure_code="employee.store_unavailable",
                summary=EmployeeSyncFailureSummary(
                    processed_count=1,
                    total_count=1,
                    available_count=1,
                    created_count=1,
                    updated_count=0,
                    unchanged_count=0,
                    published=False,
                    reason="Employee store is unavailable",
                ),
            ),
        ]

        writer.discard_sync.assert_awaited_once()


@pytest.mark.anyio
async def test_employee_sync_discards_run_when_generator_closed() -> None:
    run_id = uuid4()
    employee = Employee("first")
    source_closed = False

    async def stream_employees() -> AsyncIterator[EmployeeStreamItem]:
        nonlocal source_closed
        try:
            yield EmployeeStreamItem(employee, total=2, available=2)
        finally:
            source_closed = True

    source = create_autospec(EmployeeSource, instance=True, spec_set=True)
    source.stream_employees.return_value = stream_employees()

    writer = create_autospec(EmployeeWriter, instance=True, spec_set=True)
    writer.begin_sync.return_value = run_id
    writer.stage_employee.return_value = EmployeeWriteOutcome.CREATED

    async with aclosing(
        sync_employees(EmployeeSyncRequest(), source, writer, "operator")
    ) as events:
        assert await anext(events) == EmployeeSyncStarted(run_id)
        assert await anext(events) == EmployeeSyncProgress(
            total_count=2,
            available_count=2,
            created_count=1,
            updated_count=0,
            unchanged_count=0,
            operation_id=run_id,
        )

        await events.aclose()

        assert source_closed
        assert writer.mock_calls == [
            call.begin_sync("operator"),
            call.stage_employee(run_id, employee),
            call.discard_sync(
                run_id,
                interrupted=True,
                failure_code="request_interrupted",
                summary=EmployeeSyncFailureSummary(
                    processed_count=1,
                    total_count=2,
                    available_count=2,
                    created_count=1,
                    updated_count=0,
                    unchanged_count=0,
                    published=False,
                    reason="Employee sync was interrupted",
                ),
            ),
        ]


@pytest.mark.anyio
async def test_employee_sync_discards_run_when_cancelled() -> None:
    principal_id = "operator"
    run_id = uuid4()
    employee = Employee("first")

    source_waiting = anyio.Event()
    source_closed = anyio.Event()
    discard_completed = anyio.Event()

    async def stream_employees() -> AsyncIterator[EmployeeStreamItem]:
        try:
            yield EmployeeStreamItem(employee, total=2, available=2)

            source_waiting.set()
            await anyio.sleep_forever()
        finally:
            source_closed.set()

    async def discard_sync(
        run_id: UUID,
        *,
        interrupted: bool = False,
        failure_code: str = "employee.sync_failed",
        summary: EmployeeSyncFailureSummary | None = None,
    ) -> None:
        _ = (run_id, interrupted, failure_code, summary)
        await anyio.lowlevel.checkpoint()
        discard_completed.set()

    source = create_autospec(EmployeeSource, instance=True, spec_set=True)
    source.stream_employees.return_value = stream_employees()

    writer = create_autospec(EmployeeWriter, instance=True, spec_set=True)
    writer.begin_sync.return_value = run_id
    writer.stage_employee.return_value = EmployeeWriteOutcome.CREATED
    writer.discard_sync.side_effect = discard_sync

    async def consume_events() -> None:
        async with aclosing(
            sync_employees(
                EmployeeSyncRequest(),
                source,
                writer,
                principal_id,
            )
        ) as events:
            assert await anext(events) == EmployeeSyncStarted(run_id)

            assert await anext(events) == EmployeeSyncProgress(
                total_count=2,
                available_count=2,
                created_count=1,
                updated_count=0,
                unchanged_count=0,
                operation_id=run_id,
            )

            with pytest.raises(anyio.get_cancelled_exc_class()):
                await anext(events)

    with anyio.fail_after(5):
        async with anyio.create_task_group() as task_group:
            task_group.start_soon(consume_events)

            await source_waiting.wait()

            task_group.cancel_scope.cancel()

    assert source_closed.is_set()
    assert discard_completed.is_set()

    assert writer.mock_calls == [
        call.begin_sync(principal_id),
        call.stage_employee(run_id, employee),
        call.discard_sync(
            run_id,
            interrupted=True,
            failure_code="request_interrupted",
            summary=EmployeeSyncFailureSummary(
                processed_count=1,
                total_count=2,
                available_count=2,
                created_count=1,
                updated_count=0,
                unchanged_count=0,
                published=False,
                reason="Employee sync was interrupted",
            ),
        ),
    ]
