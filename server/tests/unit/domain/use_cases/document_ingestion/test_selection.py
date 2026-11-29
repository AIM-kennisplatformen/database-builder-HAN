from dataclasses import replace

import pytest

from domain.models.documents.document_ingestion import (
    DocumentIngestRequest,
    DocumentProcessingCandidate,
    DocumentProcessingState,
    IngestionDriveSelector,
    ProcessingOutcome,
    ProcessingStatus,
)
from domain.use_cases.document_ingestion.selection import (
    select_candidates,
    select_ingest_file,
)


@pytest.fixture
def failed_candidate() -> DocumentProcessingCandidate:
    return DocumentProcessingCandidate(
        "drive-1",
        "item-1",
        "guide.docx",
        "general",
        "content-v1",
        DocumentProcessingState(
            active_content_version="content-v1",
            active_policy_version="policy-v1",
            last_attempt_content_version="content-v1",
            last_attempt_policy_version="policy-v1",
            last_outcome=ProcessingOutcome.FAILED,
        ),
    )


@pytest.mark.parametrize("statuses", [None, (ProcessingStatus.FAILED,)])
def test_failed_retry_preserves_processing_statuses(
    failed_candidate: DocumentProcessingCandidate,
    statuses: tuple[ProcessingStatus, ...] | None,
) -> None:
    request = DocumentIngestRequest(
        "group-1",
        "policy-v1",
        include=(
            IngestionDriveSelector("drive-1", paths=("general",), statuses=statuses),
        ),
    )

    selected = select_candidates((failed_candidate,), request)

    assert len(selected) == 1
    candidate, selection = selected[0]
    assert candidate == failed_candidate
    assert set(selection.statuses) == {
        ProcessingStatus.FAILED,
        ProcessingStatus.UNCHANGED,
    }


def test_failed_status_exclusion_blocks_default_retry(
    failed_candidate: DocumentProcessingCandidate,
) -> None:
    request = DocumentIngestRequest(
        "group-1",
        "policy-v1",
        include=(IngestionDriveSelector("drive-1", depth=2),),
        exclude=(
            IngestionDriveSelector(
                "drive-1", paths=("general",), statuses=(ProcessingStatus.FAILED,)
            ),
        ),
    )

    assert select_candidates((failed_candidate,), request) == ()


@pytest.mark.parametrize(
    ("last_outcome", "is_selected"),
    [(ProcessingOutcome.FAILED, False), (ProcessingOutcome.SUCCEEDED, True)],
)
def test_exact_file_exclusion_applies_only_to_matching_processing_status(
    failed_candidate: DocumentProcessingCandidate,
    last_outcome: ProcessingOutcome,
    is_selected: bool,
) -> None:
    assert failed_candidate.state is not None
    candidate = replace(
        failed_candidate,
        state=replace(failed_candidate.state, last_outcome=last_outcome),
    )
    request = DocumentIngestRequest(
        "group-1",
        "policy-v1",
        include=(
            IngestionDriveSelector(
                "drive-1",
                statuses=(ProcessingStatus.FAILED, ProcessingStatus.UNCHANGED),
                depth=2,
            ),
        ),
        exclude=(
            IngestionDriveSelector(
                "drive-1",
                paths=("general/guide.docx",),
                statuses=(ProcessingStatus.FAILED,),
            ),
        ),
    )

    selected = select_candidates((candidate,), request)

    assert bool(selected) is is_selected
    if selected:
        assert selected[0][1].statuses == (ProcessingStatus.UNCHANGED,)


@pytest.mark.parametrize(
    ("extensions", "is_selected"),
    [(("pdf",), False), (("docx",), True)],
)
def test_exact_file_include_respects_extension_filter(
    failed_candidate: DocumentProcessingCandidate,
    extensions: tuple[str, ...],
    is_selected: bool,
) -> None:
    candidate = replace(failed_candidate, state=None)
    request = DocumentIngestRequest(
        "group-1",
        "policy-v1",
        include=(
            IngestionDriveSelector(
                "drive-1",
                paths=("general/guide.docx",),
                extensions=extensions,
            ),
        ),
    )

    assert bool(select_candidates((candidate,), request)) is is_selected


@pytest.mark.parametrize(
    ("policy_version", "is_selected"),
    [("policy-v1", False), ("policy-v2", True)],
)
def test_policy_revision_selects_unchanged_source_content(
    policy_version: str, is_selected: bool
) -> None:
    candidate = DocumentProcessingCandidate(
        "drive-1",
        "item-1",
        "guide.docx",
        "",
        "content-v1",
        DocumentProcessingState(
            active_content_version="content-v1",
            active_policy_version="policy-v1",
            last_outcome=ProcessingOutcome.SUCCEEDED,
        ),
    )
    request = DocumentIngestRequest("group-1", policy_version)

    selection = select_ingest_file(candidate, request)

    assert (selection is not None) is is_selected
    if selection is not None:
        assert selection.statuses == (ProcessingStatus.OUTDATED,)
        assert selection.source_content_version == "content-v1"
        assert selection.processing_policy_version == "policy-v2"


def test_changed_path_selection_includes_deferred_unchanged_source_content() -> None:
    candidate = DocumentProcessingCandidate(
        "drive-1",
        "item-1",
        "guide.docx",
        "general",
        "content-v1",
        DocumentProcessingState(is_deferred=True),
    )
    original_request = DocumentIngestRequest(
        "group-1",
        "policy-v1",
        include=(IngestionDriveSelector("drive-1", paths=("other",)),),
    )
    expanded_request = DocumentIngestRequest(
        "group-1",
        "policy-v1",
        include=(IngestionDriveSelector("drive-1", paths=("general",)),),
    )

    assert select_ingest_file(candidate, original_request) is None
    selection = select_ingest_file(candidate, expanded_request)

    assert selection is not None
    assert set(selection.statuses) == {ProcessingStatus.NEW, ProcessingStatus.DEFERRED}
    assert selection.source_content_version == "content-v1"


@pytest.mark.parametrize(("ancestor_depth", "is_selected"), [(1, False), (3, True)])
def test_status_inheritance_requires_ancestor_depth_to_reach_candidate(
    ancestor_depth: int, is_selected: bool
) -> None:
    candidate = DocumentProcessingCandidate(
        "drive-1",
        "item-1",
        "guide.docx",
        "general/nested",
        "content-v1",
        DocumentProcessingState(
            active_content_version="content-v1",
            active_policy_version="policy-v1",
            last_outcome=ProcessingOutcome.SUCCEEDED,
        ),
    )
    request = DocumentIngestRequest(
        "group-1",
        "policy-v1",
        include=(
            IngestionDriveSelector(
                "drive-1",
                statuses=(ProcessingStatus.UNCHANGED,),
                depth=ancestor_depth,
            ),
            IngestionDriveSelector("drive-1", paths=("general",), depth=2),
        ),
    )

    selection = select_ingest_file(candidate, request)

    assert (selection is not None) is is_selected
    if selection is not None:
        assert selection.statuses == (ProcessingStatus.UNCHANGED,)


def _candidate(
    drive_id: str,
    item_id: str,
    name: str,
    relative_path: str | None,
    *,
    state: DocumentProcessingState | None = None,
) -> DocumentProcessingCandidate:
    return DocumentProcessingCandidate(
        drive_id=drive_id,
        item_id=item_id,
        name=name,
        relative_path=relative_path,
        content_version="v1",
        state=state,
    )


def test_folder_selector_keeps_prefix_matching_for_nested_documents() -> None:
    candidates = (
        _candidate("drive-1", "root-file", "root.docx", "General"),
        _candidate("drive-1", "nested-file", "nested.docx", "General/testing"),
        _candidate("drive-1", "outside-file", "outside.docx", "Private"),
    )
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(IngestionDriveSelector(drive_id="drive-1", paths=("General",)),),
    )
    selected = select_candidates(candidates, request)
    completed = [candidate for candidate, _ in selected]
    assert [event.item_id for event in completed] == ["root-file"]


@pytest.mark.parametrize(
    ("depth", "expected_item_ids"), ((1, ["direct"]), (2, ["direct", "one-level"]))
)
def test_ingestion_depth_counts_files_below_the_selected_folder(
    depth: int, expected_item_ids: list[str]
) -> None:
    candidates = (
        _candidate("drive-1", "direct", "direct.docx", "General; docs"),
        _candidate("drive-1", "one-level", "one.docx", "General; docs/Policies"),
        _candidate(
            "drive-1", "two-levels", "two.docx", "General; docs/Policies/Archive"
        ),
        _candidate("drive-1", "outside", "outside.docx", "Private"),
    )
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(
            IngestionDriveSelector(
                drive_id="drive-1", paths=("General; docs",), depth=depth
            ),
        ),
    )
    selected = select_candidates(candidates, request)
    completed = [candidate for candidate, _ in selected]
    assert [event.item_id for event in completed] == expected_item_ids


def test_exact_file_include_is_not_limited_by_folder_depth() -> None:
    candidate = _candidate("drive-1", "target", "target.docx", "General/Policies")
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(
            IngestionDriveSelector(drive_id="drive-1", paths=("General",)),
            IngestionDriveSelector(
                drive_id="drive-1", paths=("General/Policies/target.docx",)
            ),
        ),
    )
    selected = select_candidates((candidate,), request)
    completed = [candidate for candidate, _ in selected]
    assert [event.item_id for event in completed] == ["target"]


def test_exact_file_outside_folder_include_is_selected_at_depth_one() -> None:
    candidates = (
        _candidate("drive-1", "folder-file", "folder.docx", "A"),
        _candidate("drive-1", "exact-file", "file.docx", "B/deep"),
        _candidate("drive-1", "sibling", "sibling.docx", "B/deep"),
    )
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(
            IngestionDriveSelector(drive_id="drive-1", paths=("A",)),
            IngestionDriveSelector(drive_id="drive-1", paths=("B/deep/file.docx",)),
        ),
    )
    selected = select_candidates(candidates, request)
    completed = [candidate for candidate, _ in selected]
    assert [event.item_id for event in completed] == ["folder-file", "exact-file"]


def test_exact_file_exclusion_still_blocks_a_folder_include() -> None:
    candidates = (
        _candidate("drive-1", "folder-file", "folder.docx", "B"),
        _candidate("drive-1", "excluded-file", "file.docx", "B/deep"),
    )
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(IngestionDriveSelector(drive_id="drive-1", paths=("B",)),),
        exclude=(
            IngestionDriveSelector(drive_id="drive-1", paths=("B/deep/file.docx",)),
        ),
    )
    selected = select_candidates(candidates, request)
    completed = [candidate for candidate, _ in selected]
    assert [event.item_id for event in completed] == ["folder-file"]


def test_depth_limited_folder_exclusion_blocks_explicit_file_include() -> None:
    candidate = _candidate("drive-1", "exact-file", "file.docx", "B/deep")
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(
            IngestionDriveSelector(drive_id="drive-1", paths=("B/deep/file.docx",)),
        ),
        exclude=(
            IngestionDriveSelector(drive_id="drive-1", paths=("B/deep",), depth=1),
        ),
    )
    selected = select_candidates((candidate,), request)
    assert selected == ()


def test_excluded_folder_still_wins_over_ingestion_depth() -> None:
    candidates = (
        _candidate("drive-1", "direct", "direct.docx", "General"),
        _candidate("drive-1", "excluded", "excluded.docx", "General/Private"),
    )
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(
            IngestionDriveSelector(drive_id="drive-1", paths=("General",), depth=2),
        ),
        exclude=(
            IngestionDriveSelector(
                drive_id="drive-1", paths=("General/Private",), depth=1
            ),
        ),
    )
    selected = select_candidates(candidates, request)
    completed = [candidate for candidate, _ in selected]
    assert [event.item_id for event in completed] == ["direct"]


def test_include_selector_depths_are_independent() -> None:
    candidates = (
        _candidate("drive-1", "a-direct", "direct.docx", "A"),
        _candidate("drive-1", "a-nested", "nested.docx", "A/sub"),
        _candidate("drive-1", "b-direct", "direct.docx", "B"),
        _candidate("drive-1", "b-nested", "nested.docx", "B/sub"),
    )
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(
            IngestionDriveSelector(drive_id="drive-1", paths=("A",), depth=1),
            IngestionDriveSelector(drive_id="drive-1", paths=("B",), depth=2),
        ),
    )
    selected = select_candidates(candidates, request)
    completed = [candidate for candidate, _ in selected]
    assert [event.item_id for event in completed] == [
        "a-direct",
        "b-direct",
        "b-nested",
    ]


def test_exclusion_depth_only_excludes_files_within_its_depth() -> None:
    candidates = (
        _candidate("drive-1", "direct", "direct.docx", "A/private"),
        _candidate("drive-1", "nested", "nested.docx", "A/private/deeper"),
    )
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(IngestionDriveSelector(drive_id="drive-1", paths=("A",), depth=3),),
        exclude=(
            IngestionDriveSelector(drive_id="drive-1", paths=("A/private",), depth=1),
        ),
    )
    selected = select_candidates(candidates, request)
    completed = [candidate for candidate, _ in selected]
    assert [event.item_id for event in completed] == ["nested"]


def test_unscoped_ingestion_depth_starts_at_the_drive_root() -> None:
    candidates = (
        _candidate("drive-1", "root", "root.docx", ""),
        _candidate("drive-1", "subfolder", "subfolder.docx", "Policies"),
    )
    request = DocumentIngestRequest("group-1", "policy-v1")
    selected = select_candidates(candidates, request)
    completed = [candidate for candidate, _ in selected]
    assert [event.item_id for event in completed] == ["root"]


def test_dotted_folder_name_keeps_folder_prefix_matching() -> None:
    candidates = (
        _candidate("drive-1", "inside", "intro.docx", "Guides.v2"),
        _candidate("drive-1", "nested", "setup.docx", "Guides.v2/Install"),
        _candidate("drive-1", "similar-prefix", "private.docx", "Guides.v2-old"),
    )
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(IngestionDriveSelector(drive_id="drive-1", paths=("Guides.v2",)),),
    )
    selected = select_candidates(candidates, request)
    completed = [candidate for candidate, _ in selected]
    assert [event.item_id for event in completed] == ["inside"]


def test_exact_file_exclusion_excludes_only_that_file() -> None:
    candidates = (
        _candidate("drive-1", "excluded", "testing.docx", "General"),
        _candidate("drive-1", "sibling", "other.docx", "General"),
    )
    request = DocumentIngestRequest(
        group_id="group-1",
        processing_policy_version="policy-v1",
        include=(IngestionDriveSelector(drive_id="drive-1", paths=("General",)),),
        exclude=(
            IngestionDriveSelector(drive_id="drive-1", paths=("General/testing.docx",)),
        ),
    )
    selected = select_candidates(candidates, request)
    completed = [candidate for candidate, _ in selected]
    assert [event.item_id for event in completed] == ["sibling"]
