from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from starlette.responses import JSONResponse, Response

from api.routes.annotations.access import (
    ANNOTATION_ACCESS_RESPONSES,
    ANNOTATION_NO_STORE_HEADERS,
    AnnotationAccessErrorResponse,
    CurrentGraphUser,
    GroupId,
    TeamAnnotationAccess,
    build_annotation_access_error_response,
)
from api.routes.annotations.responses import (
    AnnotationResponse,
    build_annotation_delete_error,
    build_annotation_response,
)
from dependencies.api import get_annotation_store
from infrastructure.annotations.store import AnnotationStorePostgres
from serialization.annotations import AnnotationPayloadValue

router = APIRouter()

AnnotationStore = Annotated[AnnotationStorePostgres, Depends(get_annotation_store)]


@router.get(
    "/annotation-defaults",
    response_model=AnnotationResponse | None,
    responses=ANNOTATION_ACCESS_RESPONSES,
)
async def get_team_annotation_defaults(
    group_id: GroupId,
    access_error: TeamAnnotationAccess,
    store: AnnotationStore,
) -> AnnotationResponse | JSONResponse | None:
    if access_error is not None:
        return build_annotation_access_error_response(access_error)
    saved = await store.get_team_defaults(group_id)
    return build_annotation_response(saved) if saved is not None else None


@router.put(
    "/annotation-defaults",
    response_model=AnnotationResponse,
    responses=ANNOTATION_ACCESS_RESPONSES,
)
async def save_team_annotation_defaults(
    group_id: GroupId,
    payload: AnnotationPayloadValue,
    user_id: CurrentGraphUser,
    access_error: TeamAnnotationAccess,
    store: AnnotationStore,
) -> AnnotationResponse | JSONResponse:
    if access_error is not None:
        return build_annotation_access_error_response(access_error)
    saved = await store.save_team_defaults(group_id, payload, edited_by=user_id)
    return build_annotation_response(saved)


@router.delete(
    "/annotation-defaults",
    status_code=204,
    responses={
        **ANNOTATION_ACCESS_RESPONSES,
        409: {"model": AnnotationAccessErrorResponse},
    },
)
async def delete_team_annotation_defaults(
    group_id: GroupId,
    edited_at: Annotated[datetime, Query()],
    access_error: TeamAnnotationAccess,
    store: AnnotationStore,
) -> Response:
    if access_error is not None:
        return build_annotation_access_error_response(access_error)
    try:
        await store.delete_team_defaults(group_id, expected_edited_at=edited_at)
    except Exception as exc:  # noqa: BLE001 - return safe deletion errors
        return build_annotation_delete_error(exc)
    return Response(status_code=204, headers=ANNOTATION_NO_STORE_HEADERS)
