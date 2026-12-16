"""Discover candidates and publish each drive's source facts independently."""

from dataclasses import dataclass
from uuid import UUID

from domain.exceptions.document_ingest_errors import DocumentDiscoveryFailure
from domain.exceptions.metadata_ingest_errors import (
    InvalidMetadataSelection,
    MetadataRunAlreadyActive,
    MetadataSourceError,
    MetadataSourceUnavailable,
    MetadataStoreUnavailable,
)
from domain.models.documents.ingestion.models import (
    DocumentIngestRequest,
    DocumentProcessingCandidate,
)
from domain.models.documents.ingestion.operation import (
    DocumentDiscoverySummary,
    FailedDriveOutcome,
    InterruptedDriveOutcome,
    PublishedDriveOutcome,
    RefreshingDriveOutcome,
    SkippedDriveOutcome,
)
from domain.models.documents.metadata_selection import MetadataSelection
from domain.ports.async_operations import AsyncOperations
from domain.ports.documents.group_drive_source import GroupDriveLocation
from domain.ports.documents.source import DocumentSource
from domain.ports.documents.writer import (
    DocumentInventory,
    MetadataDriveRunPublication,
)
from domain.use_cases.document_ingestion.selection import build_discovery_request
from domain.use_cases.group_drive_discovery import list_group_drives


@dataclass(frozen=True)
class DocumentDiscoveryResult:
    candidates: tuple[DocumentProcessingCandidate, ...]
    summary: DocumentDiscoverySummary


def describe_discovery_failure(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, MetadataRunAlreadyActive):
        return "metadata.run_already_active", "A metadata run is already active"
    if isinstance(exc, MetadataSourceError):
        return (
            "metadata.source_error",
            "Drive is not accessible"
            if exc.status_code == 403
            else "Metadata source request failed",
        )
    if isinstance(exc, MetadataSourceUnavailable):
        return "metadata.source_unavailable", "Metadata source is unavailable"
    return "metadata.store_unavailable", "Metadata store is unavailable"


async def _discard_discovery_staging(
    runtime: AsyncOperations,
    inventory: DocumentInventory,
    run_id: UUID,
    exc: BaseException,
) -> None:
    try:
        with runtime.shield():
            await inventory.discard_metadata_run(run_id)
    except Exception as cleanup_error:  # noqa: BLE001 - retain original failure
        exc.add_note(f"Failed to discard discovery staging: {cleanup_error}")


async def _discover_drive(
    runtime: AsyncOperations,
    user_id: str,
    location: GroupDriveLocation,
    selection: MetadataSelection,
    operation_id: UUID,
    source: DocumentSource,
    inventory: DocumentInventory,
) -> tuple[UUID, int]:
    """Keep a completed drive snapshot and its cursor in one publication."""
    run = None
    run_id: UUID | None = None
    published = False
    try:
        with runtime.shield():
            try:
                run = await inventory.begin_metadata_run(
                    user_id,
                    location.drive_id,
                    selection,
                    operation_id,
                    root_item_id=location.root_item_id,
                )
            except MetadataRunAlreadyActive:
                raise
            except Exception as exc:
                raise MetadataStoreUnavailable() from exc
            run_id = run.id
        assert run is not None
        assert run_id is not None
        try:
            # Empty root deltas can retain the previously captured paths. Changed
            # deltas restart a baseline in the source to rebuild complete ancestry.
            can_reuse_cursor = location.root_item_id == "root" and not any(
                rule.path for rule in selection.include_rules + selection.exclude_rules
            )
            scan = await source.scan_metadata(
                location.drive_id,
                selection,
                location.root_item_id,
                run.cursor if can_reuse_cursor else None,
                capture_relative_paths=True,
            )
        except MetadataSourceError:
            raise
        except Exception as exc:
            raise MetadataSourceUnavailable(
                "Document metadata source is unavailable"
            ) from exc
        try:
            for document in scan.documents:
                await inventory.stage_document(run_id, document)
            for item_id in scan.deleted_item_ids:
                await inventory.stage_deleted_item(run_id, item_id)
            publication = MetadataDriveRunPublication(
                run_id, scan.delta_link, scan.baseline, run.same_selection
            )
            with runtime.shield():
                await inventory.publish_metadata_drive(
                    operation_id,
                    location.drive_id,
                    publication,
                    PublishedDriveOutcome(str(run_id), len(scan.documents)),
                )
                published = True
        except Exception as exc:
            raise MetadataStoreUnavailable() from exc
        return run_id, len(scan.documents)
    except BaseException as exc:
        if run_id is not None and not published:
            await _discard_discovery_staging(runtime, inventory, run_id, exc)
        raise


def _validate_drive_selection(
    request: DocumentIngestRequest, available_drive_ids: tuple[str, ...]
) -> set[str]:
    available = set(available_drive_ids)
    included = {selector.drive_id for selector in request.include}
    excluded = {selector.drive_id for selector in request.exclude}
    unavailable = included - available
    if unavailable:
        raise DocumentDiscoveryFailure(
            min(unavailable),
            MetadataSourceError(403, "Included drive is not accessible in this group"),
        )
    if excluded - available:
        raise InvalidMetadataSelection(
            "drive IDs are not available in this group: "
            + ", ".join(sorted(excluded - available))
        )
    if included and excluded - included:
        raise InvalidMetadataSelection("excluded drives must also be included")
    return included


async def _record_drive_failure(
    runtime: AsyncOperations,
    inventory: DocumentInventory,
    operation_id: UUID,
    drive_id: str,
    exc: Exception,
    has_explicit_include: bool,
) -> bool:
    code, detail = describe_discovery_failure(exc)
    is_skipped = False
    if isinstance(exc, MetadataSourceError) and not has_explicit_include:
        is_skipped = exc.status_code == 403
    if is_skipped:
        outcome = SkippedDriveOutcome("metadata.drive_not_accessible", 0, detail)
    else:
        outcome = FailedDriveOutcome(code, 0, detail)
    with runtime.shield():
        await inventory.record_metadata_drive_outcome(operation_id, drive_id, outcome)
    return is_skipped


async def discover_documents(
    runtime: AsyncOperations,
    user_id: str,
    request: DocumentIngestRequest,
    operation_id: UUID,
    source: DocumentSource,
    inventory: DocumentInventory,
) -> DocumentDiscoveryResult:
    """Authorize selection, then discover drives without ending the ingestion."""
    group = await list_group_drives(user_id, request.group_id, source)
    included = _validate_drive_selection(request, group.drive_ids)
    selections = build_discovery_request(request)
    candidates: list[DocumentProcessingCandidate] = []
    failed: list[str] = []
    skipped: list[str] = []
    processed_count = 0
    for location in group.locations:
        if included and location.drive_id not in included:
            continue
        drive_id = location.drive_id
        try:
            await inventory.record_metadata_drive_outcome(
                operation_id, drive_id, RefreshingDriveOutcome(0)
            )
            published_run_id, scanned_count = await _discover_drive(
                runtime,
                user_id,
                location,
                selections.get(drive_id, MetadataSelection((), ())),
                operation_id,
                source,
                inventory,
            )
        except Exception as exc:  # noqa: BLE001 - a drive failure permits other drives
            is_skipped = await _record_drive_failure(
                runtime, inventory, operation_id, drive_id, exc, bool(included)
            )
            failures = skipped if is_skipped else failed
            failures.append(drive_id)
        except BaseException as exc:
            try:
                with runtime.shield():
                    await inventory.record_metadata_drive_outcome(
                        operation_id,
                        drive_id,
                        InterruptedDriveOutcome("request_interrupted", 0),
                    )
            except Exception as cleanup_error:  # noqa: BLE001 - retain interruption
                exc.add_note(f"Failed to record interrupted discovery: {cleanup_error}")
            raise
        else:
            candidates.extend(
                await inventory.query_visible_document_candidates(
                    user_id, drive_id, published_run_id
                )
            )
            processed_count += scanned_count
    return DocumentDiscoveryResult(
        tuple(candidates),
        DocumentDiscoverySummary(processed_count, tuple(skipped), tuple(failed)),
    )
