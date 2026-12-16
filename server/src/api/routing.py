from fastapi import APIRouter, Depends

from api.routes.annotations.access import prevent_annotation_caching
from api.routes.annotations.document_defaults import router as document_defaults_router
from api.routes.annotations.drive_items import router as drive_item_annotations_router
from api.routes.annotations.entity_search import (
    router as annotation_entity_search_router,
)
from api.routes.annotations.project import router as project_annotations_router
from api.routes.annotations.standalone import router as standalone_annotations_router
from api.routes.annotations.team_defaults import (
    router as team_annotation_defaults_router,
)
from api.routes.documents.drives import router as document_drives_router
from api.routes.documents.ingestion import router as document_ingestion_router
from api.routes.employees.sync import router as employees_router
from api.routes.operations import router as operations_router
from api.routes.studio_auth import router as studio_auth_router
from api.routes.ubwfris.snapshots.ingest import router as ubwfris_snapshots_router

router = APIRouter()
router.include_router(employees_router)
router.include_router(operations_router)
router.include_router(studio_auth_router)
router.include_router(standalone_annotations_router)
router.include_router(ubwfris_snapshots_router)

documents_router = APIRouter(
    prefix="/api/v1/documents",
    tags=["Documents"],
)
documents_router.include_router(document_drives_router)
documents_router.include_router(document_ingestion_router)

group_annotations_router = APIRouter(
    prefix="/groups/{group_id}",
    tags=["Annotations"],
    dependencies=[Depends(prevent_annotation_caching)],
)
group_annotations_router.include_router(team_annotation_defaults_router)
group_annotations_router.include_router(drive_item_annotations_router)
group_annotations_router.include_router(annotation_entity_search_router)
group_annotations_router.include_router(document_defaults_router)
group_annotations_router.include_router(project_annotations_router)

documents_router.include_router(group_annotations_router)
router.include_router(documents_router)
