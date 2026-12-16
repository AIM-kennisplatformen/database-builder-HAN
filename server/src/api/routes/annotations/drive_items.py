from datetime import datetime
from json import JSONDecodeError, loads
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from starlette.responses import JSONResponse, Response

from api.errors import PublicError, log_api_failure
from api.routes.annotations.access import (
    ANNOTATION_ACCESS_RESPONSES,
    ANNOTATION_NO_STORE_HEADERS,
    AnnotationAccessErrorResponse,
    CurrentGraphUser,
    ItemAnnotationAccess,
    build_annotation_access_error_response,
)
from api.routes.annotations.responses import (
    AnnotationResponse,
    build_annotation_delete_error,
    build_annotation_response,
)
from api.routes.documents.error_mapping import MetadataErrorMapper
from dependencies.api import (
    get_annotation_publisher,
    get_annotation_store,
    get_document_source,
)
from domain.models.annotations.publication import AnnotationPublicationConflict
from domain.ports.documents.group_drive_source import GroupDriveLocation
from domain.ports.documents.source import DocumentSource
from infrastructure.annotations.publication.publisher import AnnotationPublisherPostgres
from infrastructure.annotations.store import AnnotationStorePostgres
from serialization.annotations import AnnotationPayloadValue

router = APIRouter()

AnnotationStore = Annotated[AnnotationStorePostgres, Depends(get_annotation_store)]


class AnnotationSaveRequestBody(BaseModel):
    payload: AnnotationPayloadValue
    edited_at: datetime | None


@router.get(
    "/drives/{drive_id}/items/{item_id}/annotation",
    response_model=AnnotationResponse | None,
    responses=ANNOTATION_ACCESS_RESPONSES,
)
async def get_drive_item_annotation(
    drive_id: str,
    item_id: str,
    access: ItemAnnotationAccess,
    store: AnnotationStore,
) -> AnnotationResponse | JSONResponse | None:
    if isinstance(access, PublicError):
        return build_annotation_access_error_response(access)
    saved = await store.get_drive_item_annotation(
        drive_id, item_id, published_only=access.item.kind == "file"
    )
    return build_annotation_response(saved) if saved is not None else None


@router.put(
    "/drives/{drive_id}/items/{item_id}/annotation",
    response_model=AnnotationResponse,
    responses={
        **ANNOTATION_ACCESS_RESPONSES,
        409: {
            "model": AnnotationAccessErrorResponse,
            "description": "Annotation save conflicts with the current state",
        },
    },
)
async def save_drive_item_annotation(
    drive_id: str,
    item_id: str,
    body: AnnotationSaveRequestBody,
    user_id: CurrentGraphUser,
    access: ItemAnnotationAccess,
    store: AnnotationStore,
    source: Annotated[DocumentSource, Depends(get_document_source)],
    publisher: Annotated[
        AnnotationPublisherPostgres, Depends(get_annotation_publisher)
    ],
) -> AnnotationResponse | JSONResponse:
    if isinstance(access, PublicError):
        return build_annotation_access_error_response(access)
    try:
        if access.item.kind == "folder":
            saved = await store.save_drive_item_annotation(
                drive_id, item_id, body.payload, edited_by=user_id
            )
        else:
            saved = await publisher.save_file(
                drive_id,
                item_id,
                access.item.name,
                body.payload,
                expected_edited_at=body.edited_at,
                published_by=user_id,
                authorize_document=lambda document_id: _authorize_linked_document(
                    document_id, source, access.locations, (drive_id, item_id)
                ),
            )
    except Exception as exc:  # noqa: BLE001 - return safe publication errors
        if isinstance(exc, AnnotationPublicationConflict):
            error = PublicError(
                code="annotation.publication_conflict",
                http_status=409,
                detail=str(exc),
            )
        else:
            error = MetadataErrorMapper.describe(exc)
        log_api_failure(
            "annotation.save",
            exc,
            error,
            identifiers={"drive_id": drive_id, "item_id": item_id},
        )
        return build_annotation_access_error_response(error)
    return build_annotation_response(saved)


@router.delete(
    "/drives/{drive_id}/items/{item_id}/annotation",
    status_code=204,
    responses={
        **ANNOTATION_ACCESS_RESPONSES,
        409: {"model": AnnotationAccessErrorResponse},
    },
)
async def delete_drive_item_annotation(
    drive_id: str,
    item_id: str,
    edited_at: Annotated[datetime, Query()],
    user_id: CurrentGraphUser,
    access: ItemAnnotationAccess,
    store: AnnotationStore,
    publisher: Annotated[
        AnnotationPublisherPostgres, Depends(get_annotation_publisher)
    ],
) -> Response:
    if isinstance(access, PublicError):
        return build_annotation_access_error_response(access)
    try:
        if access.item.kind == "folder":
            await store.delete_folder_annotation(
                drive_id, item_id, expected_edited_at=edited_at
            )
        else:
            await publisher.delete_file(
                drive_id,
                item_id,
                access.item.name,
                expected_edited_at=edited_at,
                published_by=user_id,
            )
    except Exception as exc:  # noqa: BLE001 - return safe deletion errors
        return build_annotation_delete_error(exc)
    return Response(status_code=204, headers=ANNOTATION_NO_STORE_HEADERS)


async def _authorize_linked_document(
    document_id: str,
    source: DocumentSource,
    locations: dict[str, GroupDriveLocation],
    open_file: tuple[str, str],
) -> None:
    try:
        reference: object = loads(document_id)
    except JSONDecodeError as exc:
        raise AnnotationPublicationConflict(
            "A linked document is not accessible"
        ) from exc
    match reference:
        case [str(drive_id), str(item_id)]:
            if (drive_id, item_id) == open_file:
                return
            location = locations.get(drive_id)
            if location is not None:
                item = await source.get_accessible_item(location, item_id)
                if item is not None and item.kind == "file":
                    return
    raise AnnotationPublicationConflict("A linked document is not accessible")
