from dataclasses import FrozenInstanceError

import pytest

from domain.models.base import PersistedRecord
from domain.models.documents.metadata_operation import (
    FailedDriveOutcome,
    InterruptedDriveOutcome,
    MetadataRefreshSummary,
    PublishedDriveOutcome,
    RefreshingDriveOutcome,
    SkippedDriveOutcome,
)
from domain.models.employee import EmployeeSyncFailureSummary
from domain.models.ubwfris import UbwfrisFailureSummary, UbwfrisSuccessSummary
from infrastructure.postgres.json_serialization import record_to_json


def test_ubwfris_summary_keeps_success_json_shape() -> None:
    summary = UbwfrisSuccessSummary(
        total_rows=8,
        processed_rows=8,
        invalid_rows=0,
        invalid_row_numbers=(),
        created_rows=8,
    )

    assert record_to_json(summary) == {
        "total_rows": 8,
        "processed_rows": 8,
        "created_rows": 8,
        "invalid_rows": 0,
        "invalid_row_numbers": [],
    }


def test_ubwfris_summary_keeps_failure_json_shape() -> None:
    summary = UbwfrisFailureSummary(
        total_rows=4,
        processed_rows=4,
        invalid_rows=1,
        invalid_row_numbers=(4,),
        staged_rows=2,
        validated_rows=3,
        published_rows=0,
        reason="Workbook contains invalid rows",
    )

    assert record_to_json(summary) == {
        "total_rows": 4,
        "processed_rows": 4,
        "staged_rows": 2,
        "validated_rows": 3,
        "published_rows": 0,
        "invalid_rows": 1,
        "invalid_row_numbers": [4],
        "reason": "Workbook contains invalid rows",
    }


def test_metadata_refresh_summary_keeps_failure_json_shape() -> None:
    summary = MetadataRefreshSummary(
        processed_count=2,
        skipped_drive_ids=("restricted-drive",),
        source_status=403,
        reason="Drive is not accessible",
        failed_drive_id="failed-drive",
    )

    assert record_to_json(summary) == {
        "processed_count": 2,
        "skipped_drive_ids": ["restricted-drive"],
        "source_status": 403,
        "reason": "Drive is not accessible",
        "failed_drive_id": "failed-drive",
    }


def test_employee_sync_failure_summary_keeps_json_shape() -> None:
    summary = EmployeeSyncFailureSummary(
        processed_count=3,
        total_count=5,
        available_count=4,
        created_count=1,
        updated_count=1,
        unchanged_count=1,
        published=False,
        reason="Employee source is unavailable",
    )

    assert record_to_json(summary) == {
        "processed_count": 3,
        "total_count": 5,
        "available_count": 4,
        "created_count": 1,
        "updated_count": 1,
        "unchanged_count": 1,
        "published": False,
        "reason": "Employee source is unavailable",
    }


@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        (
            RefreshingDriveOutcome(processed_count=0),
            {"processed_count": 0, "status": "refreshing"},
        ),
        (
            PublishedDriveOutcome(metadata_run_id="run-1", processed_count=4),
            {
                "metadata_run_id": "run-1",
                "processed_count": 4,
                "status": "published",
            },
        ),
        (
            FailedDriveOutcome(
                failure_code="metadata.source_error",
                detail="Metadata source request failed",
                processed_count=3,
            ),
            {
                "failure_code": "metadata.source_error",
                "detail": "Metadata source request failed",
                "processed_count": 3,
                "status": "failed",
            },
        ),
        (
            SkippedDriveOutcome(
                failure_code="metadata.drive_not_accessible",
                detail="Drive is not accessible",
                processed_count=0,
            ),
            {
                "failure_code": "metadata.drive_not_accessible",
                "detail": "Drive is not accessible",
                "processed_count": 0,
                "status": "skipped",
            },
        ),
        (
            InterruptedDriveOutcome(
                failure_code="request_interrupted", processed_count=2
            ),
            {
                "failure_code": "request_interrupted",
                "processed_count": 2,
                "status": "interrupted",
            },
        ),
    ],
)
def test_drive_outcome_keeps_status_specific_json_shape(
    outcome: PersistedRecord, expected: dict[str, object]
) -> None:
    assert record_to_json(outcome) == expected


def test_operation_summaries_are_frozen() -> None:
    summary = MetadataRefreshSummary(processed_count=1)
    attribute_name = "processed_count"

    with pytest.raises(FrozenInstanceError):
        setattr(summary, attribute_name, 2)
