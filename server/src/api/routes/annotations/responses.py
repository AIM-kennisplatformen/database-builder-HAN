from datetime import datetime

from pydantic import BaseModel
from starlette.responses import JSONResponse

from api.errors import PublicError, log_api_failure
from api.routes.annotations.access import build_annotation_access_error_response
from api.routes.documents.error_mapping import MetadataErrorMapper
from domain.models.annotations.publication import AnnotationPublicationConflict
from infrastructure.annotations.store import SavedAnnotation
from serialization.annotations import AnnotationPayloadValue


class AnnotationResponse(BaseModel):
    payload: AnnotationPayloadValue
    edited_by: str
    edited_at: datetime


def build_annotation_response(annotation: SavedAnnotation) -> AnnotationResponse:
    return AnnotationResponse(
        payload=annotation.payload,
        edited_by=annotation.edited_by,
        edited_at=annotation.edited_at,
    )


def build_annotation_delete_error(exc: Exception) -> JSONResponse:
    if isinstance(exc, AnnotationPublicationConflict):
        error = PublicError(
            code="annotation.delete_conflict", http_status=409, detail=str(exc)
        )
    else:
        error = MetadataErrorMapper.describe(exc)
    log_api_failure("annotation.delete", exc, error, identifiers={})
    return build_annotation_access_error_response(error)
