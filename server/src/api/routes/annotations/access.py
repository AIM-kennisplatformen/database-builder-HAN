"""Access checks and error responses for group-scoped annotations."""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Path
from pydantic import BaseModel
from starlette.responses import JSONResponse, Response

from api.errors import PublicError, log_api_failure
from api.routes.documents.error_mapping import MetadataErrorMapper
from dependencies.api import (
    get_current_graph_user_id,
    get_document_source,
    get_group_drive_source,
)
from domain.ports.documents.drive_browse_source import DocumentDriveItem
from domain.ports.documents.group_drive_source import (
    GroupDriveLocation,
    GroupDriveSource,
)
from domain.ports.documents.source import DocumentSource
from domain.use_cases.group_drive_discovery import get_user_group, list_group_drives

ANNOTATION_NO_STORE_HEADERS = {"Cache-Control": "no-store"}


def prevent_annotation_caching(response: Response) -> None:
    response.headers.update(ANNOTATION_NO_STORE_HEADERS)


GroupId = Annotated[str, Path(pattern=r"\S")]
CurrentGraphUser = Annotated[str, Depends(get_current_graph_user_id)]


@dataclass(frozen=True)
class AccessibleAnnotationItem:
    item: DocumentDriveItem
    locations: dict[str, GroupDriveLocation]


class AnnotationAccessErrorResponse(BaseModel):
    error: PublicError


ANNOTATION_ACCESS_RESPONSES: dict[int | str, dict[str, object]] = {
    404: {
        "model": AnnotationAccessErrorResponse,
        "description": "Target is not accessible",
    }
}


def build_annotation_access_error_response(error: PublicError) -> JSONResponse:
    return JSONResponse(
        status_code=error.http_status,
        content=AnnotationAccessErrorResponse(error=error).model_dump(mode="json"),
        headers=ANNOTATION_NO_STORE_HEADERS,
    )


async def _check_team_annotation_access(
    group_id: GroupId,
    user_id: CurrentGraphUser,
    source: Annotated[GroupDriveSource, Depends(get_group_drive_source)],
) -> PublicError | None:
    try:
        _ = await get_user_group(user_id, group_id, source)
    except Exception as exc:  # noqa: BLE001 - map external and unexpected failures safely
        error = MetadataErrorMapper.describe(exc)
        log_api_failure(
            "annotation.access", exc, error, identifiers={"group_id": group_id}
        )
        return error
    return None


async def _check_item_annotation_access(
    group_id: GroupId,
    drive_id: str,
    item_id: str,
    user_id: CurrentGraphUser,
    source: Annotated[DocumentSource, Depends(get_document_source)],
) -> PublicError | AccessibleAnnotationItem:
    try:
        group = await list_group_drives(user_id, group_id, source)
        location = next(
            (drive for drive in group.locations if drive.drive_id == drive_id), None
        )
        if location is None:
            return PublicError(
                code="metadata.drive_not_accessible",
                http_status=404,
                detail="Drive is not accessible in this group",
            )
        item = await source.get_accessible_item(location, item_id)
        if item is None:
            return PublicError(
                code="annotation.item_not_accessible",
                http_status=404,
                detail="Item is not accessible in this group's drive location",
            )
    except Exception as exc:  # noqa: BLE001 - map external and unexpected failures safely
        error = MetadataErrorMapper.describe(exc)
        log_api_failure(
            "annotation.access",
            exc,
            error,
            identifiers={
                "group_id": group_id,
                "drive_id": drive_id,
                "item_id": item_id,
            },
        )
        return error
    return AccessibleAnnotationItem(
        item, {drive.drive_id: drive for drive in group.locations}
    )


TeamAnnotationAccess = Annotated[
    PublicError | None, Depends(_check_team_annotation_access)
]
ItemAnnotationAccess = Annotated[
    PublicError | AccessibleAnnotationItem, Depends(_check_item_annotation_access)
]
