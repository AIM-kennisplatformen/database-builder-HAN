from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from dataclasses import dataclass, fields, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO
from typing import ClassVar, Protocol, Self, cast, override
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.cell import column_index_from_string, get_column_letter
from openpyxl.utils.datetime import from_excel  # pyright: ignore[reportUnknownVariableType]
from openpyxl.workbook import Workbook

from domain.exceptions.ubwfris_ingest_errors import InvalidWorkbook
from domain.models.ubwfris import UbwfrisRow, UbwfrisWorkbook
from domain.ports.ubwfris.ubwfris_parser import ParsedUbwfrisRow, UbwfrisParser

_MAX_HEADER_SCAN_ROWS = 20


class _Worksheet(Protocol):
    def iter_rows(
        self, min_row: int = 1, *, values_only: bool = False
    ) -> Iterator[tuple[object, ...]]: ...


def is_blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def parse_required_text(value: object) -> str:
    if is_blank(value):
        raise ValueError("Required cell is empty")
    return str(value).strip()


def parse_decimal(value: object) -> Decimal:
    if is_blank(value) or isinstance(value, bool):
        raise ValueError("Invalid numeric value")
    number = Decimal(str(value))
    if not number.is_finite():
        raise ValueError("Numeric value is not finite")
    return number


def parse_integer(value: object) -> int:
    number = parse_decimal(value)
    if number != number.to_integral_value():
        raise ValueError("Value is not an integer")
    return int(number)


def parse_optional_integer(value: object) -> int | None:
    return None if is_blank(value) else parse_integer(value)


def parse_registration_date(value: object, *, epoch: datetime) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, int | float) and not isinstance(value, bool):
        converted = from_excel(value, epoch)  # pyright: ignore[reportUnknownVariableType]
        if isinstance(converted, datetime):
            return converted.date()
    raise ValueError("Registration date is invalid")


@dataclass(frozen=True)
class ExcelColumn[T]:
    header: str
    parse: Callable[[object], T]
    letter: str = ""
    occurrence: int = 0
    fallback_header: str | None = None

    @property
    def index(self) -> int:
        return column_index_from_string(self.letter) - 1

    def read(self, values: tuple[object, ...]) -> T:
        return self.parse(values[self.index])

    def resolve(self, occurrences: dict[str, list[int]]) -> Self | None:
        matches = occurrences.get(self.header, [])
        if len(matches) > self.occurrence:
            return replace(self, letter=get_column_letter(matches[self.occurrence] + 1))
        elif self.fallback_header and (
            fallback := occurrences.get(self.fallback_header)
        ):
            return replace(self, letter=get_column_letter(fallback[0] + 1))
        return None


@dataclass(frozen=True)
class ExcelSchema:
    @classmethod
    def resolve(cls, occurrences: dict[str, list[int]]) -> Self | None:
        resolved: dict[str, object] = {}
        for field in fields(cls):
            column = field.default
            if not isinstance(column, ExcelColumn):
                raise TypeError(
                    f"{cls.__name__}.{field.name} must default to ExcelColumn"
                )
            column = cast(ExcelColumn[object], column)
            matched = column.resolve(occurrences)
            if matched is None:
                return None
            resolved[field.name] = matched
        return cls(**resolved)

    def indices(self) -> tuple[int, ...]:
        indices: list[int] = []
        for field in fields(self):
            column = cast(object, getattr(self, field.name))
            if not isinstance(column, ExcelColumn):
                raise TypeError(
                    f"{type(self).__name__}.{field.name} must be an ExcelColumn"
                )
            indices.append(cast(ExcelColumn[object], column).index)
        return tuple(indices)


class UbwfrisExcelParser[T: UbwfrisRow, S: ExcelSchema](UbwfrisParser[T], ABC):
    """Share workbook parsing behavior between IB and RHA parsers."""

    _missing_headers_error: ClassVar[str]

    @override
    def parse_ubwfris_rows(
        self, workbook: UbwfrisWorkbook[T]
    ) -> list[ParsedUbwfrisRow[T]]:
        source = self._open_workbook(workbook)
        try:
            sheet, header_row, columns = self._find_sheet(source)
            indices = columns.indices()
            data_rows = sheet.iter_rows(min_row=header_row + 1, values_only=True)
            total_rows = sum(
                self._has_populated_values(values, indices) for values in data_rows
            )
            parsed_rows: list[ParsedUbwfrisRow[T]] = []
            for row_number, values in enumerate(
                sheet.iter_rows(min_row=header_row + 1, values_only=True),
                start=header_row + 1,
            ):
                if not self._has_populated_values(values, indices):
                    continue
                try:
                    row = self._parse_row(values, columns, row_number, source.epoch)
                except IndexError, InvalidOperation, TypeError, ValueError:
                    parsed_rows.append(ParsedUbwfrisRow(None, row_number, total_rows))
                    continue
                parsed_rows.append(ParsedUbwfrisRow(row, row_number, total_rows))
            return parsed_rows
        finally:
            source.close()

    @classmethod
    @abstractmethod
    def _schema_type(cls) -> type[S]:
        """Return the column schema for this workbook format."""

    @abstractmethod
    def _parse_row(
        self,
        values: tuple[object, ...],
        columns: S,
        row_number: int,
        epoch: datetime,
    ) -> T:
        """Parse one row using this format's resolved column schema."""

    def _find_sheet(self, source: Workbook) -> tuple[_Worksheet, int, S]:
        schema_type = self._schema_type()
        for sheet in source.worksheets:
            for row_number, values in enumerate(
                sheet.iter_rows(values_only=True), start=1
            ):
                if row_number > _MAX_HEADER_SCAN_ROWS:
                    break
                occurrences = self._header_occurrences(values)
                if (columns := schema_type.resolve(occurrences)) is not None:
                    return cast(_Worksheet, cast(object, sheet)), row_number, columns
        raise InvalidWorkbook(self._missing_headers_error)

    @staticmethod
    def _header_occurrences(values: tuple[object, ...]) -> dict[str, list[int]]:
        occurrences: dict[str, list[int]] = {}
        for index, value in enumerate(values):
            if isinstance(value, str):
                occurrences.setdefault(value.strip(), []).append(index)
        return occurrences

    @staticmethod
    def _open_workbook(workbook: UbwfrisWorkbook[T]) -> Workbook:
        try:
            return load_workbook(
                BytesIO(workbook.file),
                read_only=False,
                data_only=True,
                keep_links=False,
            )
        except (BadZipFile, KeyError, OSError, TypeError, ValueError) as exc:
            raise InvalidWorkbook(
                "The upload is not a readable Excel workbook"
            ) from exc

    @staticmethod
    def _has_populated_values(
        values: tuple[object, ...], indices: tuple[int, ...]
    ) -> bool:
        return any(
            index < len(values) and not is_blank(values[index]) for index in indices
        )
