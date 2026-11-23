from collections.abc import AsyncGenerator
from enum import StrEnum
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, HTTPException
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field

from api.errors import (
    PublicError,
    build_internal_error,
    log_api_failure,
    log_missing_outcome,
)
from api.progress import ProgressEventLimiter
from api.stream import StreamEvent, StreamEventKind, StreamLifecycle
from config import config
from dependencies import (
    get_current_graph_user_id,
    get_employee_data_deleter,
    get_employee_source,
    get_employee_store,
    require_employee_delete_enabled,
)
from domain.exceptions.employee_sync_errors import (
    EmployeeSourceUnavailable,
    EmployeeStoreUnavailable,
    InvalidLimit,
    NoEmployeesFound,
)
from domain.ports.employees.employee_source import EmployeeSource
from domain.ports.employees.employee_store import EmployeeDataDeleter, EmployeeWriter
from domain.use_cases.employee_sync import (
    EmployeeSyncProgress,
    EmployeeSyncRequest,
    EmployeeSyncResult,
    EmployeeSyncStarted,
    sync_employees,
)

router = APIRouter()

EMPLOYEE_SYNC_OPERATION = "employee.sync"


class DeleteEmployeeDataResponse(BaseModel):
    deleted: bool


@router.delete(
    "/sync",
    summary="Delete all synced employee data",
    responses={
        409: {"description": "Conflict: employee sync is active or overrides exist"}
    },
    include_in_schema=config.delete_endpoints.employee,
)
async def delete_employee_data(
    _delete_enabled: Annotated[None, Depends(require_employee_delete_enabled)],
    _principal_id: Annotated[str, Depends(get_current_graph_user_id)],
    store: Annotated[EmployeeDataDeleter, Depends(get_employee_data_deleter)],
) -> DeleteEmployeeDataResponse:
    if not await store.delete_all_employee_data():
        raise HTTPException(
            status_code=409,
            detail="Employee data cannot be reset while a sync is active or overrides exist",
        )
    return DeleteEmployeeDataResponse(deleted=True)


class EmployeesSyncRequestBody(BaseModel):
    limit_count: int | None = Field(default=None, gt=0)


class EmployeesSyncProgressStatus(StrEnum):
    PROGRESS = "progress"
    COMPLETE = "complete"
    ERROR = "error"


class EmployeesSyncProgressEvent(BaseModel):
    """Counts are provisional in progress events and committed in complete events."""

    status: EmployeesSyncProgressStatus
    processed_count: int = Field(description="Number of employees staged so far.")
    total_count: int | None = None
    available_count: int
    created_count: int
    updated_count: int
    unchanged_count: int
    operation_id: str | None = None


class EmployeesSyncStartedEvent(BaseModel):
    status: str = "running"
    operation_id: str


class EmployeeFailureContext(BaseModel):
    operation: str
    operation_id: str | None


class EmployeeFailureProgress(BaseModel):
    processed_count: int
    total_count: int | None
    available_count: int
    created_count: int
    updated_count: int
    unchanged_count: int


class EmployeesSyncFailureEvent(BaseModel):
    status: EmployeesSyncProgressStatus
    operation_id: str | None
    error: PublicError
    context: EmployeeFailureContext
    progress: EmployeeFailureProgress


class EmployeeErrorMapper:
    @staticmethod
    def describe(exc: Exception) -> PublicError:
        if isinstance(exc, InvalidLimit):
            return PublicError(
                code="employee.invalid_limit", http_status=422, detail=str(exc)
            )
        if isinstance(exc, NoEmployeesFound):
            return PublicError(
                code="employee.no_employees",
                http_status=404,
                detail="No employees were found",
            )
        if isinstance(exc, EmployeeSourceUnavailable):
            return PublicError(
                code="employee.source_unavailable",
                http_status=501,
                detail="Employee source is unavailable",
            )
        if isinstance(exc, EmployeeStoreUnavailable):
            return PublicError(
                code="employee.store_unavailable",
                http_status=503,
                detail="Employee store is unavailable",
            )
        return build_internal_error()


def _build_event(
    update: EmployeeSyncStarted | EmployeeSyncProgress | EmployeeSyncResult,
) -> StreamEvent:
    if isinstance(update, EmployeeSyncStarted):
        return StreamEvent(
            "started",
            EmployeesSyncStartedEvent(operation_id=str(update.operation_id)),
            StreamEventKind.NON_TERMINAL,
        )
    if isinstance(update, EmployeeSyncResult):
        status = EmployeesSyncProgressStatus.COMPLETE
        kind = StreamEventKind.COMPLETE
    else:
        status = EmployeesSyncProgressStatus.PROGRESS
        kind = StreamEventKind.PROGRESS

    event = EmployeesSyncProgressEvent(
        status=status,
        processed_count=update.processed_count,
        total_count=update.total_count,
        available_count=update.available_count,
        created_count=update.created_count,
        updated_count=update.updated_count,
        unchanged_count=update.unchanged_count,
        operation_id=str(update.operation_id),
    )
    return StreamEvent(
        event.status.value,
        event,
        kind,
    )


def _build_failure_event(
    public_error: PublicError,
    progress: EmployeeSyncProgress | None,
    operation_id: str | None,
) -> StreamEvent:
    return StreamEvent(
        EmployeesSyncProgressStatus.ERROR.value,
        EmployeesSyncFailureEvent(
            status=EmployeesSyncProgressStatus.ERROR,
            operation_id=operation_id,
            error=public_error,
            context=EmployeeFailureContext(
                operation=EMPLOYEE_SYNC_OPERATION,
                operation_id=operation_id,
            ),
            progress=EmployeeFailureProgress(
                processed_count=progress.processed_count if progress else 0,
                total_count=progress.total_count if progress else None,
                available_count=progress.available_count if progress else 0,
                created_count=progress.created_count if progress else 0,
                updated_count=progress.updated_count if progress else 0,
                unchanged_count=progress.unchanged_count if progress else 0,
            ),
        ),
        StreamEventKind.ERROR,
        exclude_none=False,
    )


@router.post(
    path="/sync",
    response_class=EventSourceResponse,
    summary="Sync employees from external source",
    description=(
        "Stream rate-limited progress as employees are staged, followed by a "
        "complete or error event. Progress counts are provisional; only the "
        "complete event reports committed counts. The total respects the "
        "requested limit."
    ),
)
async def sync_employees_endpoint(
    request: EmployeesSyncRequestBody,
    principal_id: Annotated[str, Depends(get_current_graph_user_id)],
    source: Annotated[EmployeeSource, Depends(get_employee_source)],
    store: Annotated[EmployeeWriter, Depends(get_employee_store)],
) -> AsyncGenerator[ServerSentEvent]:
    missing_outcome = _build_failure_event(build_internal_error(), None, None)
    lifecycle = StreamLifecycle(
        ProgressEventLimiter(config.stream_progress_interval_seconds),
        missing_outcome,
    )
    updates = sync_employees(
        EmployeeSyncRequest(limit_count=request.limit_count),
        source,
        store,
        principal_id,
    )
    last_progress: EmployeeSyncProgress | None = None
    operation_id: str | None = None
    try:
        async for update in updates:
            if isinstance(update, EmployeeSyncStarted):
                operation_id = str(update.operation_id)
            if isinstance(update, EmployeeSyncProgress):
                last_progress = update
            event = _build_event(update)
            response = lifecycle.encode(event)
            if response is not None:
                yield response
    except Exception as exc:  # noqa: BLE001 - terminate the SSE stream on failures
        public_error = EmployeeErrorMapper.describe(exc)
        log_api_failure(
            "employee",
            exc,
            public_error,
            identifiers={"operation": EMPLOYEE_SYNC_OPERATION},
        )
        response = lifecycle.encode(
            _build_failure_event(public_error, last_progress, operation_id)
        )
        if response is not None:
            yield response
    else:
        response = lifecycle.finish()
        if response is not None:
            log_missing_outcome(
                "employee", identifiers={"operation": EMPLOYEE_SYNC_OPERATION}
            )
            yield response
    finally:
        with anyio.CancelScope(shield=True):
            await updates.aclose()
