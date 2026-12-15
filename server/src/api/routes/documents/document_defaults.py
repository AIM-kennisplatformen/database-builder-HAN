from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel
from starlette.responses import JSONResponse, Response

from api.errors import PublicError, log_api_failure
from api.routes.documents.annotations import (
    _ACCESS_RESPONSES,
    _NO_STORE_HEADERS,
    CurrentGraphUser,
    GroupId,
    ItemAnnotationAccess,
    _build_access_error_response,
    _prevent_annotation_caching,
)
from api.routes.documents.error_mapping import MetadataErrorMapper
from dependencies import get_document_source, get_postgres_pool
from domain.models.annotation_publication import AnnotationPublicationConflict
from domain.models.annotations import AnnotationPayload
from domain.models.document_defaults import DocumentDefaultsPayload
from domain.ports.documents.drive_browse_source import DocumentDriveItem
from domain.ports.documents.group_drive_source import GroupDriveLocation
from domain.ports.documents.source import DocumentSource
from domain.use_cases.group_drive_discovery import list_group_drives
from infrastructure.annotations.document_defaults import (
    DocumentDefaultsStorePostgres,
    SavedDocumentDefaults,
)

router = APIRouter(
    tags=["Annotations"], dependencies=[Depends(_prevent_annotation_caching)]
)
_DRIVE_PATH = "/groups/{group_id}/drives/{drive_id}"
_DRIVE_DEFAULTS_PATH = f"{_DRIVE_PATH}/document-defaults"
_ITEM_DEFAULTS_PATH = f"{_DRIVE_PATH}/items/{{item_id}}/document-defaults"
_INHERITED_DEFAULTS_PATH = (
    f"{_DRIVE_PATH}/items/{{item_id}}/inherited-document-defaults"
)

Source = Annotated[DocumentSource, Depends(get_document_source)]
Revision = Annotated[datetime, Query()]


class DocumentDefaultsResponse(BaseModel):
    payload: DocumentDefaultsPayload
    edited_by: str
    edited_at: datetime


class DocumentDefaultsSaveRequestBody(BaseModel):
    payload: DocumentDefaultsPayload
    edited_at: datetime | None


class InheritedDocumentDefaultsResponse(BaseModel):
    folder_id: str
    folder_name: str
    payload: AnnotationPayload


def _get_store(
    pool: Annotated[AsyncConnectionPool, Depends(get_postgres_pool)],
) -> DocumentDefaultsStorePostgres:
    return DocumentDefaultsStorePostgres(pool)


Store = Annotated[DocumentDefaultsStorePostgres, Depends(_get_store)]


def _not_accessible(detail: str) -> PublicError:
    return PublicError(
        code="annotation.defaults_not_accessible", http_status=404, detail=detail
    )


async def _get_drive_location(
    group_id: GroupId, drive_id: str, user_id: CurrentGraphUser, source: Source
) -> GroupDriveLocation | PublicError:
    try:
        group = await list_group_drives(user_id, group_id, source)
        location = next(
            (entry for entry in group.locations if entry.drive_id == drive_id), None
        )
        return location or _not_accessible("Drive is not accessible in this group")
    except Exception as exc:  # noqa: BLE001 - map discovery errors for the public API
        return _map_error(exc, "document_defaults.drive", drive_id)


DriveLocation = Annotated[
    GroupDriveLocation | PublicError, Depends(_get_drive_location)
]


async def _get_drive_root(
    drive_id: str, location: DriveLocation, source: Source
) -> DocumentDriveItem | PublicError:
    if isinstance(location, PublicError):
        return location
    try:
        root = await source.get_accessible_drive_root(location)
        return root or _not_accessible("Drive root is not accessible")
    except Exception as exc:  # noqa: BLE001 - map external errors for the public API
        return _map_error(exc, "document_defaults.root", drive_id)


def _get_folder(access: ItemAnnotationAccess) -> DocumentDriveItem | PublicError:
    if isinstance(access, PublicError):
        return access
    if access.item.kind != "folder":
        return _not_accessible(
            "Choose an accessible folder to edit its document defaults"
        )
    return access.item


DriveRoot = Annotated[DocumentDriveItem | PublicError, Depends(_get_drive_root)]
Folder = Annotated[DocumentDriveItem | PublicError, Depends(_get_folder)]


def _map_error(exc: Exception, operation: str, drive_id: str) -> PublicError:
    if isinstance(exc, AnnotationPublicationConflict):
        error = PublicError(
            code="annotation.defaults_conflict", http_status=409, detail=str(exc)
        )
    else:
        error = MetadataErrorMapper.describe(exc)
    log_api_failure(operation, exc, error, identifiers={"drive_id": drive_id})
    return error


def _response(saved: SavedDocumentDefaults) -> DocumentDefaultsResponse:
    return DocumentDefaultsResponse(
        payload=saved.payload, edited_by=saved.edited_by, edited_at=saved.edited_at
    )


async def _read_defaults(
    drive_id: str, folder: DocumentDriveItem | PublicError, store: Store
) -> DocumentDefaultsResponse | JSONResponse | None:
    if isinstance(folder, PublicError):
        return _build_access_error_response(folder)
    records = await store.get_defaults(drive_id, [folder.item_id])
    saved = records.get(folder.item_id)
    return _response(saved) if saved is not None else None


async def _save_defaults(
    drive_id: str,
    folder: DocumentDriveItem | PublicError,
    body: DocumentDefaultsSaveRequestBody,
    user_id: CurrentGraphUser,
    store: Store,
) -> DocumentDefaultsResponse | JSONResponse:
    if isinstance(folder, PublicError):
        return _build_access_error_response(folder)
    try:
        saved = await store.save_defaults(
            drive_id,
            folder.item_id,
            body.payload,
            edited_by=user_id,
            expected_edited_at=body.edited_at,
        )
    except Exception as exc:  # noqa: BLE001 - map errors for the public API
        return _build_access_error_response(
            _map_error(exc, "document_defaults.save", drive_id)
        )
    return _response(saved)


async def _delete_defaults(
    drive_id: str,
    folder: DocumentDriveItem | PublicError,
    edited_at: Revision,
    store: Store,
) -> Response:
    if isinstance(folder, PublicError):
        return _build_access_error_response(folder)
    try:
        await store.delete_defaults(
            drive_id, folder.item_id, expected_edited_at=edited_at
        )
    except Exception as exc:  # noqa: BLE001 - map errors for the public API
        return _build_access_error_response(
            _map_error(exc, "document_defaults.delete", drive_id)
        )
    return Response(status_code=204, headers=_NO_STORE_HEADERS)


_WRITE_RESPONSES = {
    **_ACCESS_RESPONSES,
    409: {"description": "The defaults changed since the supplied revision"},
}


@router.get(
    _DRIVE_DEFAULTS_PATH,
    response_model=DocumentDefaultsResponse | None,
    responses=_ACCESS_RESPONSES,
)
async def get_drive_document_defaults(
    drive_id: str, root: DriveRoot, store: Store
) -> DocumentDefaultsResponse | JSONResponse | None:
    return await _read_defaults(drive_id, root, store)


@router.put(
    _DRIVE_DEFAULTS_PATH,
    response_model=DocumentDefaultsResponse,
    responses=_WRITE_RESPONSES,
)
async def save_drive_document_defaults(
    drive_id: str,
    root: DriveRoot,
    body: DocumentDefaultsSaveRequestBody,
    user_id: CurrentGraphUser,
    store: Store,
) -> DocumentDefaultsResponse | JSONResponse:
    return await _save_defaults(drive_id, root, body, user_id, store)


@router.delete(_DRIVE_DEFAULTS_PATH, status_code=204, responses=_WRITE_RESPONSES)
async def delete_drive_document_defaults(
    drive_id: str, root: DriveRoot, edited_at: Revision, store: Store
) -> Response:
    return await _delete_defaults(drive_id, root, edited_at, store)


@router.get(
    _ITEM_DEFAULTS_PATH,
    response_model=DocumentDefaultsResponse | None,
    responses=_ACCESS_RESPONSES,
)
async def get_folder_document_defaults(
    drive_id: str, folder: Folder, store: Store
) -> DocumentDefaultsResponse | JSONResponse | None:
    return await _read_defaults(drive_id, folder, store)


@router.put(
    _ITEM_DEFAULTS_PATH,
    response_model=DocumentDefaultsResponse,
    responses=_WRITE_RESPONSES,
)
async def save_folder_document_defaults(
    drive_id: str,
    folder: Folder,
    body: DocumentDefaultsSaveRequestBody,
    user_id: CurrentGraphUser,
    store: Store,
) -> DocumentDefaultsResponse | JSONResponse:
    return await _save_defaults(drive_id, folder, body, user_id, store)


@router.delete(_ITEM_DEFAULTS_PATH, status_code=204, responses=_WRITE_RESPONSES)
async def delete_folder_document_defaults(
    drive_id: str, folder: Folder, edited_at: Revision, store: Store
) -> Response:
    return await _delete_defaults(drive_id, folder, edited_at, store)


@router.get(
    _INHERITED_DEFAULTS_PATH,
    response_model=list[InheritedDocumentDefaultsResponse],
    responses=_ACCESS_RESPONSES,
)
async def get_inherited_document_defaults(
    drive_id: str, item_id: str, location: DriveLocation, source: Source, store: Store
) -> list[InheritedDocumentDefaultsResponse] | JSONResponse:
    if isinstance(location, PublicError):
        return _build_access_error_response(location)
    try:
        ancestors = await source.get_accessible_file_ancestors(location, item_id)
        if ancestors is None:
            return _build_access_error_response(
                _not_accessible("Document is not accessible in this drive location")
            )
        records = await store.get_defaults(
            drive_id, [folder.item_id for folder in ancestors]
        )
    except Exception as exc:  # noqa: BLE001 - map errors for the public API
        return _build_access_error_response(
            _map_error(exc, "document_defaults.inherit", drive_id)
        )
    results: list[InheritedDocumentDefaultsResponse] = []
    kinds: set[str] = set()
    for folder in reversed(ancestors):
        record = records.get(folder.item_id)
        if record is None:
            continue
        relations = [
            relation
            for relation in record.payload.relations
            if relation.kind not in kinds
        ]
        if relations:
            results.append(
                InheritedDocumentDefaultsResponse(
                    folder_id=folder.item_id,
                    folder_name=folder.name,
                    payload=record.payload.with_relations(relations),
                )
            )
            kinds.update(relation.kind for relation in relations)
    return results
