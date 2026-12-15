from dataclasses import dataclass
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
from domain.ports.documents.drive_browse_source import DocumentDriveItem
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
from infrastructure.annotations.publisher import AnnotationPublisherPostgres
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


class AnnotationSaveRequestBody(BaseModel):
    payload: AnnotationPayload
    edited_at: datetime | None


@dataclass(frozen=True)
class AccessibleAnnotationItem:
    item: DocumentDriveItem
    locations: dict[str, GroupDriveLocation]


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
    access: ItemAnnotationAccess,
    store: AnnotationStore,
) -> AnnotationResponse | JSONResponse | None:
    if isinstance(access, PublicError):
        return _build_access_error_response(access)
    saved = await store.get_drive_item_annotation(
        drive_id, item_id, published_only=access.item.kind == "file"
    )
    return _build_annotation_response(saved) if saved is not None else None


@router.put(
    _ITEM_ANNOTATION_PATH,
    response_model=AnnotationResponse,
    responses={
        **_ACCESS_RESPONSES,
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
        return _build_access_error_response(access)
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
        return _build_access_error_response(error)
    return _build_annotation_response(saved)


@router.delete(
    _TEAM_DEFAULTS_PATH,
    status_code=204,
    responses={**_ACCESS_RESPONSES, 409: {"model": AnnotationAccessErrorResponse}},
)
async def delete_team_annotation_defaults(
    group_id: GroupId,
    edited_at: Annotated[datetime, Query()],
    access_error: TeamAnnotationAccess,
    store: AnnotationStore,
) -> Response:
    if access_error is not None:
        return _build_access_error_response(access_error)
    try:
        await store.delete_team_defaults(group_id, expected_edited_at=edited_at)
    except Exception as exc:  # noqa: BLE001 - return safe deletion errors
        return _build_annotation_delete_error(exc)
    return Response(status_code=204, headers=_NO_STORE_HEADERS)


@router.delete(
    _ITEM_ANNOTATION_PATH,
    status_code=204,
    responses={**_ACCESS_RESPONSES, 409: {"model": AnnotationAccessErrorResponse}},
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
        return _build_access_error_response(access)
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
        return _build_annotation_delete_error(exc)
    return Response(status_code=204, headers=_NO_STORE_HEADERS)


def _build_annotation_delete_error(exc: Exception) -> JSONResponse:
    if isinstance(exc, AnnotationPublicationConflict):
        error = PublicError(
            code="annotation.delete_conflict", http_status=409, detail=str(exc)
        )
    else:
        error = MetadataErrorMapper.describe(exc)
    log_api_failure("annotation.delete", exc, error, identifiers={})
    return _build_access_error_response(error)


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


async def _resolve_accessible_document(
    group_id: str,
    user_id: str,
    source: DocumentSource,
    search: AnnotationEntitySearchTypeDb,
    entity_id: str,
) -> AnnotationEntityMatch | None:
    group = await list_group_drives(user_id, group_id, source)
    candidate = await search.resolve_document(entity_id, group.drive_ids)
    if candidate is None:
        return None
    location = next(
        (drive for drive in group.locations if drive.drive_id == candidate.drive_id),
        None,
    )
    if location is None:
        return None
    item = await source.get_accessible_item(location, candidate.item_id)
    return candidate if item is not None and item.kind == "file" else None


@router.get(
    "/groups/{group_id}/annotation-entities/resolve",
    response_model=AnnotationEntityMatchResponse | None,
    responses=_ACCESS_RESPONSES,
)
async def resolve_annotation_entity(
    group_id: GroupId,
    kind: AnnotationEntitySearchKind,
    id: Annotated[str, Query(pattern=r"\S")],
    user_id: CurrentGraphUser,
    source: Annotated[DocumentSource, Depends(get_document_source)],
    search: Annotated[
        AnnotationEntitySearchTypeDb, Depends(get_annotation_entity_search)
    ],
) -> AnnotationEntityMatchResponse | JSONResponse | None:
    try:
        if kind == "document":
            match = await _resolve_accessible_document(
                group_id, user_id, source, search, id
            )
        else:
            _ = await get_user_group(user_id, group_id, source)
            match = await search.resolve(kind, id)
    except Exception as exc:  # noqa: BLE001 - avoid exposing graph query errors
        error = MetadataErrorMapper.describe(exc)
        log_api_failure(
            "annotation.resolve",
            exc,
            error,
            identifiers={"group_id": group_id, "kind": kind},
        )
        return _build_access_error_response(error)
    return (
        AnnotationEntityMatchResponse(kind=kind, id=match.id, label=match.label)
        if match is not None
        else None
    )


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
