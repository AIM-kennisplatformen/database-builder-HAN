"""Manage standalone annotation drafts and explicit graph publication."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, StringConstraints
from starlette.responses import JSONResponse, Response

from api.errors import PublicError, log_api_failure
from api.routes.documents.error_mapping import MetadataErrorMapper
from dependencies import (
    get_annotation_entity_search,
    get_annotation_publisher,
    get_current_graph_user_id,
    get_standalone_annotation_store,
)
from domain.models.annotation_publication import AnnotationPublicationConflict
from domain.models.annotations import AnnotationPayload
from infrastructure.annotations.entity_search import AnnotationEntitySearchTypeDb
from infrastructure.annotations.publisher import (
    AnnotationDraftNotFound,
    AnnotationPublisherPostgres,
)
from infrastructure.annotations.workspace import (
    StandaloneAnnotationChanged,
    StandaloneAnnotationNotFound,
    StandaloneAnnotationStorePostgres,
)

_NO_STORE_HEADERS = {"Cache-Control": "no-store"}
CurrentGraphUser = Annotated[str, Depends(get_current_graph_user_id)]
AnnotationName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
type StandaloneAnnotationSearchKind = Literal[
    "person", "project", "topic", "organization"
]


class StandaloneAnnotationSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    edited_by: str
    edited_at: datetime
    published_at: datetime | None
    published_revision_at: datetime | None


class StandaloneAnnotationResponse(StandaloneAnnotationSummaryResponse):
    payload: AnnotationPayload


class StandaloneAnnotationCreateRequestBody(BaseModel):
    name: AnnotationName
    payload: AnnotationPayload


class StandaloneAnnotationSaveRequestBody(StandaloneAnnotationCreateRequestBody):
    edited_at: datetime


class StandaloneAnnotationPublishRequestBody(BaseModel):
    edited_at: datetime


class StandaloneAnnotationPublicationResponse(BaseModel):
    edited_at: datetime
    published_at: datetime
    published_by: str


class StandaloneAnnotationErrorResponse(BaseModel):
    error: PublicError


class StandaloneAnnotationEntityResponse(BaseModel):
    kind: StandaloneAnnotationSearchKind
    source: Literal["graph"] = "graph"
    id: str
    label: str


def _build_error_response(error: PublicError) -> JSONResponse:
    return JSONResponse(
        status_code=error.http_status,
        content=StandaloneAnnotationErrorResponse(error=error).model_dump(mode="json"),
        headers=_NO_STORE_HEADERS,
    )


def _describe_standalone_error(
    exc: Exception, *, publishing: bool = False
) -> PublicError:
    if isinstance(exc, (StandaloneAnnotationNotFound, AnnotationDraftNotFound)):
        return PublicError(
            code="annotation.not_found",
            http_status=404,
            detail="Annotation was not found",
        )
    if isinstance(exc, StandaloneAnnotationChanged):
        return PublicError(
            code="annotation.draft_changed",
            http_status=409,
            detail="The draft has changed. Reopen it before saving",
        )
    if isinstance(exc, AnnotationPublicationConflict):
        return PublicError(
            code="annotation.publication_conflict"
            if publishing
            else "annotation.invalid_scope",
            http_status=409 if publishing else 422,
            detail="Annotation publication conflicts with the current state"
            if publishing
            else str(exc),
        )
    return MetadataErrorMapper.describe(exc)


def _build_failure_response(
    exc: Exception,
    *,
    annotation_id: UUID | None = None,
    publishing: bool = False,
) -> JSONResponse:
    error = _describe_standalone_error(exc, publishing=publishing)
    log_api_failure(
        "annotation.workspace.publish" if publishing else "annotation.workspace",
        exc,
        error,
        identifiers={"annotation_id": annotation_id},
    )
    return _build_error_response(error)


def _prevent_annotation_caching(response: Response) -> None:
    response.headers.update(_NO_STORE_HEADERS)


router = APIRouter(
    prefix="/api/v1/annotations",
    tags=["Standalone annotations"],
    dependencies=[Depends(_prevent_annotation_caching)],
    responses={
        code: {"model": StandaloneAnnotationErrorResponse} for code in (404, 409, 503)
    },
)
WorkspaceStore = Annotated[
    StandaloneAnnotationStorePostgres, Depends(get_standalone_annotation_store)
]


@router.get("", response_model=list[StandaloneAnnotationSummaryResponse])
async def list_standalone_annotations(
    store: WorkspaceStore,
) -> list[StandaloneAnnotationSummaryResponse] | JSONResponse:
    try:
        annotations = await store.list_annotations()
        return [
            StandaloneAnnotationSummaryResponse.model_validate(annotation)
            for annotation in annotations
        ]
    except Exception as exc:  # noqa: BLE001 - avoid exposing persistence errors
        return _build_failure_response(exc)


@router.post("", response_model=StandaloneAnnotationResponse, status_code=201)
async def create_standalone_annotation(
    body: StandaloneAnnotationCreateRequestBody,
    user_id: CurrentGraphUser,
    store: WorkspaceStore,
) -> StandaloneAnnotationResponse | JSONResponse:
    try:
        annotation = await store.create_annotation(
            body.name, body.payload, edited_by=user_id
        )
        return StandaloneAnnotationResponse.model_validate(annotation)
    except Exception as exc:  # noqa: BLE001 - map validation and persistence failures
        return _build_failure_response(exc)


@router.get("/entities", response_model=list[StandaloneAnnotationEntityResponse])
async def search_standalone_annotation_entities(
    kind: StandaloneAnnotationSearchKind,
    q: Annotated[str, Query(pattern=r"\S", max_length=120)],
    search: Annotated[
        AnnotationEntitySearchTypeDb, Depends(get_annotation_entity_search)
    ],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> list[StandaloneAnnotationEntityResponse] | JSONResponse:
    try:
        matches = await search.search(kind, q.strip(), limit)
        return [
            StandaloneAnnotationEntityResponse(
                kind=kind, id=match.id, label=match.label
            )
            for match in matches
        ]
    except Exception as exc:  # noqa: BLE001 - avoid exposing graph query errors
        return _build_failure_response(exc)


@router.get("/{annotation_id}", response_model=StandaloneAnnotationResponse)
async def get_standalone_annotation(
    annotation_id: UUID,
    store: WorkspaceStore,
) -> StandaloneAnnotationResponse | JSONResponse:
    try:
        annotation = await store.get_annotation(annotation_id)
        if annotation is None:
            raise StandaloneAnnotationNotFound("Annotation was not found")
        return StandaloneAnnotationResponse.model_validate(annotation)
    except Exception as exc:  # noqa: BLE001 - map missing and persistence failures
        return _build_failure_response(exc, annotation_id=annotation_id)


@router.put("/{annotation_id}", response_model=StandaloneAnnotationResponse)
async def save_standalone_annotation(
    annotation_id: UUID,
    body: StandaloneAnnotationSaveRequestBody,
    user_id: CurrentGraphUser,
    store: WorkspaceStore,
) -> StandaloneAnnotationResponse | JSONResponse:
    try:
        annotation = await store.save_annotation(
            annotation_id,
            body.name,
            body.payload,
            edited_by=user_id,
            expected_edited_at=body.edited_at,
        )
        return StandaloneAnnotationResponse.model_validate(annotation)
    except Exception as exc:  # noqa: BLE001 - map stale and persistence failures
        return _build_failure_response(exc, annotation_id=annotation_id)


@router.post(
    "/{annotation_id}/publish", response_model=StandaloneAnnotationPublicationResponse
)
async def publish_standalone_annotation(
    annotation_id: UUID,
    body: StandaloneAnnotationPublishRequestBody,
    user_id: CurrentGraphUser,
    publisher: Annotated[
        AnnotationPublisherPostgres, Depends(get_annotation_publisher)
    ],
) -> StandaloneAnnotationPublicationResponse | JSONResponse:
    try:
        publication = await publisher.publish_standalone(
            annotation_id,
            published_by=user_id,
            expected_edited_at=body.edited_at,
        )
        return StandaloneAnnotationPublicationResponse(
            edited_at=publication.edited_at,
            published_at=publication.published_at,
            published_by=publication.published_by,
        )
    except Exception as exc:  # noqa: BLE001 - map conflicts and publication failures
        return _build_failure_response(
            exc, annotation_id=annotation_id, publishing=True
        )
