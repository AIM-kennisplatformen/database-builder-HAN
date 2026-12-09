from datetime import datetime
from json import JSONDecodeError, loads
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel
from starlette.responses import JSONResponse, Response

from api.errors import PublicError, log_api_failure
from api.routes.documents.error_mapping import MetadataErrorMapper
from dependencies import (
    get_annotation_entity_search,
    get_annotation_publisher,
    get_annotation_store,
    get_current_graph_user_id,
    get_document_source,
    get_group_drive_source,
)
from domain.models.annotation_publication import AnnotationPublicationConflict
from domain.models.annotations import AnnotationPayload
from domain.ports.documents.group_drive_source import (
    GroupDriveLocation,
    GroupDriveSource,
)
from domain.ports.documents.source import DocumentSource
from domain.use_cases.group_drive_discovery import get_user_group, list_group_drives
from infrastructure.annotations.entity_search import (
    AnnotationEntityMatch,
    AnnotationEntitySearchKind,
    AnnotationEntitySearchTypeDb,
)
from infrastructure.annotations.publisher import (
    AnnotationDraftNotFound,
    AnnotationPublisherPostgres,
)
from infrastructure.annotations.store import AnnotationStorePostgres, SavedAnnotation

_NO_STORE_HEADERS = {"Cache-Control": "no-store"}


def _prevent_annotation_caching(response: Response) -> None:
    response.headers.update(_NO_STORE_HEADERS)


router = APIRouter(
    tags=["Annotations"], dependencies=[Depends(_prevent_annotation_caching)]
)

_TEAM_DEFAULTS_PATH = "/groups/{group_id}/annotation-defaults"
_ITEM_ANNOTATION_PATH = (
    "/groups/{group_id}/drives/{drive_id}/items/{item_id}/annotation"
)
_DOCUMENT_SEARCH_PAGE_SIZE = 50

GroupId = Annotated[str, Path(pattern=r"\S")]
CurrentGraphUser = Annotated[str, Depends(get_current_graph_user_id)]
AnnotationStore = Annotated[AnnotationStorePostgres, Depends(get_annotation_store)]


class AnnotationResponse(BaseModel):
    payload: AnnotationPayload
    edited_by: str
    edited_at: datetime


class AnnotationPublicationResponse(BaseModel):
    published_at: datetime
    edited_at: datetime
    published_by: str


class AnnotationPublishRequestBody(BaseModel):
    edited_at: datetime


class AnnotationAccessErrorResponse(BaseModel):
    error: PublicError


class AnnotationEntityMatchResponse(BaseModel):
    kind: AnnotationEntitySearchKind
    source: Literal["graph"] = "graph"
    id: str
    label: str


_ACCESS_RESPONSES: dict[int | str, dict[str, object]] = {
    404: {
        "model": AnnotationAccessErrorResponse,
        "description": "Target is not accessible",
    }
}


def _build_annotation_response(annotation: SavedAnnotation) -> AnnotationResponse:
    return AnnotationResponse(
        payload=annotation.payload,
        edited_by=annotation.edited_by,
        edited_at=annotation.edited_at,
    )


def _build_access_error_response(error: PublicError) -> JSONResponse:
    return JSONResponse(
        status_code=error.http_status,
        content=AnnotationAccessErrorResponse(error=error).model_dump(mode="json"),
        headers=_NO_STORE_HEADERS,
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
) -> PublicError | None:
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
        if not await source.can_access_item(location, item_id):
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
    return None


TeamAnnotationAccess = Annotated[
    PublicError | None, Depends(_check_team_annotation_access)
]
ItemAnnotationAccess = Annotated[
    PublicError | None, Depends(_check_item_annotation_access)
]


@router.get(
    _TEAM_DEFAULTS_PATH,
    response_model=AnnotationResponse | None,
    responses=_ACCESS_RESPONSES,
)
async def get_team_annotation_defaults(
    group_id: GroupId,
    access_error: TeamAnnotationAccess,
    store: AnnotationStore,
) -> AnnotationResponse | JSONResponse | None:
    if access_error is not None:
        return _build_access_error_response(access_error)
    saved = await store.get_team_defaults(group_id)
    return _build_annotation_response(saved) if saved is not None else None


@router.put(
    _TEAM_DEFAULTS_PATH, response_model=AnnotationResponse, responses=_ACCESS_RESPONSES
)
async def save_team_annotation_defaults(
    group_id: GroupId,
    payload: AnnotationPayload,
    user_id: CurrentGraphUser,
    access_error: TeamAnnotationAccess,
    store: AnnotationStore,
) -> AnnotationResponse | JSONResponse:
    if access_error is not None:
        return _build_access_error_response(access_error)
    saved = await store.save_team_defaults(group_id, payload, edited_by=user_id)
    return _build_annotation_response(saved)


@router.get(
    _ITEM_ANNOTATION_PATH,
    response_model=AnnotationResponse | None,
    responses=_ACCESS_RESPONSES,
)
async def get_drive_item_annotation(
    drive_id: str,
    item_id: str,
    access_error: ItemAnnotationAccess,
    store: AnnotationStore,
) -> AnnotationResponse | JSONResponse | None:
    if access_error is not None:
        return _build_access_error_response(access_error)
    saved = await store.get_drive_item_annotation(drive_id, item_id)
    return _build_annotation_response(saved) if saved is not None else None


@router.put(
    _ITEM_ANNOTATION_PATH,
    response_model=AnnotationResponse,
    responses=_ACCESS_RESPONSES,
)
async def save_drive_item_annotation(
    drive_id: str,
    item_id: str,
    payload: AnnotationPayload,
    user_id: CurrentGraphUser,
    access_error: ItemAnnotationAccess,
    store: AnnotationStore,
) -> AnnotationResponse | JSONResponse:
    if access_error is not None:
        return _build_access_error_response(access_error)
    saved = await store.save_drive_item_annotation(
        drive_id, item_id, payload, edited_by=user_id
    )
    return _build_annotation_response(saved)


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


@router.post(
    _ITEM_ANNOTATION_PATH + "/publish",
    response_model=AnnotationPublicationResponse,
    responses={
        **_ACCESS_RESPONSES,
        409: {
            "model": AnnotationAccessErrorResponse,
            "description": "Annotation publication conflicts with the current state",
        },
    },
)
async def publish_drive_item_annotation(
    group_id: GroupId,
    drive_id: str,
    item_id: str,
    body: AnnotationPublishRequestBody,
    user_id: CurrentGraphUser,
    source: Annotated[DocumentSource, Depends(get_document_source)],
    publisher: Annotated[
        AnnotationPublisherPostgres, Depends(get_annotation_publisher)
    ],
) -> AnnotationPublicationResponse | JSONResponse:
    try:
        group = await list_group_drives(user_id, group_id, source)
        locations = {drive.drive_id: drive for drive in group.locations}
        location = locations.get(drive_id)
        item = (
            await source.get_accessible_item(location, item_id)
            if location is not None
            else None
        )
        if item is None or item.kind != "file":
            return _build_access_error_response(
                PublicError(
                    code="annotation.file_not_accessible",
                    http_status=404,
                    detail="File is not accessible in this group's drive location",
                )
            )

        publication = await publisher.publish_file(
            drive_id,
            item_id,
            item.name,
            expected_edited_at=body.edited_at,
            published_by=user_id,
            authorize_document=lambda document_id: _authorize_linked_document(
                document_id, source, locations, (drive_id, item_id)
            ),
        )
    except Exception as exc:  # noqa: BLE001 - return safe publication errors
        if isinstance(exc, AnnotationDraftNotFound):
            error = PublicError(
                code="annotation.draft_not_found",
                http_status=404,
                detail="File has no saved annotation draft",
            )
        elif isinstance(exc, AnnotationPublicationConflict):
            error = PublicError(
                code="annotation.publication_conflict",
                http_status=409,
                detail=str(exc),
            )
        else:
            error = MetadataErrorMapper.describe(exc)
        log_api_failure(
            "annotation.publish",
            exc,
            error,
            identifiers={
                "group_id": group_id,
                "drive_id": drive_id,
                "item_id": item_id,
            },
        )
        return _build_access_error_response(error)
    return AnnotationPublicationResponse(
        published_at=publication.published_at,
        edited_at=publication.edited_at,
        published_by=publication.published_by,
    )


async def _search_accessible_documents(
    group_id: str,
    user_id: str,
    source: DocumentSource,
    search: AnnotationEntitySearchTypeDb,
    term: str,
    limit: int,
) -> list[AnnotationEntityMatch]:
    group = await list_group_drives(user_id, group_id, source)
    locations = {location.drive_id: location for location in group.locations}
    if not locations:
        return []

    matches: list[AnnotationEntityMatch] = []
    offset = 0
    while True:
        candidates = await search.search_document_candidates(
            term, group.drive_ids, offset=offset, limit=_DOCUMENT_SEARCH_PAGE_SIZE
        )
        for candidate in candidates:
            if await source.can_access_item(
                locations[candidate.drive_id], candidate.item_id
            ):
                matches.append(candidate)
                if len(matches) == limit:
                    return matches
        if len(candidates) < _DOCUMENT_SEARCH_PAGE_SIZE:
            return matches
        offset += _DOCUMENT_SEARCH_PAGE_SIZE


@router.get(
    "/groups/{group_id}/annotation-entities",
    response_model=list[AnnotationEntityMatchResponse],
    responses=_ACCESS_RESPONSES,
)
async def search_annotation_entities(
    group_id: GroupId,
    kind: AnnotationEntitySearchKind,
    q: Annotated[str, Query(pattern=r"\S", max_length=120)],
    user_id: CurrentGraphUser,
    source: Annotated[DocumentSource, Depends(get_document_source)],
    search: Annotated[
        AnnotationEntitySearchTypeDb, Depends(get_annotation_entity_search)
    ],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> list[AnnotationEntityMatchResponse] | JSONResponse:
    try:
        if kind == "document":
            matches = await _search_accessible_documents(
                group_id, user_id, source, search, q.strip(), limit
            )
        else:
            _ = await get_user_group(user_id, group_id, source)
            matches = await search.search(kind, q.strip(), limit)
    except Exception as exc:  # noqa: BLE001 - avoid exposing graph query errors
        error = MetadataErrorMapper.describe(exc)
        log_api_failure(
            "annotation.search",
            exc,
            error,
            identifiers={"group_id": group_id, "kind": kind},
        )
        return _build_access_error_response(error)
    return [
        AnnotationEntityMatchResponse(kind=kind, id=match.id, label=match.label)
        for match in matches
    ]
