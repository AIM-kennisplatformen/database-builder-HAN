from fastapi import APIRouter

from api.routes.documents.annotations import router as annotations_router
from api.routes.documents.document_defaults import router as document_defaults_router
from api.routes.documents.drives import router as drives_router
from api.routes.documents.ingestion import router as ingestion_router

router = APIRouter(tags=["Documents"], prefix="/api/v1/documents")
router.include_router(drives_router)
router.include_router(annotations_router)
router.include_router(document_defaults_router)
router.include_router(ingestion_router)
