import asyncio
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from typing import cast

import pytest
from psycopg_pool import AsyncConnectionPool
from typedb.driver import TransactionType

from domain.models.ubwfris import IbRow
from infrastructure.employees.directory import EmployeeDirectoryTypeDb
from infrastructure.employees.store.profile_publication import (
    EmployeeProfilePublicationTypeDb,
)
from infrastructure.shared.typedb.client import TypeDbClient
from infrastructure.shared.typedb.query import rows
from infrastructure.ubwfris.store.workbook_graph import (
    UbwfrisResolvedRow,
    WorkbookGraphTypeDb,
)


@pytest.fixture
def ib_row() -> IbRow:
    return IbRow(
        row_number=1,
        project_id="publication-project",
        project_name="Synthetic Project",
        employee_name="Synthetic Employee",
        budgeted_hours=Decimal(40),
        projected_hours=Decimal(32),
        booked_hours=Decimal(8),
        period=202612,
        remaining_hours=Decimal(24),
        cost_center="publication-cost-center",
    )


@pytest.mark.anyio
async def test_workbook_publication_keeps_event_loop_responsive(
    _reset_typedb: None,
    postgres_pool: AsyncConnectionPool,
    ib_row: IbRow,
) -> None:
    resolved = UbwfrisResolvedRow(row=ib_row, employee=None)
    publication_yielded = asyncio.Event()
    asyncio.get_running_loop().call_soon(publication_yielded.set)

    with closing(TypeDbClient()) as typedb_client:
        directory = EmployeeDirectoryTypeDb(typedb_client, postgres_pool)
        employee_profiles = EmployeeProfilePublicationTypeDb(
            typedb_client, postgres_pool, directory
        )
        graph = WorkbookGraphTypeDb(typedb_client, directory, employee_profiles)
        resolutions, profiles = await graph.publish_workbook(
            "ib", "responsive-workbook", [resolved]
        )

        assert publication_yielded.is_set()
        facts = cast(list[dict[str, str]], resolutions[ib_row.row_number]["facts"])
        declaration_id = next(
            fact["id"] for fact in facts if fact["type"] == "ib_hours_declaration"
        )
        assert profiles == []
        assert await graph.has_workbook("ib", declaration_id)
        assert await graph.publish_workbook(
            "ib", "responsive-workbook", [resolved]
        ) == ({}, [])
        with typedb_client.sync_transaction(TransactionType.READ) as transaction:
            declarations = list(
                rows(
                    transaction,
                    """match $declaration isa ib_hours_declaration,
                      has booked_hours $booked;
                    select $declaration, $booked;""",
                )
            )
            assert len(declarations) == 1
            booked = declarations[0].get("booked")
            assert booked is not None
            assert booked.as_attribute().get_decimal() == Decimal(8)


@pytest.mark.anyio
async def test_ib_publication_preserves_row_roles_names_and_provenance(
    _reset_typedb: None,
    postgres_pool: AsyncConnectionPool,
    ib_row: IbRow,
) -> None:
    workbook_rows = [
        ib_row,
        replace(
            ib_row,
            row_number=2,
            employee_name="Another Employee",
            project_name="Updated Project Name",
            booked_hours=Decimal(16),
        ),
        replace(
            ib_row,
            row_number=3,
            project_id="another-project",
            project_name="Another Project",
            cost_center="another-cost-center",
            booked_hours=Decimal(24),
        ),
    ]
    with closing(TypeDbClient()) as typedb_client:
        directory = EmployeeDirectoryTypeDb(typedb_client, postgres_pool)
        employee_profiles = EmployeeProfilePublicationTypeDb(
            typedb_client, postgres_pool, directory
        )
        graph = WorkbookGraphTypeDb(typedb_client, directory, employee_profiles)
        resolutions, profiles = await graph.publish_workbook(
            "ib",
            "multirow-workbook",
            [UbwfrisResolvedRow(row=row, employee=None) for row in workbook_rows],
        )
        facts_by_row = {
            number: cast(list[dict[str, str]], resolution["facts"])
            for number, resolution in resolutions.items()
        }
        with typedb_client.sync_transaction(TransactionType.READ) as transaction:
            declarations = list(
                rows(
                    transaction,
                    """given $number: integer, $declaration_id: string, $observation_id: string;
                    match
                    $declaration isa ib_hours_declaration, has graph_fact_id == $declaration_id,
                      links (person: $person, project: $project, cost_center: $cost),
                      has booked_hours $booked;
                    $person has display_name $employee;
                    $project has project_id_ubwfris $project_id, has name $canonical;
                    $cost has cost_center_id_ubwfris $cost_id;
                    $observation isa project_name_observation, has graph_fact_id == $observation_id,
                      links (project: $project), has name $observed;
                    select $number, $employee, $project_id, $canonical, $observed, $cost_id, $booked;""",
                    [
                        {
                            "number": row.row_number,
                            "declaration_id": next(
                                fact["id"]
                                for fact in facts_by_row[row.row_number]
                                if fact["type"] == "ib_hours_declaration"
                            ),
                            "observation_id": next(
                                fact["id"]
                                for fact in facts_by_row[row.row_number]
                                if fact["type"] == "project_name_observation"
                            ),
                        }
                        for row in workbook_rows
                    ],
                )
            )
            assert len(declarations) == 3
            actual_rows: dict[int, tuple[str, ...]] = {}
            for declaration in declarations:
                number = declaration.get("number")
                assert number is not None
                values: list[str] = []
                for name in (
                    "employee",
                    "project_id",
                    "canonical",
                    "observed",
                    "cost_id",
                ):
                    value = declaration.get(name)
                    assert value is not None
                    values.append(value.as_attribute().get_string())
                booked = declaration.get("booked")
                assert booked is not None
                values.append(str(booked.as_attribute().get_decimal()))
                row_number = number.try_get_value()
                assert isinstance(row_number, int)
                actual_rows[row_number] = tuple(values)
            assert actual_rows == {
                row.row_number: (
                    row.employee_name,
                    row.project_id,
                    ib_row.project_name
                    if row.project_id == ib_row.project_id
                    else row.project_name,
                    row.project_name,
                    row.cost_center,
                    str(row.booked_hours),
                )
                for row in workbook_rows
            }
        assert profiles == []
        assert sum(len(facts) for facts in facts_by_row.values()) == 15
        assert {
            (fact["type"], number)
            for number, facts in facts_by_row.items()
            for fact in facts
        } == {
            (kind, row.row_number)
            for kind in (
                "person",
                "project",
                "cost_center",
                "project_name_observation",
                "ib_hours_declaration",
            )
            for row in workbook_rows
        }
