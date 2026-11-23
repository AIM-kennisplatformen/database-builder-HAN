import asyncio
from datetime import date
from io import BytesIO

import pytest
from openpyxl import Workbook
from openpyxl.utils.datetime import CALENDAR_MAC_1904

from domain.models.ubwfris import RhaRow, UbwfrisWorkbook
from infrastructure.excel.ubwfris.rha_parser import UbwfrisRhaExcelParser

RHA_HEADERS = (
    "Medewerker Nummer",
    "Naam Medewerker",
    "Projectmanager",
    "Project",
    "Status Project",
    "Projectnaam",
    "Deelproject",
    "Status Deelproject",
    "Deelprojectnaam",
    "Kostenplaats",
    "Registratiedatum",
    "Uren",
    "Projecttype",
    "Parttime %",
    "Hoofdafdeling",
    "Academie",
    "Hoofdafdeling Naam",
    "Aanstellingskostenplaats",
    "Aanstellingskostenplaats",
)


def _rha_workbook_bytes(registration_date: object, *, use_1904_epoch: bool) -> bytes:
    workbook = Workbook()
    if use_1904_epoch:
        workbook.epoch = CALENDAR_MAC_1904
    sheet = workbook.active
    assert sheet is not None
    sheet.append(list(RHA_HEADERS))
    sheet.append(
        [
            "1001",
            "Ada Lovelace",
            "Grace Hopper",
            "P-1",
            "Active",
            "Project One",
            "SP-1",
            "Active",
            "Subproject One",
            "CC-1",
            registration_date,
            8.5,
            "Research",
            80,
            "Department",
            "Academy",
            "Department Name",
            "Old employment center",
            "Current employment center",
        ]
    )
    if isinstance(registration_date, int):
        sheet.cell(row=2, column=11).number_format = "General"
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


@pytest.mark.parametrize(
    ("registration_date", "use_1904_epoch", "expected_date"),
    [
        (date(2023, 3, 15), False, date(2023, 3, 15)),
        (10, True, date(1904, 1, 11)),
    ],
)
def test_rha_parser_reads_date_objects_and_excel_serials(
    registration_date: object, use_1904_epoch: bool, expected_date: date
) -> None:
    async def collect():
        return [
            item
            async for item in UbwfrisRhaExcelParser().stream_ubwfris_rows(
                UbwfrisWorkbook[RhaRow](
                    _rha_workbook_bytes(
                        registration_date, use_1904_epoch=use_1904_epoch
                    )
                )
            )
        ]

    parsed = asyncio.run(collect())

    assert len(parsed) == 1
    assert parsed[0].row is not None
    assert parsed[0].row.registration_date == expected_date
