import logging
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from time import perf_counter
from uuid import UUID

from domain.exceptions.employee_sync_errors import (
    EmployeeSourceUnavailable,
    EmployeeStoreUnavailable,
    InvalidLimit,
    NoEmployeesFound,
)
from domain.models.employee import Employee, EmployeeSyncFailureSummary
from domain.ports.async_operations import AsyncOperations
from domain.ports.employees.source import (
    EmployeeSource,
    EmployeeStreamItem,
    EmployeeSyncActivity,
    EmployeeSyncPhase,
)
from domain.ports.employees.store import (
    EmployeeSyncCounts,
    EmployeeWriteOutcome,
    EmployeeWriter,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EmployeeSyncRequest:
    """Configure an optional positive maximum for an employee synchronization."""

    limit_count: int | None = None


@dataclass(frozen=True)
class EmployeeSyncProgress:
    """Report accumulated write counts after staging an employee."""

    total_count: int
    available_count: int
    created_count: int
    updated_count: int
    unchanged_count: int
    operation_id: UUID

    @property
    def processed_count(self) -> int:
        """Return the number of records staged so far."""
        return self.created_count + self.updated_count + self.unchanged_count


@dataclass(frozen=True)
class EmployeeSyncStarted:
    """Identify the employee sync run before record progress is emitted."""

    operation_id: UUID


@dataclass(frozen=True)
class EmployeeSyncResult:
    """Report published counts after an employee sync completes."""

    total_count: int | None
    available_count: int
    created_count: int
    updated_count: int
    unchanged_count: int
    operation_id: UUID

    @property
    def processed_count(self) -> int:
        """Return the total number of records in the final counts."""
        return self.created_count + self.updated_count + self.unchanged_count


async def _stream_employee_source(
    runtime: AsyncOperations, source: EmployeeSource, limit: int | None
) -> AsyncGenerator[EmployeeStreamItem | EmployeeSyncActivity]:
    updates = source.stream_employees(limit)
    is_staging = False
    try:
        async for item in updates:
            if isinstance(item, EmployeeSyncActivity):
                is_staging = False
            elif not is_staging:
                is_staging = True
                yield EmployeeSyncActivity(EmployeeSyncPhase.STAGING)
            yield item
    except Exception as exc:
        raise EmployeeSourceUnavailable("Employee source is unavailable") from exc
    finally:
        close = getattr(updates, "aclose", None)
        if close is not None:
            with runtime.shield():
                await close()


async def _write_employee(
    store: EmployeeWriter, run_id: UUID, employee: Employee
) -> EmployeeWriteOutcome:
    try:
        return await store.stage_employee(run_id, employee)
    except Exception as exc:
        raise EmployeeStoreUnavailable() from exc


async def _begin_sync(
    runtime: AsyncOperations, store: EmployeeWriter, principal_id: str
) -> UUID:
    run_id: UUID | None = None
    with runtime.shield():
        try:
            run_id = await store.begin_sync(principal_id)
        except Exception as exc:
            raise EmployeeStoreUnavailable() from exc
    if run_id is None:
        raise RuntimeError("Employee sync run was not created")
    return run_id


async def _publish_sync(store: EmployeeWriter, run_id: UUID) -> EmployeeSyncCounts:
    try:
        return await store.publish_sync(run_id)
    except Exception as exc:
        raise EmployeeStoreUnavailable() from exc


async def _discard_sync(
    store: EmployeeWriter,
    run_id: UUID,
    *,
    interrupted: bool = False,
    failure_code: str = "employee.sync_failed",
    summary: EmployeeSyncFailureSummary | None = None,
) -> None:
    try:
        await store.discard_sync(
            run_id,
            interrupted=interrupted,
            failure_code=failure_code,
            summary=summary,
        )
    except Exception as exc:
        raise EmployeeStoreUnavailable() from exc


async def sync_employees(
    runtime: AsyncOperations,
    req: EmployeeSyncRequest,
    source: EmployeeSource,
    store: EmployeeWriter,
    principal_id: str,
) -> AsyncGenerator[
    EmployeeSyncStarted
    | EmployeeSyncActivity
    | EmployeeSyncProgress
    | EmployeeSyncResult
]:
    """Stream a staged employee sync and publish it only after records are read.

    Args:
        req: Optional positive maximum number of employees to synchronize; ``None``
            means the source is not limited by this request.
        source: Source that streams employee profiles.
        store: Writer that stages, publishes, or discards the run.
        principal_id: Principal to associate with the run.

    Yields:
        A started event, activity updates, progress after each employee, and the published result.

    Raises:
        InvalidLimit: If a supplied limit is not positive.
        NoEmployeesFound: If the source yields no employee records.
        EmployeeSourceUnavailable: If reading the source fails.
        EmployeeStoreUnavailable: If a store operation fails.
    """
    if req.limit_count is not None and req.limit_count <= 0:
        raise InvalidLimit("Employee sync limit must be positive")

    sync_started_at = perf_counter()
    run_id = await _begin_sync(runtime, store, principal_id)
    created = 0
    updated = 0
    unchanged = 0

    total: int | None = None
    available = 0
    published = False
    interrupted = False
    failure_code = "employee.sync_failed"
    failure_reason = "Employee sync failed"
    source_wait_seconds = 0.0
    staging_seconds = 0.0
    updates = _stream_employee_source(runtime, source, req.limit_count)

    try:
        yield EmployeeSyncStarted(run_id)
        source_wait_started_at = perf_counter()
        async for item in updates:
            source_wait_seconds += perf_counter() - source_wait_started_at
            if isinstance(item, EmployeeSyncActivity):
                yield item
                source_wait_started_at = perf_counter()
                continue
            staging_started_at = perf_counter()
            total = item.total
            available = item.available
            match await _write_employee(store, run_id, item.employee):
                case EmployeeWriteOutcome.CREATED:
                    created += 1
                case EmployeeWriteOutcome.UPDATED:
                    updated += 1
                case EmployeeWriteOutcome.UNCHANGED:
                    unchanged += 1
            staging_seconds += perf_counter() - staging_started_at
            yield EmployeeSyncProgress(
                total_count=item.total,
                available_count=item.available,
                created_count=created,
                updated_count=updated,
                unchanged_count=unchanged,
                operation_id=run_id,
            )
            source_wait_started_at = perf_counter()
        source_wait_seconds += perf_counter() - source_wait_started_at

        if created + updated + unchanged == 0:
            raise NoEmployeesFound("Employee sync found no employees")

        yield EmployeeSyncActivity(EmployeeSyncPhase.PUBLISHING)
        publication_started_at = perf_counter()
        counts = await _publish_sync(store, run_id)
        published = True
        sync_finished_at = perf_counter()
        logger.info(
            "Employee sync completed operation_id=%s staged_count=%d "
            "elapsed_seconds=%.3f source_wait_seconds=%.3f staging_seconds=%.3f "
            "publication_seconds=%.3f",
            run_id,
            created + updated + unchanged,
            sync_finished_at - sync_started_at,
            source_wait_seconds,
            staging_seconds,
            sync_finished_at - publication_started_at,
        )
        yield EmployeeSyncResult(
            total,
            available,
            counts.created,
            counts.updated,
            counts.unchanged,
            run_id,
        )
    except BaseException as exc:
        interrupted = isinstance(exc, GeneratorExit) or runtime.is_cancelled(exc)
        if interrupted:
            failure_code = "request_interrupted"
            failure_reason = "Employee sync was interrupted"
        elif isinstance(exc, NoEmployeesFound):
            failure_code = "employee.no_employees"
            failure_reason = "No employees were found"
        elif isinstance(exc, EmployeeSourceUnavailable):
            failure_code = "employee.source_unavailable"
            failure_reason = "Employee source is unavailable"
        elif isinstance(exc, EmployeeStoreUnavailable):
            failure_code = "employee.store_unavailable"
            failure_reason = str(exc)
        raise
    finally:
        with runtime.shield():
            try:
                await updates.aclose()
            finally:
                if not published:
                    await _discard_sync(
                        store,
                        run_id,
                        interrupted=interrupted,
                        failure_code=failure_code,
                        summary=EmployeeSyncFailureSummary(
                            processed_count=created + updated + unchanged,
                            total_count=total,
                            available_count=available,
                            created_count=created,
                            updated_count=updated,
                            unchanged_count=unchanged,
                            published=False,
                            reason=failure_reason,
                        ),
                    )
