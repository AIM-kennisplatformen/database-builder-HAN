from uuid import UUID

from api.errors import PublicError
from api.progress import ProgressEventLimiter
from api.routes.documents.metadata import (
    DeleteDocumentMetadataResponse,
    MetadataFailureContext,
    MetadataFailureProgress,
    MetadataIngestEvent,
    MetadataIngestEventStatus,
    MetadataIngestFailureEvent,
    MetadataIngestStartedEvent,
)
from api.routes.employees.sync import (
    DeleteEmployeeDataResponse,
    EmployeeFailureContext,
    EmployeeFailureProgress,
    EmployeesSyncFailureEvent,
    EmployeesSyncProgressEvent,
    EmployeesSyncProgressStatus,
    EmployeesSyncStartedEvent,
)
from api.routes.ubwfris.snapshots.ingest import (
    DeleteIbSnapshotsResponse,
    DeleteRhaSnapshotsResponse,
    UbwfrisErrorResponse,
    UbwfrisFailureSummaryResponse,
)
from api.stream import StreamEvent, StreamEventKind, StreamLifecycle
from domain.models.ubwfris import UbwfrisFailureSummary


def test_public_error_dumps_to_existing_json_shape() -> None:
    error = PublicError(
        code="employee.source_unavailable",
        http_status=501,
        detail="Employee source is unavailable",
    )

    assert error.model_dump() == {
        "code": "employee.source_unavailable",
        "http_status": 501,
        "detail": "Employee source is unavailable",
    }


def test_delete_response_dumps_existing_json_shape() -> None:
    assert DeleteEmployeeDataResponse(deleted=True).model_dump() == {"deleted": True}
    assert DeleteDocumentMetadataResponse(deleted=True).model_dump() == {
        "deleted": True
    }
    assert DeleteIbSnapshotsResponse(deleted=True).model_dump() == {"deleted": True}
    assert DeleteRhaSnapshotsResponse(deleted=True).model_dump() == {"deleted": True}


def test_ubwfris_error_response_dumps_existing_json_shape() -> None:
    failure_summary = UbwfrisFailureSummary(
        total_rows=4,
        processed_rows=4,
        invalid_rows=1,
        invalid_row_numbers=(4,),
        staged_rows=2,
        validated_rows=3,
        published_rows=0,
        reason="Workbook contains invalid rows",
    )
    summary_response = UbwfrisFailureSummaryResponse.model_validate(failure_summary)
    response = UbwfrisErrorResponse(
        operation_id=UUID("00000000-0000-0000-0000-000000000001"),
        snapshot_id="snapshot-1",
        error=PublicError(
            code="ubwfris.invalid_workbook",
            http_status=422,
            detail="Workbook is invalid",
        ),
        summary=summary_response,
    )

    assert response.model_dump(mode="json", exclude_unset=True) == {
        "operation_id": "00000000-0000-0000-0000-000000000001",
        "snapshot_id": "snapshot-1",
        "error": {
            "code": "ubwfris.invalid_workbook",
            "http_status": 422,
            "detail": "Workbook is invalid",
        },
        "summary": {
            "total_rows": 4,
            "processed_rows": 4,
            "staged_rows": 2,
            "validated_rows": 3,
            "published_rows": 0,
            "invalid_rows": 1,
            "invalid_row_numbers": [4],
            "reason": "Workbook contains invalid rows",
        },
    }


def test_employee_sse_models_dump_existing_progress_and_failure_shapes() -> None:
    started = EmployeesSyncStartedEvent(operation_id="operation-1")
    progress = EmployeesSyncProgressEvent(
        status=EmployeesSyncProgressStatus.PROGRESS,
        processed_count=1,
        total_count=3,
        available_count=3,
        created_count=1,
        updated_count=0,
        unchanged_count=0,
        operation_id="operation-1",
    )
    failure = EmployeesSyncFailureEvent(
        status=EmployeesSyncProgressStatus.ERROR,
        operation_id="operation-1",
        error=PublicError(
            code="employee.source_unavailable",
            http_status=501,
            detail="Employee source is unavailable",
        ),
        context=EmployeeFailureContext(
            operation="employee.sync", operation_id="operation-1"
        ),
        progress=EmployeeFailureProgress(
            processed_count=1,
            total_count=3,
            available_count=3,
            created_count=1,
            updated_count=0,
            unchanged_count=0,
        ),
    )

    assert started.model_dump() == {
        "status": "running",
        "operation_id": "operation-1",
    }
    assert progress.model_dump(exclude_none=True) == {
        "status": "progress",
        "processed_count": 1,
        "total_count": 3,
        "available_count": 3,
        "created_count": 1,
        "updated_count": 0,
        "unchanged_count": 0,
        "operation_id": "operation-1",
    }
    assert failure.model_dump(exclude_none=True) == {
        "status": "error",
        "operation_id": "operation-1",
        "error": {
            "code": "employee.source_unavailable",
            "http_status": 501,
            "detail": "Employee source is unavailable",
        },
        "context": {
            "operation": "employee.sync",
            "operation_id": "operation-1",
        },
        "progress": {
            "processed_count": 1,
            "total_count": 3,
            "available_count": 3,
            "created_count": 1,
            "updated_count": 0,
            "unchanged_count": 0,
        },
    }


def test_metadata_sse_models_dump_existing_success_and_failure_shapes() -> None:
    started = MetadataIngestStartedEvent(group_id="group-1", operation_id="operation-1")
    completed = MetadataIngestEvent(
        status=MetadataIngestEventStatus.COMPLETE,
        group_id="group-1",
        processed_count=2,
        skipped_drive_ids=[],
        operation_id="operation-1",
    )
    failure = MetadataIngestFailureEvent(
        status=MetadataIngestEventStatus.ERROR,
        operation_id="operation-1",
        error=PublicError(
            code="metadata.source_error",
            http_status=502,
            detail="Metadata source request failed",
        ),
        context=MetadataFailureContext(
            operation="metadata.ingest",
            group_id="group-1",
            drive_id=None,
            operation_id="operation-1",
        ),
        progress=MetadataFailureProgress(processed_count=1),
    )

    assert started.model_dump() == {
        "status": "running",
        "group_id": "group-1",
        "operation_id": "operation-1",
    }
    assert completed.model_dump(exclude_none=True) == {
        "status": "complete",
        "group_id": "group-1",
        "processed_count": 2,
        "skipped_drive_ids": [],
        "operation_id": "operation-1",
    }
    assert failure.model_dump(exclude_none=False) == {
        "status": "error",
        "operation_id": "operation-1",
        "error": {
            "code": "metadata.source_error",
            "http_status": 502,
            "detail": "Metadata source request failed",
        },
        "context": {
            "operation": "metadata.ingest",
            "group_id": "group-1",
            "drive_id": None,
            "operation_id": "operation-1",
        },
        "progress": {"processed_count": 1},
    }


def test_stream_lifecycle_serializes_pydantic_event_payload() -> None:
    lifecycle = StreamLifecycle(
        ProgressEventLimiter(0),
        StreamEvent(
            "error",
            EmployeesSyncFailureEvent(
                status=EmployeesSyncProgressStatus.ERROR,
                operation_id=None,
                error=PublicError(
                    code="internal_error",
                    http_status=500,
                    detail="The operation failed",
                ),
                context=EmployeeFailureContext(
                    operation="employee.sync", operation_id=None
                ),
                progress=EmployeeFailureProgress(
                    processed_count=0,
                    total_count=None,
                    available_count=0,
                    created_count=0,
                    updated_count=0,
                    unchanged_count=0,
                ),
            ),
            StreamEventKind.ERROR,
        ),
    )

    encoded = lifecycle.encode(
        StreamEvent(
            "complete",
            EmployeesSyncProgressEvent(
                status=EmployeesSyncProgressStatus.COMPLETE,
                processed_count=1,
                total_count=1,
                available_count=1,
                created_count=1,
                updated_count=0,
                unchanged_count=0,
                operation_id="operation-1",
            ),
            StreamEventKind.COMPLETE,
        )
    )

    assert encoded is not None
    assert encoded.event == "complete"
    assert encoded.data == {
        "status": "complete",
        "processed_count": 1,
        "total_count": 1,
        "available_count": 1,
        "created_count": 1,
        "updated_count": 0,
        "unchanged_count": 0,
        "operation_id": "operation-1",
    }
