from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from functools import partial
from typing import ClassVar, cast, override

from domain.models.ubwfris import RhaRow
from infrastructure.ubwfris.ubwfris_parser.excel import (
    ExcelColumn,
    ExcelSchema,
    UbwfrisExcelParser,
    parse_decimal,
    parse_optional_integer,
    parse_registration_date,
    parse_required_text,
)


def _registration_date_converter(value: object) -> Callable[[datetime], date]:
    return cast(
        Callable[[datetime], date],
        partial(_parse_registration_date_at_epoch, value),
    )


def _parse_registration_date_at_epoch(value: object, epoch: datetime) -> date:
    return parse_registration_date(value, epoch=epoch)


# ruff: noqa: RUF009
# ExcelColumn is frozen; schema resolution creates a replacement per workbook.
@dataclass(frozen=True)
class _RhaColumns(ExcelSchema):
    employee_number: ExcelColumn[str] = ExcelColumn(
        "Medewerker Nummer", parse_required_text
    )
    employee_name: ExcelColumn[str] = ExcelColumn(
        "Naam Medewerker", parse_required_text
    )
    project_manager: ExcelColumn[str] = ExcelColumn(
        "Projectmanager", parse_required_text
    )
    project_id: ExcelColumn[str] = ExcelColumn("Project", parse_required_text)
    project_status: ExcelColumn[str] = ExcelColumn(
        "Status Project", parse_required_text
    )
    project_name: ExcelColumn[str] = ExcelColumn("Projectnaam", parse_required_text)
    subproject_id: ExcelColumn[str] = ExcelColumn("Deelproject", parse_required_text)
    subproject_status: ExcelColumn[str] = ExcelColumn(
        "Status Deelproject", parse_required_text
    )
    subproject_name: ExcelColumn[str] = ExcelColumn(
        "Deelprojectnaam", parse_required_text
    )
    cost_center: ExcelColumn[str] = ExcelColumn("Kostenplaats", parse_required_text)
    registration_date: ExcelColumn[Callable[[datetime], date]] = ExcelColumn(
        "Registratiedatum", _registration_date_converter
    )
    hours: ExcelColumn[Decimal] = ExcelColumn("Uren", parse_decimal)
    project_type: ExcelColumn[str] = ExcelColumn("Projecttype", parse_required_text)
    parttime_percentage: ExcelColumn[int | None] = ExcelColumn(
        "Parttime %", parse_optional_integer
    )
    department: ExcelColumn[str] = ExcelColumn("Afdeling", parse_required_text)
    department_name: ExcelColumn[str] = ExcelColumn(
        "Afdeling Naam", parse_required_text
    )
    team_name: ExcelColumn[str] = ExcelColumn("Team Naam", parse_required_text)
    main_department: ExcelColumn[str] = ExcelColumn(
        "Hoofdafdeling", parse_required_text
    )
    academy: ExcelColumn[str] = ExcelColumn("Academie", parse_required_text)
    main_department_name: ExcelColumn[str] = ExcelColumn(
        "Hoofdafdeling Naam", parse_required_text
    )
    employment_cost_center: ExcelColumn[str] = ExcelColumn(
        "Aanstellingskostenplaats",
        parse_required_text,
        occurrence=1,
        fallback_header="Aanstellingskostenplaats,1",
    )


class UbwfrisRhaExcelParser(UbwfrisExcelParser[RhaRow, _RhaColumns]):
    """Parse RHA workbooks and report malformed data rows without stopping the stream."""

    _missing_headers_error: ClassVar[str] = "No worksheet has the required RHA headers"

    @classmethod
    @override
    def _schema_type(cls) -> type[_RhaColumns]:
        return _RhaColumns

    @override
    def _parse_row(
        self,
        values: tuple[object, ...],
        columns: _RhaColumns,
        row_number: int,
        epoch: datetime,
    ) -> RhaRow:
        return RhaRow(
            row_number=row_number,
            employee_number=columns.employee_number.read(values),
            employee_name=columns.employee_name.read(values),
            project_manager=columns.project_manager.read(values),
            project_id=columns.project_id.read(values),
            project_status=columns.project_status.read(values),
            project_name=columns.project_name.read(values),
            subproject_id=columns.subproject_id.read(values),
            subproject_status=columns.subproject_status.read(values),
            subproject_name=columns.subproject_name.read(values),
            cost_center=columns.cost_center.read(values),
            registration_date=columns.registration_date.read(values)(epoch),
            hours=columns.hours.read(values),
            project_type=columns.project_type.read(values),
            parttime_percentage=columns.parttime_percentage.read(values),
            department=columns.department.read(values),
            department_name=columns.department_name.read(values),
            team_name=columns.team_name.read(values),
            main_department=columns.main_department.read(values),
            academy=columns.academy.read(values),
            main_department_name=columns.main_department_name.read(values),
            employment_cost_center=columns.employment_cost_center.read(values),
        )
