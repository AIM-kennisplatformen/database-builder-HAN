from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from starlette.responses import JSONResponse

from api.errors import log_api_failure
from api.routes.annotations.access import (
    ANNOTATION_ACCESS_RESPONSES,
    CurrentGraphUser,
    GroupId,
    build_annotation_access_error_response,
)
from api.routes.documents.error_mapping import MetadataErrorMapper
from dependencies.api import get_annotation_entity_search, get_document_source
from domain.ports.documents.source import DocumentSource
from domain.use_cases.group_drive_discovery import get_user_group, list_group_drives
from infrastructure.annotations.entity_search import (
    AnnotationEntityMatch,
    AnnotationEntitySearchKind,
    AnnotationEntitySearchTypeDb,
)

router = APIRouter()

_DOCUMENT_SEARCH_PAGE_SIZE = 50


class AnnotationEntityMatchResponse(BaseModel):
    kind: AnnotationEntitySearchKind
    source: Literal["graph"] = "graph"
    id: str
    label: str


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
    "/annotation-entities/resolve",
    response_model=AnnotationEntityMatchResponse | None,
    responses=ANNOTATION_ACCESS_RESPONSES,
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
        return build_annotation_access_error_response(error)
    return (
        AnnotationEntityMatchResponse(kind=kind, id=match.id, label=match.label)
        if match is not None
        else None
    )


@router.get(
    "/annotation-entities",
    response_model=list[AnnotationEntityMatchResponse],
    responses=ANNOTATION_ACCESS_RESPONSES,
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
        return build_annotation_access_error_response(error)
    return [
        AnnotationEntityMatchResponse(kind=kind, id=match.id, label=match.label)
        for match in matches
    ]
