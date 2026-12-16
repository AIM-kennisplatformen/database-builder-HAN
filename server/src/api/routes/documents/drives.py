from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from starlette.responses import JSONResponse

from api.errors import PublicError, log_api_failure
from api.routes.documents.error_mapping import MetadataErrorMapper
from dependencies.api import (
    get_current_graph_user_id,
    get_document_source,
    get_group_drive_source,
)
from domain.ports.documents.group_drive_source import GroupDriveSource
from domain.ports.documents.source import DocumentSource
from domain.use_cases.group_drive_discovery import (
    list_group_drives,
    list_user_group_drives,
)

router = APIRouter()


class DriveResponse(BaseModel):
    drive_id: str
    name: str | None


class GroupDrivesResponse(BaseModel):
    group_id: str
    group_name: str | None
    drives: list[DriveResponse]


class DocumentDriveItemResponse(BaseModel):
    item_id: str
    name: str
    kind: Literal["folder", "file"]


def _discovery_error_response(public_error: PublicError) -> JSONResponse:
    return JSONResponse(
        status_code=public_error.http_status,
        content={"error": public_error.model_dump(mode="json")},
    )


@router.get(
    "/groups/drives",
    response_model=list[GroupDrivesResponse],
    summary="List the current user's group drives",
)
async def get_group_drives_endpoint(
    user_id: Annotated[str, Depends(get_current_graph_user_id)],
    source: Annotated[GroupDriveSource, Depends(get_group_drive_source)],
) -> list[GroupDrivesResponse] | JSONResponse:
    try:
        groups = await list_user_group_drives(user_id, source)
    except Exception as exc:  # noqa: BLE001 - map all discovery failures to safe HTTP errors
        public_error = MetadataErrorMapper.describe(exc)
        log_api_failure(
            "metadata",
            exc,
            public_error,
            identifiers={"operation": "metadata.drive_discovery"},
        )
        return _discovery_error_response(public_error)
    return [
        GroupDrivesResponse(
            group_id=group.group_id,
            group_name=group.group_name,
            drives=[
                DriveResponse(drive_id=location.drive_id, name=location.name)
                for location in group.locations
            ],
        )
        for group in groups
    ]


@router.get(
    "/groups/{group_id}/drives/{drive_id}/children",
    response_model=list[DocumentDriveItemResponse],
    summary="List the files and folders inside a group drive folder",
)
async def list_drive_children_endpoint(
    group_id: str,
    drive_id: str,
    user_id: Annotated[str, Depends(get_current_graph_user_id)],
    source: Annotated[DocumentSource, Depends(get_document_source)],
    folder_path: Annotated[
        str, Query(description="Folder path relative to the group's drive root")
    ] = "",
) -> list[DocumentDriveItemResponse] | JSONResponse:
    segments = tuple(folder_path.split("/")) if folder_path else ()
    if any(
        segment in {"", ".", ".."}
        or any(char in "\\:" or ord(char) < 32 for char in segment)
        for segment in segments
    ):
        return _discovery_error_response(
            PublicError(
                code="metadata.invalid_selection",
                http_status=422,
                detail="Use a folder path relative to the group's drive root",
            )
        )
    try:
        group = await list_group_drives(user_id, group_id, source)
        location = next(
            (location for location in group.locations if location.drive_id == drive_id),
            None,
        )
        if location is None:
            return _discovery_error_response(
                PublicError(
                    code="metadata.drive_not_accessible",
                    http_status=404,
                    detail="Drive is not accessible in this group",
                )
            )
        return [
            DocumentDriveItemResponse(
                item_id=item.item_id, name=item.name, kind=item.kind
            )
            async for item in source.stream_folder_children(location, segments)
        ]
    except Exception as exc:  # noqa: BLE001 - map discovery failures to safe HTTP errors
        public_error = MetadataErrorMapper.describe(exc)
        log_api_failure(
            "metadata",
            exc,
            public_error,
            identifiers={
                "operation": "metadata.drive_children",
                "group_id": group_id,
                "drive_id": drive_id,
            },
        )
        return _discovery_error_response(public_error)
