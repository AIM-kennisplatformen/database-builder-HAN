"""Upload IB and RHA workbooks as UBWFRIS snapshots."""

from hashlib import sha256
from typing import Annotated, ClassVar, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from api.errors import PublicError, build_internal_error, log_api_failure
from config import config
from dependencies.api import (
    get_async_operations,
    get_current_graph_user_id,
    get_ubwfris_ib_deleter,
    get_ubwfris_ib_parser,
    get_ubwfris_ib_writer,
    get_ubwfris_rha_deleter,
    get_ubwfris_rha_parser,
    get_ubwfris_rha_writer,
    require_ubwfris_delete_enabled,
)
from domain.exceptions.employee_resolution_errors import EmployeeLookupUnavailable
from domain.exceptions.error import DomainError
from domain.exceptions.ubwfris_ingest_errors import (
    DuplicateUpload,
    InvalidWorkbook,
    ParserFailure,
    UbwfrisStoreUnavailable,
)
from domain.models.ubwfris import (
    IbRow,
    RhaRow,
    UbwfrisIngestRequest,
    UbwfrisIngestResult,
    UbwfrisRow,
    UbwfrisWorkbook,
)
from domain.ports.ubwfris.parser import UbwfrisParser
from domain.ports.ubwfris.store import UbwfrisSnapshotDeleter, UbwfrisWriter
from domain.use_cases.ubwfris_ingest import ingest_ubwfris_workbook

router = APIRouter(prefix="/api/v1/ubwfris/snapshots", tags=["UBWFRIS snapshots"])


class DeleteIbSnapshotsResponse(BaseModel):
    deleted: bool


class DeleteRhaSnapshotsResponse(BaseModel):
    deleted: bool


@router.delete(
    "/ib",
    summary="Delete all IB snapshots",
    responses={409: {"description": "Conflict: an import is in progress"}},
    include_in_schema=config.delete_endpoints.ubwfris,
)
async def delete_ib_snapshots(
    _delete_enabled: Annotated[None, Depends(require_ubwfris_delete_enabled)],
    _principal_id: Annotated[str, Depends(get_current_graph_user_id)],
    writer: Annotated[UbwfrisSnapshotDeleter, Depends(get_ubwfris_ib_deleter)],
) -> DeleteIbSnapshotsResponse:
    if not await writer.delete_all_snapshots("ib"):
        raise HTTPException(
            status_code=409, detail="IB snapshots cannot be reset during import"
        )
    return DeleteIbSnapshotsResponse(deleted=True)


@router.delete(
    "/rha",
    summary="Delete all RHA snapshots",
    responses={409: {"description": "Conflict: an import is in progress"}},
    include_in_schema=config.delete_endpoints.ubwfris,
)
async def delete_rha_snapshots(
    _delete_enabled: Annotated[None, Depends(require_ubwfris_delete_enabled)],
    _principal_id: Annotated[str, Depends(get_current_graph_user_id)],
    writer: Annotated[UbwfrisSnapshotDeleter, Depends(get_ubwfris_rha_deleter)],
) -> DeleteRhaSnapshotsResponse:
    if not await writer.delete_all_snapshots("rha"):
        raise HTTPException(
            status_code=409, detail="RHA snapshots cannot be reset during import"
        )
    return DeleteRhaSnapshotsResponse(deleted=True)


class UbwfrisIngestResponse(BaseModel):
    operation_id: UUID
    snapshot_id: str
    row_type: Literal["ib", "rha"]
    total_rows: int
    processed_rows: int
    created_rows: int
    skipped_rows: int
    skipped_row_numbers: list[int]


class UbwfrisFailureSummaryResponse(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(from_attributes=True)

    total_rows: int | None = None
    processed_rows: int | None = None
    created_rows: int | None = None
    staged_rows: int | None = None
    validated_rows: int | None = None
    published_rows: int | None = None
    skipped_rows: int | None = None
    skipped_row_numbers: list[int] | None = None
    reason: str | None = None


class UbwfrisErrorResponse(BaseModel):
    operation_id: UUID
    snapshot_id: str
    error: PublicError
    summary: UbwfrisFailureSummaryResponse


class UbwfrisErrorMapper:
    @staticmethod
    def describe(exc: Exception) -> PublicError:
        if isinstance(exc, InvalidWorkbook):
            return PublicError(
                code="ubwfris.invalid_workbook",
                http_status=422,
                detail="Workbook is invalid",
            )
        if isinstance(exc, DuplicateUpload):
            return PublicError(
                code="ubwfris.duplicate_upload",
                http_status=409,
                detail="This workbook was already imported",
            )
        if isinstance(exc, ParserFailure):
            return PublicError(
                code="ubwfris.parser_failure",
                http_status=500,
                detail="Workbook parsing failed",
            )
        if isinstance(exc, EmployeeLookupUnavailable):
            return PublicError(
                code="ubwfris.employee_lookup_unavailable",
                http_status=503,
                detail="Employee lookup is unavailable",
            )
        if isinstance(exc, UbwfrisStoreUnavailable):
            return PublicError(
                code="ubwfris.store_unavailable",
                http_status=503,
                detail="UBWFRIS store is unavailable",
            )
        return build_internal_error()


async def _upload_ubwfris_workbook[T: UbwfrisRow](
    file: UploadFile,
    parser: UbwfrisParser[T],
    writer: UbwfrisWriter[T],
    principal_id: str,
    row_type: Literal["ib", "rha"],
) -> UbwfrisIngestResponse | JSONResponse:
    workbook = UbwfrisWorkbook[T](await file.read())
    snapshot_id = sha256(workbook.file).hexdigest()
    operation_id = uuid4()
    try:
        result: UbwfrisIngestResult = await ingest_ubwfris_workbook(
            get_async_operations(),
            UbwfrisIngestRequest(workbook),
            parser,
            writer,
            snapshot_id,
            operation_id,
            principal_id,
        )
    except Exception as exc:  # noqa: BLE001 - map ingest failures to safe HTTP errors
        public_error = UbwfrisErrorMapper.describe(exc)
        log_api_failure(
            "ubwfris",
            exc,
            public_error,
            identifiers={
                "operation": "ubwfris.ingest",
                "operation_id": str(operation_id),
                "snapshot_id": snapshot_id,
            },
        )
        if isinstance(exc, DomainError) and exc.failure_summary is not None:
            failure_summary = UbwfrisFailureSummaryResponse.model_validate(
                exc.failure_summary
            )
        else:
            failure_summary = UbwfrisFailureSummaryResponse(
                processed_rows=0,
                staged_rows=0,
                published_rows=0,
                skipped_rows=0,
                skipped_row_numbers=[],
            )
        failure_summary = failure_summary.model_copy(update={"published_rows": 0})
        error_response = UbwfrisErrorResponse(
            operation_id=operation_id,
            snapshot_id=snapshot_id,
            error=public_error,
            summary=failure_summary,
        )
        return JSONResponse(
            status_code=public_error.http_status,
            content=error_response.model_dump(mode="json", exclude_unset=True),
        )
    return UbwfrisIngestResponse(
        operation_id=operation_id,
        snapshot_id=snapshot_id,
        row_type=row_type,
        total_rows=result.total_rows,
        processed_rows=result.processed_rows,
        created_rows=result.created_rows,
        skipped_rows=result.skipped_row_count,
        skipped_row_numbers=list(result.skipped_row_numbers),
    )


@router.post(
    "/ib",
    response_model=UbwfrisIngestResponse,
    summary="Import an IB workbook snapshot",
    description="Import an IB workbook and return its completed snapshot and operation IDs.",
)
async def upload_ib_workbook(
    file: Annotated[UploadFile, File(description="IB Excel workbook")],
    principal_id: Annotated[str, Depends(get_current_graph_user_id)],
    parser: Annotated[UbwfrisParser[IbRow], Depends(get_ubwfris_ib_parser)],
    writer: Annotated[UbwfrisWriter[IbRow], Depends(get_ubwfris_ib_writer)],
) -> UbwfrisIngestResponse | JSONResponse:
    return await _upload_ubwfris_workbook(file, parser, writer, principal_id, "ib")


@router.post(
    "/rha",
    response_model=UbwfrisIngestResponse,
    summary="Import an RHA workbook snapshot",
    description="Import an RHA workbook and return its completed snapshot and operation IDs.",
)
async def upload_rha_workbook(
    file: Annotated[UploadFile, File(description="RHA Excel workbook")],
    principal_id: Annotated[str, Depends(get_current_graph_user_id)],
    parser: Annotated[UbwfrisParser[RhaRow], Depends(get_ubwfris_rha_parser)],
    writer: Annotated[UbwfrisWriter[RhaRow], Depends(get_ubwfris_rha_writer)],
) -> UbwfrisIngestResponse | JSONResponse:
    return await _upload_ubwfris_workbook(file, parser, writer, principal_id, "rha")
