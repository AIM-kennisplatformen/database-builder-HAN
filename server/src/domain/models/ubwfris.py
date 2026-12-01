"""UBWFRIS workbook rows and ingest progress."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from domain.models.base import PersistedRecord


@dataclass(frozen=True)
class UbwfrisWorkbook[T: UbwfrisRow]:
    file: bytes


@dataclass(frozen=True)
class UbwfrisIngestRequest[T: UbwfrisRow]:
    workbook: UbwfrisWorkbook[T]


class UbwfrisIngestStatus(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass(frozen=True)
class UbwfrisIngestResult:
    status: UbwfrisIngestStatus
    total_rows: int
    processed_rows: int
    created_rows: int
    skipped_row_count: int
    skipped_row_numbers: tuple[int, ...]
    error: str | None = None


@dataclass(frozen=True)
class UbwfrisImportSummary(PersistedRecord):
    total_rows: int
    processed_rows: int
    skipped_rows: int
    skipped_row_numbers: tuple[int, ...]


@dataclass(frozen=True)
class UbwfrisSuccessSummary(UbwfrisImportSummary):
    created_rows: int


@dataclass(frozen=True)
class UbwfrisFailureSummary(UbwfrisImportSummary):
    staged_rows: int
    validated_rows: int
    published_rows: int
    reason: str


@dataclass(frozen=True)
class UbwfrisDomainIds(PersistedRecord):
    snapshot_id: str
    row_type: Literal["ib", "rha"]


type UbwfrisRow = IbRow | RhaRow


@dataclass(frozen=True)
class IbRow:
    row_number: int
    project_id: str
    project_name: str
    employee_name: str
    budgeted_hours: Decimal
    projected_hours: Decimal
    booked_hours: Decimal
    period: int
    remaining_hours: Decimal
    cost_center: str


@dataclass(frozen=True)
class RhaRow:
    row_number: int
    employee_number: str
    employee_name: str
    project_manager: str
    project_id: str
    project_status: str
    project_name: str
    subproject_id: str
    subproject_status: str
    subproject_name: str
    cost_center: str
    registration_date: date
    hours: Decimal
    project_type: str
    parttime_percentage: int | None
    main_department: str
    academy: str
    main_department_name: str
    employment_cost_center: str
    department: str
    department_name: str
    team_name: str
