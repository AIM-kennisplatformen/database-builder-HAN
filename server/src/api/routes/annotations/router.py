from fastapi import APIRouter, Depends

from api.routes.annotations import document_defaults, documents, project, standalone

item_router = APIRouter(prefix="/items/{item_id}")
item_router.include_router(documents.item_router)
item_router.include_router(document_defaults.item_router)
item_router.include_router(project.item_router)

drive_router = APIRouter(prefix="/drives/{drive_id}")
drive_router.include_router(document_defaults.drive_router)
drive_router.include_router(item_router)

group_router = APIRouter(
    prefix="/api/v1/documents/groups/{group_id}",
    tags=["Documents", "Annotations"],
    dependencies=[Depends(documents.prevent_annotation_caching)],
)
group_router.include_router(documents.group_router)
group_router.include_router(project.group_router)
group_router.include_router(drive_router)

router = APIRouter()
router.include_router(group_router)
router.include_router(standalone.router)
