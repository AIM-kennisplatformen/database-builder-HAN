from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import ClassVar, override

from domain.models.ubwfris import IbRow
from infrastructure.ubwfris.ubwfris_parser.excel import (
    ExcelColumn,
    ExcelSchema,
    UbwfrisExcelParser,
    parse_decimal,
    parse_integer,
    parse_required_text,
)


# ruff: noqa: RUF009
# ExcelColumn is frozen; schema resolution creates a replacement per workbook.
@dataclass(frozen=True)
class _IbColumns(ExcelSchema):
    project_id: ExcelColumn[str] = ExcelColumn("Project", parse_required_text)
    project_name: ExcelColumn[str] = ExcelColumn("Project (T)", parse_required_text)
    employee_name: ExcelColumn[str] = ExcelColumn("Medewerker (T)", parse_required_text)
    budgeted_hours: ExcelColumn[Decimal] = ExcelColumn("Begrote uren", parse_decimal)
    projected_hours: ExcelColumn[Decimal] = ExcelColumn("Prognose uren", parse_decimal)
    booked_hours: ExcelColumn[Decimal] = ExcelColumn(
        "werkelijk geboekte uren", parse_decimal
    )
    period: ExcelColumn[int] = ExcelColumn("Periode", parse_integer)
    remaining_hours: ExcelColumn[Decimal] = ExcelColumn(
        "Resterende uren", parse_decimal
    )
    cost_center: ExcelColumn[str] = ExcelColumn("Kpl", parse_required_text)


class UbwfrisIbExcelParser(UbwfrisExcelParser[IbRow, _IbColumns]):
    """Parse IB workbooks and report malformed data rows without stopping the stream."""

    _missing_headers_error: ClassVar[str] = "No worksheet has the required IB headers"

    @classmethod
    @override
    def _schema_type(cls) -> type[_IbColumns]:
        return _IbColumns

    @override
    def _parse_row(
        self,
        values: tuple[object, ...],
        columns: _IbColumns,
        row_number: int,
        epoch: datetime,
    ) -> IbRow:
        del epoch
        return IbRow(
            row_number=row_number,
            project_id=columns.project_id.read(values),
            project_name=columns.project_name.read(values),
            employee_name=columns.employee_name.read(values),
            budgeted_hours=columns.budgeted_hours.read(values),
            projected_hours=columns.projected_hours.read(values),
            booked_hours=columns.booked_hours.read(values),
            period=columns.period.read(values),
            remaining_hours=columns.remaining_hours.read(values),
            cost_center=columns.cost_center.read(values),
        )
