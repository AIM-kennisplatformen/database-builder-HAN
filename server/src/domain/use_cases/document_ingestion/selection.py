"""Pure discovery projection and document candidate selection."""

from pathlib import PurePosixPath

from domain.exceptions.metadata_ingest_errors import InvalidMetadataSelection
from domain.models.documents.document_ingestion import (
    DEFAULT_INCLUDE_STATUSES,
    DocumentFileIngestSelection,
    DocumentIngestRequest,
    DocumentProcessingCandidate,
    IngestionDriveSelector,
    ProcessingOutcome,
    ProcessingStatus,
)
from domain.models.documents.metadata_selection import (
    MetadataPathRule,
    MetadataSelection,
)


def build_discovery_request(
    request: DocumentIngestRequest,
) -> dict[str, MetadataSelection]:
    """Project scan scope while applying status predicates after publication.

    Exact file paths broaden to their parent folder for discovery. Exclusions
    and depth are evaluated against published candidates so discovery retains
    every file needed by the selection rules.
    """
    rules_by_drive_id: dict[str, list[MetadataPathRule]] = {}
    for selector in request.include:
        path = selector.paths[0]
        extensions = selector.extensions
        if _exact_file_path(path):
            file_path = PurePosixPath(path)
            path = str(file_path.parent)
            path = "" if path == "." else path
            extensions = tuple(
                sorted(set(extensions) | {file_path.suffix.removeprefix(".")})
            )
        rules_by_drive_id.setdefault(selector.drive_id, []).append(
            MetadataPathRule(path, extensions)
        )
    return {
        drive_id: MetadataSelection(tuple(rules), ())
        for drive_id, rules in rules_by_drive_id.items()
    }


def _exact_file_path(path: str) -> bool:
    suffix = PurePosixPath(path.replace("\\", "/")).suffix.removeprefix(".")
    return suffix.casefold() in {"xlsx", "docx", "pdf", "md", "txt"}


def _normalized_path(path: str) -> str:
    return "/".join(
        part for part in path.replace("\\", "/").split("/") if part
    ).casefold()


def build_candidate_path(candidate: DocumentProcessingCandidate) -> str:
    return "/".join(
        part for part in ((candidate.relative_path or ""), candidate.name) if part
    )


def _exact_matches(
    candidate: DocumentProcessingCandidate, drive_id: str, selected_path: str
) -> bool:
    return candidate.drive_id == drive_id and _normalized_path(
        build_candidate_path(candidate)
    ) == _normalized_path(selected_path)


def _folder_selection_request(request: DocumentIngestRequest) -> DocumentIngestRequest:
    include = tuple(
        selector
        for selector in request.include
        if not _exact_file_path(selector.paths[0])
    )
    exclude = tuple(
        selector
        for selector in request.exclude
        if not _exact_file_path(selector.paths[0])
    )
    return DocumentIngestRequest(
        request.group_id,
        request.processing_policy_version,
        include,
        exclude,
    )


def _matches_exact_selector(
    candidate: DocumentProcessingCandidate,
    selector: IngestionDriveSelector,
    statuses: frozenset[ProcessingStatus],
) -> bool:
    return (
        any(
            _exact_matches(candidate, selector.drive_id, path)
            for path in selector.paths
            if _exact_file_path(path)
        )
        and _matches_extension(candidate.name, selector)
        and (selector.statuses is None or bool(statuses & set(selector.statuses)))
    )


def _select_candidate(
    candidate: DocumentProcessingCandidate,
    request: DocumentIngestRequest,
    folder_request: DocumentIngestRequest,
) -> tuple[DocumentProcessingCandidate, DocumentFileIngestSelection] | None:
    statuses = derive_processing_statuses(candidate, request.processing_policy_version)
    if any(
        _matches_exact_selector(candidate, selector, statuses)
        for selector in request.exclude
    ):
        return None
    exact_includes = tuple(
        selector
        for selector in request.include
        if _matches_exact_selector(candidate, selector, statuses)
    )
    if exact_includes and not is_ingest_file_excluded(candidate, folder_request):
        if candidate.relative_path is None:
            return None
        reasons = tuple(
            sorted(
                {
                    _selection_reason(
                        selector,
                        statuses
                        if selector.statuses is None
                        else statuses & set(selector.statuses),
                    )
                    for selector in exact_includes
                }
            )
        )
        if candidate.content_version is None:
            reasons += ("source_content_version_unknown",)
        selection = DocumentFileIngestSelection(
            candidate.drive_id,
            candidate.item_id,
            candidate.relative_path,
            candidate.content_version,
            request.processing_policy_version,
            tuple(sorted(statuses)),
            reasons,
        )
        return candidate, selection
    if request.include and not any(
        selector.drive_id == candidate.drive_id for selector in folder_request.include
    ):
        return None
    selection = select_ingest_file(candidate, folder_request)
    return None if selection is None else (candidate, selection)


def select_candidates(
    candidates: tuple[DocumentProcessingCandidate, ...],
    request: DocumentIngestRequest,
) -> tuple[tuple[DocumentProcessingCandidate, DocumentFileIngestSelection], ...]:
    folder_request = _folder_selection_request(request)
    selected: list[tuple[DocumentProcessingCandidate, DocumentFileIngestSelection]] = []
    for candidate in candidates:
        selected_candidate = _select_candidate(
            candidate,
            request,
            folder_request,
        )
        if selected_candidate is not None:
            selected.append(selected_candidate)
    return tuple(selected)


def derive_processing_statuses(
    candidate: DocumentProcessingCandidate, processing_policy_version: str
) -> frozenset[ProcessingStatus]:
    """Derive independent processing tags from current source and policy state."""
    state = candidate.state
    if state is None:
        return frozenset({ProcessingStatus.NEW})

    statuses: set[ProcessingStatus] = set()
    if state.is_deferred:
        statuses.add(ProcessingStatus.DEFERRED)
    if state.last_outcome is ProcessingOutcome.FAILED:
        statuses.add(ProcessingStatus.FAILED)
    elif state.last_outcome is ProcessingOutcome.NO_USABLE_CHUNKS:
        statuses.add(ProcessingStatus.NO_USABLE_CHUNKS)

    if state.active_content_version is None and state.last_outcome is None:
        statuses.add(ProcessingStatus.NEW)

    if state.active_content_version is not None:
        if (
            state.last_outcome is not ProcessingOutcome.NO_USABLE_CHUNKS
            and candidate.content_version is not None
            and candidate.content_version == state.active_content_version
            and state.active_policy_version == processing_policy_version
        ):
            statuses.add(ProcessingStatus.UNCHANGED)
        else:
            statuses.add(ProcessingStatus.OUTDATED)
    elif (
        state.last_attempt_content_version is not None or state.last_outcome is not None
    ) and (
        candidate.content_version is None
        or state.last_attempt_content_version is None
        or candidate.content_version != state.last_attempt_content_version
        or processing_policy_version != state.last_attempt_policy_version
    ):
        statuses.add(ProcessingStatus.OUTDATED)

    return frozenset(statuses)


def _matches_path(path: str | None, selector: IngestionDriveSelector) -> bool:
    if not selector.paths or any(not selected_path for selected_path in selector.paths):
        return True
    if path is None:
        return False
    candidate_path = path.casefold().strip("/")
    return any(
        candidate_path == selected_path
        or candidate_path.startswith(f"{selected_path}/")
        for selected_path in selector.paths
    )


def _matches_extension(name: str, selector: IngestionDriveSelector) -> bool:
    if not selector.extensions:
        return True
    extension = name.rpartition(".")[2].lower() if "." in name else ""
    return extension in selector.extensions


def _effective_statuses(
    selector: IngestionDriveSelector,
    side: tuple[IngestionDriveSelector, ...],
    candidate: DocumentProcessingCandidate,
    *,
    include: bool,
) -> frozenset[ProcessingStatus]:
    if selector.statuses is not None:
        return frozenset(selector.statuses)
    ancestors = [
        rule
        for rule in side
        if rule.drive_id == selector.drive_id
        and rule.statuses is not None
        and _matches_path(candidate.relative_path, rule)
        and _matches_depth(candidate.relative_path, rule)
        and _matches_extension(candidate.name, rule)
        and _matches_path(candidate.relative_path, selector)
        and _matches_depth(candidate.relative_path, selector)
        and _matches_extension(candidate.name, selector)
        and (len(rule.paths[0].split("/")) if rule.paths[0] else 0)
        <= (len(selector.paths[0].split("/")) if selector.paths[0] else 0)
    ]
    if not ancestors:
        return DEFAULT_INCLUDE_STATUSES if include else frozenset(ProcessingStatus)
    depth = max(
        len(rule.paths[0].split("/")) if rule.paths[0] else 0 for rule in ancestors
    )
    return frozenset(
        status
        for rule in ancestors
        if (len(rule.paths[0].split("/")) if rule.paths[0] else 0) == depth
        for status in (rule.statuses or ())
    )


def select_ingest_file(
    candidate: DocumentProcessingCandidate, request: DocumentIngestRequest
) -> DocumentFileIngestSelection | None:
    """Select a candidate by path, extension, and its current processing tags."""
    if not _candidate_drive_is_included(candidate, request):
        return None
    if candidate.relative_path is None:
        raise InvalidMetadataSelection(
            "candidate folder path is unavailable for depth-based ingestion"
        )
    statuses = derive_processing_statuses(candidate, request.processing_policy_version)
    include = tuple(
        selector
        for selector in request.include
        if selector.drive_id == candidate.drive_id
    )
    exclude = tuple(
        selector
        for selector in request.exclude
        if selector.drive_id == candidate.drive_id
    )
    default_include = not include
    matching = _matching_ingest_rules(candidate, statuses, include, exclude)
    if default_include and candidate.relative_path == "":
        matching.extend(_default_include_rule(statuses))
    reasons = _included_rule_reasons(matching)
    if reasons is None:
        return None
    if candidate.content_version is None:
        reasons += ("source_content_version_unknown",)
    return DocumentFileIngestSelection(
        candidate.drive_id,
        candidate.item_id,
        candidate.relative_path or "",
        candidate.content_version,
        request.processing_policy_version,
        tuple(sorted(statuses)),
        reasons,
    )


def is_ingest_file_excluded(
    candidate: DocumentProcessingCandidate, request: DocumentIngestRequest
) -> bool:
    """Check matching exclusions independently for an explicit file include."""
    if candidate.relative_path is None:
        raise InvalidMetadataSelection(
            "candidate folder path is unavailable for depth-based ingestion"
        )
    statuses = derive_processing_statuses(candidate, request.processing_policy_version)
    exclude = tuple(
        selector
        for selector in request.exclude
        if selector.drive_id == candidate.drive_id
    )
    return bool(_matching_ingest_rules(candidate, statuses, (), exclude))


def _candidate_drive_is_included(
    candidate: DocumentProcessingCandidate, request: DocumentIngestRequest
) -> bool:
    return not request.include or any(
        selector.drive_id == candidate.drive_id for selector in request.include
    )


def _matching_ingest_rules(
    candidate: DocumentProcessingCandidate,
    statuses: frozenset[ProcessingStatus],
    include: tuple[IngestionDriveSelector, ...],
    exclude: tuple[IngestionDriveSelector, ...],
) -> list[tuple[int, bool, str]]:
    matches: list[tuple[int, bool, str]] = []
    directives = tuple((rule, True, include) for rule in include) + tuple(
        (rule, False, exclude) for rule in exclude
    )
    for rule, included, side in directives:
        if (
            _matches_path(candidate.relative_path, rule)
            and _matches_extension(candidate.name, rule)
            and _matches_depth(candidate.relative_path, rule)
        ):
            allowed = _effective_statuses(rule, side, candidate, include=included)
            if statuses & allowed:
                matches.append(
                    (
                        _path_depth(rule),
                        included,
                        _selection_reason(rule, statuses & allowed),
                    )
                )
    return matches


def _default_include_rule(
    statuses: frozenset[ProcessingStatus],
) -> list[tuple[int, bool, str]]:
    included_statuses = statuses & DEFAULT_INCLUDE_STATUSES
    if not included_statuses:
        return []
    return [
        (
            0,
            True,
            f"default:{','.join(sorted(status.value for status in included_statuses))}",
        )
    ]


def _included_rule_reasons(
    matches: list[tuple[int, bool, str]],
) -> tuple[str, ...] | None:
    if not matches:
        return None
    specificity = max(depth for depth, _, _ in matches)
    most_specific = [entry for entry in matches if entry[0] == specificity]
    if not any(included for _, included, _ in most_specific):
        return None
    if any(not included for _, included, _ in most_specific):
        return None
    return tuple(sorted({reason for _, _, reason in most_specific}))


def _matches_depth(path: str | None, selector: IngestionDriveSelector) -> bool:
    if path is None:
        return False
    candidate_path = path.casefold().strip("/")
    selected_path = selector.paths[0].casefold().strip("/") if selector.paths else ""
    candidate_level = len(candidate_path.split("/")) if candidate_path else 0
    selected_level = len(selected_path.split("/")) if selected_path else 0
    return candidate_level - selected_level < selector.depth


def _path_depth(selector: IngestionDriveSelector) -> int:
    return len(selector.paths[0].split("/")) if selector.paths[0] else 0


def _selection_reason(
    selector: IngestionDriveSelector, statuses: frozenset[ProcessingStatus]
) -> str:
    return (
        f"{selector.paths[0] or '/'};extensions={','.join(selector.extensions) or '*'};"
        f"statuses={','.join(sorted(status.value for status in statuses))}"
    )
