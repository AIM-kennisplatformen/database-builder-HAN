from typing import Annotated, Literal, Self

from fastapi import APIRouter, Depends
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    StringConstraints,
    model_validator,
)
from starlette.responses import JSONResponse

from api.errors import PublicError, log_api_failure
from api.routes.annotations.access import (
    ANNOTATION_ACCESS_RESPONSES,
    AnnotationAccessErrorResponse,
    CurrentGraphUser,
    GroupId,
    ItemAnnotationAccess,
    TeamAnnotationAccess,
    build_annotation_access_error_response,
)
from api.routes.documents.error_mapping import MetadataErrorMapper
from dependencies.api import get_annotation_entity_search, get_project_annotation_store
from domain.models.annotations.publication import AnnotationPublicationConflict
from infrastructure.annotations.entity_search import AnnotationEntitySearchTypeDb
from infrastructure.annotations.project import (
    ProjectAnnotationMode,
    ProjectAnnotationStorePostgres,
    SavedProjectAnnotation,
)

router = APIRouter()

Store = Annotated[ProjectAnnotationStorePostgres, Depends(get_project_annotation_store)]
Search = Annotated[AnnotationEntitySearchTypeDb, Depends(get_annotation_entity_search)]
_SAVE_RESPONSES = {
    **ANNOTATION_ACCESS_RESPONSES,
    409: {"model": AnnotationAccessErrorResponse},
}

type ProjectId = Annotated[str, StringConstraints(pattern=r"\S")]


class ProjectAnnotationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    mode: ProjectAnnotationMode
    project_id: str | None
    edited_at: AwareDatetime


class ProjectDefaultSaveRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: ProjectId | None
    edited_at: AwareDatetime | None


class ProjectFileSaveRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["inherit", "override", "exclude"]
    project_id: ProjectId | None = None
    edited_at: AwareDatetime | None

    @model_validator(mode="after")
    def validate_project(self) -> Self:
        if (self.mode == "override") != (self.project_id is not None):
            raise ValueError("An override requires a project and other modes omit it")
        return self


def _build_response(
    saved: SavedProjectAnnotation | None,
) -> ProjectAnnotationResponse | None:
    return (
        ProjectAnnotationResponse.model_validate(saved) if saved is not None else None
    )


def _build_error(exc: Exception, group_id: str) -> JSONResponse:
    if isinstance(exc, AnnotationPublicationConflict):
        error = PublicError(
            code="annotation.project_conflict", http_status=409, detail=str(exc)
        )
    else:
        error = MetadataErrorMapper.describe(exc)
    log_api_failure(
        "annotation.project", exc, error, identifiers={"group_id": group_id}
    )
    return build_annotation_access_error_response(error)


def _check_file(access: ItemAnnotationAccess) -> PublicError | None:
    if isinstance(access, PublicError):
        return access
    if access.item.kind != "file":
        return PublicError(
            code="annotation.item_not_accessible",
            http_status=404,
            detail="Choose an accessible file to edit its project annotation",
        )
    return None


FileProjectAccess = Annotated[PublicError | None, Depends(_check_file)]


async def _check_project(search: Search, project_id: str | None) -> None:
    if project_id is not None and await search.resolve("project", project_id) is None:
        raise AnnotationPublicationConflict("The selected project no longer exists")


@router.get(
    "/project-annotation",
    response_model=ProjectAnnotationResponse | None,
    responses=ANNOTATION_ACCESS_RESPONSES,
)
async def get_group_project_annotation(
    group_id: GroupId, access_error: TeamAnnotationAccess, store: Store
) -> ProjectAnnotationResponse | JSONResponse | None:
    if access_error is not None:
        return build_annotation_access_error_response(access_error)
    try:
        return _build_response(await store.get_annotation(group_id))
    except Exception as exc:  # noqa: BLE001 - map store errors for the public API
        return _build_error(exc, group_id)


@router.put(
    "/project-annotation",
    response_model=ProjectAnnotationResponse | None,
    responses=_SAVE_RESPONSES,
)
async def save_group_project_annotation(
    group_id: GroupId,
    body: ProjectDefaultSaveRequestBody,
    user_id: CurrentGraphUser,
    access_error: TeamAnnotationAccess,
    store: Store,
    search: Search,
) -> ProjectAnnotationResponse | JSONResponse | None:
    if access_error is not None:
        return build_annotation_access_error_response(access_error)
    try:
        await _check_project(search, body.project_id)
        return _build_response(
            await store.save_annotation(
                group_id,
                mode="default" if body.project_id is not None else None,
                project_id=body.project_id,
                edited_by=user_id,
                expected_edited_at=body.edited_at,
            )
        )
    except Exception as exc:  # noqa: BLE001 - map store errors for the public API
        return _build_error(exc, group_id)


@router.get(
    "/drives/{drive_id}/items/{item_id}/project-annotation",
    response_model=ProjectAnnotationResponse | None,
    responses=ANNOTATION_ACCESS_RESPONSES,
)
async def get_file_project_annotation(
    group_id: GroupId,
    drive_id: str,
    item_id: str,
    access_error: FileProjectAccess,
    store: Store,
    effective: bool = False,
) -> ProjectAnnotationResponse | JSONResponse | None:
    if access_error is not None:
        return build_annotation_access_error_response(access_error)
    try:
        return _build_response(
            await store.get_annotation(
                group_id, (drive_id, item_id), include_default=effective
            )
        )
    except Exception as exc:  # noqa: BLE001 - map store errors for the public API
        return _build_error(exc, group_id)


@router.put(
    "/drives/{drive_id}/items/{item_id}/project-annotation",
    response_model=ProjectAnnotationResponse | None,
    responses=_SAVE_RESPONSES,
)
async def save_file_project_annotation(
    group_id: GroupId,
    drive_id: str,
    item_id: str,
    body: ProjectFileSaveRequestBody,
    user_id: CurrentGraphUser,
    access_error: FileProjectAccess,
    store: Store,
    search: Search,
) -> ProjectAnnotationResponse | JSONResponse | None:
    if access_error is not None:
        return build_annotation_access_error_response(access_error)
    try:
        await _check_project(search, body.project_id)
        return _build_response(
            await store.save_annotation(
                group_id,
                file=(drive_id, item_id),
                mode=None if body.mode == "inherit" else body.mode,
                project_id=body.project_id,
                edited_by=user_id,
                expected_edited_at=body.edited_at,
            )
        )
    except Exception as exc:  # noqa: BLE001 - map store errors for the public API
        return _build_error(exc, group_id)
