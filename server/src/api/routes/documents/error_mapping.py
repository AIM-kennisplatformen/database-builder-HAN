"""Public error mappings shared by document metadata endpoints."""

from api.errors import PublicError, build_internal_error
from domain.exceptions.document_ingest_errors import DocumentDiscoveryFailure
from domain.exceptions.metadata_ingest_errors import (
    InvalidMetadataSelection,
    MetadataRunAlreadyActive,
    MetadataSourceError,
    MetadataSourceUnavailable,
    MetadataStoreUnavailable,
)
from domain.use_cases.group_drive_discovery import GroupDriveNotAccessible


class MetadataErrorMapper:
    @staticmethod
    def describe(exc: Exception) -> PublicError:
        if isinstance(exc, DocumentDiscoveryFailure):
            exc = exc.cause
        if isinstance(exc, MetadataSourceError):
            if exc.status_code in (403, 404):
                status = exc.status_code
            elif exc.status_code == 429:
                status = 503
            else:
                status = 502
            return PublicError(
                code="metadata.source_error",
                http_status=status,
                detail="Metadata source request failed",
            )
        if isinstance(exc, MetadataRunAlreadyActive):
            return PublicError(
                code="metadata.run_already_active",
                http_status=409,
                detail="A metadata run is already active",
            )
        if isinstance(exc, GroupDriveNotAccessible):
            return PublicError(
                code="metadata.group_not_accessible",
                http_status=404,
                detail="Group is not accessible",
            )
        if isinstance(exc, InvalidMetadataSelection):
            return PublicError(
                code="metadata.invalid_selection", http_status=422, detail=str(exc)
            )
        if isinstance(exc, MetadataSourceUnavailable):
            return PublicError(
                code="metadata.source_unavailable",
                http_status=503,
                detail="Metadata source is unavailable",
            )
        if isinstance(exc, MetadataStoreUnavailable):
            return PublicError(
                code="metadata.store_unavailable",
                http_status=503,
                detail="Metadata store is unavailable",
            )
        return build_internal_error()
