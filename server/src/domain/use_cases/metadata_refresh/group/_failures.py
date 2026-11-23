"""Pure mapping of group metadata refresh errors to durable failure details."""

from domain.exceptions.metadata_ingest_errors import (
    InvalidMetadataSelection,
    MetadataRunAlreadyActive,
    MetadataSourceError,
    MetadataSourceUnavailable,
    MetadataStoreUnavailable,
)
from domain.models.documents.metadata_operation import MetadataRefreshSummary
from domain.use_cases.group_drive_discovery import GroupDriveNotAccessible
from domain.use_cases.metadata_refresh.group._models import MetadataDriveIngestFailure


def _failure_cause(exc: Exception) -> tuple[Exception, str | None]:
    """Unwrap a drive failure and retain its drive ID."""
    match exc:
        case MetadataDriveIngestFailure(drive_id=drive_id, cause=drive_cause):
            return drive_cause, drive_id
        case _ as cause:
            return cause, None


def _describe_failure(cause: Exception) -> tuple[int | None, str, str]:
    match cause:
        case MetadataSourceError(status_code=403):
            return 403, "Drive is not accessible", "metadata.source_error"
        case MetadataSourceError(status_code=status_code):
            return (
                status_code,
                "Metadata source request failed",
                "metadata.source_error",
            )
        case MetadataRunAlreadyActive():
            return (
                None,
                "A metadata run is already active",
                "metadata.run_already_active",
            )
        case GroupDriveNotAccessible():
            return None, "Group is not accessible", "metadata.group_not_accessible"
        case InvalidMetadataSelection():
            return None, "Metadata selection is invalid", "metadata.invalid_selection"
        case MetadataSourceUnavailable():
            return None, "Metadata source is unavailable", "metadata.source_unavailable"
        case MetadataStoreUnavailable():
            return None, "Metadata store is unavailable", "metadata.store_unavailable"
        case _:
            return None, "Metadata ingestion failed", "metadata.ingest_failed"


def build_failure_details(
    exc: Exception,
    processed_document_count: int,
    skipped_drive_ids: list[str] | tuple[str, ...],
) -> tuple[str, MetadataRefreshSummary]:
    """Map a refresh exception to a stable failure code and operation summary.

    Source status codes and nested drive IDs are retained in the summary so the
    caller can report actionable failure details.
    """
    cause, failed_drive_id = _failure_cause(exc)
    source_status, reason, failure_code = _describe_failure(cause)
    return failure_code, MetadataRefreshSummary(
        processed_count=processed_document_count,
        skipped_drive_ids=tuple(skipped_drive_ids),
        source_status=source_status,
        reason=reason,
        failed_drive_id=failed_drive_id,
    )
