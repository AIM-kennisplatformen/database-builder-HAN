"""Document processing state and ingestion-only file selection rules."""

from dataclasses import dataclass
from enum import StrEnum

from domain.exceptions.metadata_ingest_errors import InvalidMetadataSelection
from domain.models.documents.metadata_selection import (
    MetadataPathRule,
    normalize_metadata_rules,
)


class ProcessingStatus(StrEnum):
    NEW = "new"
    DEFERRED = "deferred"
    OUTDATED = "outdated"
    FAILED = "failed"
    UNCHANGED = "unchanged"
    NO_USABLE_CHUNKS = "no_usable_chunks"


class ProcessingOutcome(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    NO_USABLE_CHUNKS = "no_usable_chunks"


DEFAULT_INCLUDE_STATUSES = frozenset(
    {
        ProcessingStatus.NEW,
        ProcessingStatus.DEFERRED,
        ProcessingStatus.OUTDATED,
        ProcessingStatus.FAILED,
    }
)


@dataclass(frozen=True)
class DocumentProcessingState:
    active_content_version: str | None = None
    active_policy_version: str | None = None
    last_attempt_content_version: str | None = None
    last_attempt_policy_version: str | None = None
    last_outcome: ProcessingOutcome | None = None
    is_deferred: bool = False
    active_generation_id: str | None = None


@dataclass(frozen=True)
class DocumentProcessingCandidate:
    drive_id: str
    item_id: str
    name: str
    relative_path: str | None
    content_version: str | None
    state: DocumentProcessingState | None


@dataclass(frozen=True)
class DocumentFileIngestSelection:
    drive_id: str
    item_id: str
    relative_path: str
    source_content_version: str | None
    processing_policy_version: str
    statuses: tuple[ProcessingStatus, ...]
    selection_reasons: tuple[str, ...]
    outcome: str = "selected"


@dataclass(frozen=True)
class IngestionDriveSelector:
    drive_id: str
    paths: tuple[str, ...] = ()
    extensions: tuple[str, ...] = ()
    statuses: tuple[ProcessingStatus, ...] | None = None
    depth: int = 1


@dataclass(frozen=True)
class DocumentIngestRequest:
    group_id: str
    processing_policy_version: str
    include: tuple[IngestionDriveSelector, ...] = ()
    exclude: tuple[IngestionDriveSelector, ...] = ()

    def __post_init__(self) -> None:
        if not self.group_id.strip():
            raise InvalidMetadataSelection("group_id is required")
        if not self.processing_policy_version.strip():
            raise InvalidMetadataSelection("processing_policy_version is required")
        include = _normalize_selectors(self.include, "include")
        exclude = _normalize_selectors(self.exclude, "exclude")
        _validate_status_conflicts(include, exclude)
        object.__setattr__(self, "include", include)
        object.__setattr__(self, "exclude", exclude)


def _normalize_selectors(
    selectors: tuple[IngestionDriveSelector, ...], field_name: str
) -> tuple[IngestionDriveSelector, ...]:
    normalized: set[IngestionDriveSelector] = set()
    for selector in selectors:
        if not selector.drive_id.strip():
            raise InvalidMetadataSelection("drive_id is required")
        if selector.depth < 1:
            raise InvalidMetadataSelection("selector depth must be at least 1")
        if (
            selector.paths
            and selector.paths != ("",)
            and any(not path.replace("\\", "/").strip("/") for path in selector.paths)
        ):
            raise InvalidMetadataSelection(
                "paths must contain folder paths relative to the scan root"
            )
        path_rules = normalize_metadata_rules(
            tuple(
                MetadataPathRule(path, selector.extensions)
                for path in (selector.paths or ("",))
            ),
            field_name,
        )
        try:
            statuses = (
                None
                if selector.statuses is None
                else tuple(
                    sorted({ProcessingStatus(status) for status in selector.statuses})
                )
            )
        except ValueError as exc:
            raise InvalidMetadataSelection("invalid ingestion status") from exc
        normalized.update(
            IngestionDriveSelector(
                selector.drive_id,
                (rule.path,),
                rule.extensions,
                statuses,
                selector.depth,
            )
            for rule in path_rules
        )
    return tuple(
        sorted(
            normalized,
            key=lambda selector: (
                selector.drive_id,
                selector.paths,
                selector.extensions,
                tuple(selector.statuses or ()),
                selector.depth,
            ),
        )
    )


def _statuses_can_coexist(left: ProcessingStatus, right: ProcessingStatus) -> bool:
    if left == right:
        return True
    pair = frozenset({left, right})
    if ProcessingStatus.NEW in pair:
        return pair in (
            frozenset({ProcessingStatus.NEW, ProcessingStatus.DEFERRED}),
            frozenset({ProcessingStatus.NEW, ProcessingStatus.OUTDATED}),
        )
    return pair not in (
        frozenset({ProcessingStatus.OUTDATED, ProcessingStatus.UNCHANGED}),
        frozenset({ProcessingStatus.FAILED, ProcessingStatus.NO_USABLE_CHUNKS}),
        frozenset({ProcessingStatus.NEW, ProcessingStatus.NO_USABLE_CHUNKS}),
        frozenset({ProcessingStatus.UNCHANGED, ProcessingStatus.NO_USABLE_CHUNKS}),
    )


def _validate_status_conflicts(
    include: tuple[IngestionDriveSelector, ...],
    exclude: tuple[IngestionDriveSelector, ...],
) -> None:
    by_drive_include: dict[str, list[IngestionDriveSelector]] = {}
    by_drive_exclude: dict[str, list[IngestionDriveSelector]] = {}
    for selector in include:
        by_drive_include.setdefault(selector.drive_id, []).append(selector)
    for selector in exclude:
        by_drive_exclude.setdefault(selector.drive_id, []).append(selector)

    for drive_id in by_drive_include.keys() & by_drive_exclude.keys():
        for included in by_drive_include[drive_id]:
            for excluded in by_drive_exclude[drive_id]:
                if _status_selectors_conflict(included, excluded):
                    raise InvalidMetadataSelection(
                        f"include and exclude ingestion selectors overlap for drive {drive_id} at {included.paths[0] or '/'}"
                    )


def _status_selectors_conflict(
    included: IngestionDriveSelector, excluded: IngestionDriveSelector
) -> bool:
    if included.paths != excluded.paths:
        return False
    if (
        included.extensions
        and excluded.extensions
        and not set(included.extensions) & set(excluded.extensions)
    ):
        return False
    include_statuses = (
        included.statuses if included.statuses is not None else DEFAULT_INCLUDE_STATUSES
    )
    exclude_statuses = (
        excluded.statuses if excluded.statuses is not None else tuple(ProcessingStatus)
    )
    return any(
        _statuses_can_coexist(include_status, exclude_status)
        for include_status in include_statuses
        for exclude_status in exclude_statuses
    )


@dataclass(frozen=True)
class PublishedDocumentGeneration:
    generation_id: str
    content_version: str | None
    processing_policy_version: str
    chunk_count: int
