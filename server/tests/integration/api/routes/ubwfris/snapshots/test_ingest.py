from collections.abc import Iterator
from contextlib import closing
from datetime import date
from io import BytesIO
from typing import cast
from unittest.mock import create_autospec

import httpx
import pytest
from openpyxl import Workbook, load_workbook
from psycopg import AsyncConnection, sql
from psycopg_pool import AsyncConnectionPool
from typedb.api.answer.concept_row import ConceptRow
from typedb.driver import TransactionType
from vcr.cassette import Cassette

import infrastructure.ubwfris.store.typedb as workbook_writer_module
import main
from infrastructure.employees.directory import EmployeeDirectoryTypeDb
from infrastructure.employees.store.profile_publication import (
    EmployeeProfilePublicationTypeDb,
)
from infrastructure.employees.store.typedb import EmployeeWriterTypeDb
from infrastructure.shared.typedb.client import TypeDbClient
from infrastructure.shared.typedb.graph_ids import stable_graph_id
from infrastructure.ubwfris.store.workbook_graph import WorkbookGraphTypeDb


@pytest.mark.anyio
@pytest.mark.vcr("employee_source_name_matching.yaml", allow_playback_repeats=True)
@pytest.mark.default_cassette("me.yaml")
async def test_workbooks_link_stored_employees_by_given_name_and_surname(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    vcr: Cassette,
) -> None:
    synced = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    assert synced.status_code == 200
    assert "event: complete" in synced.text
    graph_request_count = vcr.play_count

    ib = await api_client.post(
        "/api/v1/ubwfris/snapshots/ib",
        files={
            "file": (
                "ib.xlsx",
                ib_workbook("  NOOR  Vries de  ", project_name="IB project title"),
            )
        },
    )
    assert ib.status_code == 200
    assert ib.json()["created_rows"] == 1

    rha = await api_client.post(
        "/api/v1/ubwfris/snapshots/rha",
        files={"file": ("rha.xlsx", rha_workbook("Noor Vries de", "Sam Vries de"))},
    )
    assert rha.status_code == 200
    assert rha.json()["created_rows"] == 1

    # Each upload authenticates its principal. Employee lookup stays local.
    assert vcr.play_count == graph_request_count + 2
    assert graph_values(
        "match $fact isa hours_declaration_ib, links ($person); "
        + "$person isa person; $identity isa account_link_microsoft, has external_id_microsoft $id; $identity links (microsoft_subject: $person); select $id;",
        "id",
    ) == {"employee-1"}
    assert graph_values(
        "match $fact isa hours_declaration_rha, links ($person); "
        + "$person isa person; $identity isa account_link_microsoft, has external_id_microsoft $id; $identity links (microsoft_subject: $person); select $id;",
        "id",
    ) == {"employee-1"}
    assert graph_values(
        "match $fact isa project_management, links ($person); "
        + "$person isa person; $identity isa account_link_microsoft, has external_id_microsoft $id; $identity links (microsoft_subject: $person); select $id;",
        "id",
    ) == {"employee-2"}
    assert graph_values(
        'match $identity isa account_link_microsoft, has external_id_microsoft "employee-1"; $identity links (microsoft_subject: $person); $person isa person, '
        + "has display_name $name; select $name;",
        "name",
    ) == {"Noor de Vries"}

    for response in (ib, rha):
        operation = await api_client.get(
            f"/api/v1/operations/{response.json()['operation_id']}"
        )
        assert operation.status_code == 200
        assert operation.json()["status"] == "complete"

    cursor = await postgres.execute("SELECT COUNT(*) FROM ubwfris_ib_rows")
    assert await cursor.fetchone() == (1,)
    cursor = await postgres.execute("SELECT COUNT(*) FROM ubwfris_rha_rows")
    assert await cursor.fetchone() == (1,)

    assert graph_values(
        "match $project isa project, has project_id_ubwfris $id; select $id;", "id"
    ) == {"P-1", "SP-1"}
    assert graph_values(
        "given $project_code: string; match $project isa project, has project_id_ubwfris == $project_code; "
        + "$project has project_name $name; "
        + "select $name;",
        "name",
        {"project_code": "P-1"},
    ) == {"IB project title"}
    for response, declaration, table in (
        (ib, "hours_declaration_ib", "ubwfris_ib_rows"),
        (rha, "hours_declaration_rha", "ubwfris_rha_rows"),
    ):
        cursor = await postgres.execute(
            """SELECT fact_id FROM workbook_fact_support
               WHERE source_type = %s AND source_id = %s
                 AND row_number = 2 AND fact_type = %s""",
            (
                f"ubwfris.{response.json()['row_type']}",
                response.json()["snapshot_id"],
                declaration,
            ),
        )
        assert {row[0] for row in await cursor.fetchall()} == graph_values(
            f"match $fact isa {declaration}, has provenance_id $id; select $id;", "id"
        )
        cursor = await postgres.execute(
            sql.SQL(
                "SELECT resolution FROM {} WHERE snapshot_id = %s AND row_number = 2"
            ).format(sql.Identifier(table)),
            (response.json()["snapshot_id"],),
        )
        row = await cursor.fetchone()
        assert row is not None
        resolution = row[0]
        assert resolution["employee"] == {
            "status": "matched",
            "person_id": stable_graph_id("person", "microsoft_graph", "employee-1"),
        }
        if declaration == "hours_declaration_rha":
            assert resolution["manager"] == {
                "status": "matched",
                "person_id": stable_graph_id("person", "microsoft_graph", "employee-2"),
            }
        else:
            assert "manager" not in resolution
        assert {
            "type": declaration,
            "id": stable_graph_id(
                declaration,
                response.json()["row_type"],
                response.json()["snapshot_id"],
                2,
            ),
        } in resolution["facts"]
    cursor = await postgres.execute(
        "SELECT COUNT(*) FROM graph_provenance WHERE source_type LIKE 'ubwfris.%'"
    )
    assert await cursor.fetchone() == (0,)
    cursor = await postgres.execute(
        """SELECT to_regclass('ubwfris_ib_rows_staging'),
                  to_regclass('ubwfris_rha_rows_staging'),
                  to_regclass('graph_publication_intents')"""
    )
    assert await cursor.fetchone() == (None, None, None)
    person_ids = graph_values(
        "match $person isa person, has person_id $id; select $id;", "id"
    )
    deleted = await api_client.delete("/api/v1/employees/sync")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True}
    assert (
        graph_values("match $person isa person, has person_id $id; select $id;", "id")
        == person_ids
    )
    cursor = await postgres.execute(
        "SELECT COUNT(*) FROM graph_provenance WHERE source_type = 'microsoft_graph'"
    )
    assert await cursor.fetchone() == (0,)
    cursor = await postgres.execute(
        """SELECT DISTINCT fact_id FROM workbook_fact_support
           WHERE source_type IN ('ubwfris.ib', 'ubwfris.rha') AND fact_type = 'person'"""
    )
    assert {row[0] for row in await cursor.fetchall()} == person_ids
    registered_person_ids = graph_values(
        "match $fact isa hours_declaration_rha, links ($person); "
        + "$person isa person, has person_id $id; select $id;",
        "id",
    )
    assert len(registered_person_ids) == 1
    assert registered_person_ids <= person_ids
    assert graph_values(
        "match $identity isa account_link_microsoft, has external_id_microsoft $id; select $id;",
        "id",
    ) == {"employee-1", "employee-2"}
    assert (
        graph_values(
            "match $identity isa account_link_microsoft, has is_active $enabled, "
            + "has external_id_microsoft $id; select $id;",
            "id",
        )
        == set()
    )
    resynced = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    assert "event: complete" in resynced.text
    assert (
        graph_values("match $person isa person, has person_id $id; select $id;", "id")
        == person_ids
    )


@pytest.mark.anyio
@pytest.mark.vcr(
    "employee_lookup_inactive.yaml",
    "employee_source_name_matching.yaml",
    allow_playback_repeats=True,
)
@pytest.mark.default_cassette("me.yaml")
async def test_workbook_import_fetches_inactive_employee_once_and_reuses_stored_identity(
    api_client: httpx.AsyncClient,
    vcr: Cassette,
) -> None:
    response = await api_client.post(
        "/api/v1/ubwfris/snapshots/rha",
        files={"file": ("rha.xlsx", rha_workbook("Noor Vries de", "Noor Vries de"))},
    )
    assert response.status_code == 200
    assert response.json()["created_rows"] == 1
    assert vcr.play_count == 3
    assert graph_values(
        "match $identity isa account_link_microsoft, has external_id_microsoft $id, "
        + "has is_active false; select $id;",
        "id",
    ) == {"inactive-1"}
    for relation in ("hours_declaration_rha", "project_management"):
        assert graph_values(
            f"match $fact isa {relation}, links ($person); "
            + "$person isa person; $identity isa account_link_microsoft, has external_id_microsoft $id; $identity links (microsoft_subject: $person); select $id;",
            "id",
        ) == {"inactive-1"}

    second = await api_client.post(
        "/api/v1/ubwfris/snapshots/ib",
        files={"file": ("ib.xlsx", ib_workbook("Noor Vries de"))},
    )
    assert second.status_code == 200
    assert vcr.play_count == 4
    assert graph_values(
        "match $fact isa hours_declaration_ib, links ($person); "
        + "$person isa person; $identity isa account_link_microsoft, has external_id_microsoft $id; $identity links (microsoft_subject: $person); select $id;",
        "id",
    ) == {"inactive-1"}

    synced = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    assert synced.status_code == 200
    assert "event: complete" in synced.text
    assert graph_values(
        "match $identity isa account_link_microsoft, has external_id_microsoft $id, "
        + "has is_active false; select $id;",
        "id",
    ) == {"inactive-1"}


@pytest.mark.anyio
@pytest.mark.vcr("employee_lookup_ambiguous.yaml")
@pytest.mark.default_cassette("me.yaml")
@pytest.mark.parametrize(
    ("employee_name", "resolution_status"),
    [("Unknown Person", "unmatched"), ("Noor Vries de", "ambiguous")],
)
async def test_unmatched_and_ambiguous_names_preserve_workbook_facts(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    vcr: Cassette,
    employee_name: str,
    resolution_status: str,
) -> None:
    response = await api_client.post(
        "/api/v1/ubwfris/snapshots/rha",
        files={"file": ("rha.xlsx", rha_workbook(employee_name, "Noor Vries de"))},
    )
    assert response.status_code == 200
    assert response.json()["created_rows"] == 1
    assert graph_values(
        "match $fact isa hours_declaration_rha, links (person: $person); "
        + "$person isa person, has display_name $name; select $name;",
        "name",
    ) == {employee_name}
    assert (
        graph_values(
            "match $fact isa project_management, links (person: $person); "
            + "$person isa person, has person_id $id; select $id;",
            "id",
        )
        == set()
    )
    assert (
        graph_values(
            "match $identity isa account_link_microsoft, has external_id_microsoft $id; select $id;",
            "id",
        )
        == set()
    )
    assert graph_values(
        "match $identity isa account_link_ubwfris, has external_id_ubwfris $id; select $id;",
        "id",
    ) == {"E-1"}
    cursor = await postgres.execute(
        "SELECT resolution FROM ubwfris_rha_rows WHERE snapshot_id = %s AND row_number = 2",
        (response.json()["snapshot_id"],),
    )
    stored = await cursor.fetchone()
    assert stored is not None
    resolution = stored[0]
    person_ids = graph_values(
        "match $declaration isa hours_declaration_rha, links (person: $person); "
        + "$person has person_id $id; select $id;",
        "id",
    )
    assert len(person_ids) == 1
    assert resolution["employee"] == {
        "status": resolution_status,
        "person_id": next(iter(person_ids)),
    }
    assert resolution["manager"] == {"status": "ambiguous"}
    assert {
        "type": "hours_declaration_rha",
        "id": stable_graph_id(
            "hours_declaration_rha", "rha", response.json()["snapshot_id"], 2
        ),
    } in resolution["facts"]
    assert vcr.play_count == 2


@pytest.mark.anyio
@pytest.mark.vcr("employee_lookup_retry.yaml")
@pytest.mark.default_cassette("me.yaml")
async def test_lookup_failure_preserves_retry_of_same_workbook(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
) -> None:
    contents = ib_workbook("Noor Vries de")
    failed = await api_client.post(
        "/api/v1/ubwfris/snapshots/ib",
        files={"file": ("ib.xlsx", contents)},
    )
    assert failed.status_code == 503
    assert failed.json()["error"]["code"] == "ubwfris.employee_lookup_unavailable"
    assert (
        graph_values(
            "match $fact isa hours_declaration_ib, links (person: $person); $person has person_id $id; select $id;",
            "id",
        )
        == set()
    )

    cursor = await postgres.execute("SELECT COUNT(*) FROM ubwfris_ib_rows")
    assert await cursor.fetchone() == (0,)
    cursor = await postgres.execute("SELECT COUNT(*) FROM workbook_fact_support")
    assert await cursor.fetchone() == (0,)

    retried = await api_client.post(
        "/api/v1/ubwfris/snapshots/ib",
        files={"file": ("ib.xlsx", contents)},
    )
    assert retried.status_code == 200
    assert retried.json()["created_rows"] == 1
    assert graph_values(
        "match $fact isa hours_declaration_ib, links ($person); "
        + "$person isa person; $identity isa account_link_microsoft, has external_id_microsoft $id; $identity links (microsoft_subject: $person); select $id;",
        "id",
    ) == {"inactive-1"}


@pytest.mark.anyio
@pytest.mark.vcr("employee_lookup_ambiguous.yaml", allow_playback_repeats=True)
@pytest.mark.default_cassette("me.yaml")
async def test_workbook_only_person_gains_ubwfris_identity_and_reuses_it(
    api_client: httpx.AsyncClient,
) -> None:
    ib = await api_client.post(
        "/api/v1/ubwfris/snapshots/ib",
        files={"file": ("ib.xlsx", ib_workbook("Unknown Person"))},
    )
    assert ib.status_code == 200
    person_ids = graph_values(
        "match $person isa person, has person_id $id; select $id;", "id"
    )
    assert len(person_ids) == 1
    rha = await api_client.post(
        "/api/v1/ubwfris/snapshots/rha",
        files={"file": ("rha.xlsx", rha_workbook("Unknown Person", "Noor Vries de"))},
    )
    assert rha.status_code == 200
    assert (
        graph_values("match $person isa person, has person_id $id; select $id;", "id")
        == person_ids
    )
    assert (
        graph_values(
            "given $employee_number: string; match $identity isa account_link_ubwfris, "
            + "has external_id_ubwfris == $employee_number; "
            + "$identity links (ubwfris_subject: $person); "
            + "$person has person_id $id; select $id;",
            "id",
            {"employee_number": "E-1"},
        )
        == person_ids
    )
    renamed = await api_client.post(
        "/api/v1/ubwfris/snapshots/rha",
        files={
            "file": (
                "renamed.xlsx",
                rha_workbook("Updated Person", "Noor Vries de", project_code="P-2"),
            )
        },
    )
    assert renamed.status_code == 200
    assert (
        graph_values("match $person isa person, has person_id $id; select $id;", "id")
        == person_ids
    )
    assert (
        graph_values(
            "match $identity isa account_link_microsoft, has external_id_microsoft $id; select $id;",
            "id",
        )
        == set()
    )


@pytest.mark.anyio
@pytest.mark.vcr("employee_source_name_matching.yaml", allow_playback_repeats=True)
@pytest.mark.default_cassette("me.yaml")
@pytest.mark.parametrize(
    ("child_project_code", "department_code", "main_department_code"),
    [("P-1", "T-1", "D-1"), ("SP-1", "D-1", "D-1")],
)
async def test_project_and_organizational_hierarchies_are_independent(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    child_project_code: str,
    department_code: str,
    main_department_code: str,
) -> None:
    synced = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    assert "event: complete" in synced.text
    response = await api_client.post(
        "/api/v1/ubwfris/snapshots/rha",
        files={
            "file": (
                "rha.xlsx",
                rha_workbook(
                    "Noor Vries de",
                    "Sam Vries de",
                    child_project_code=child_project_code,
                    department_code=department_code,
                    main_department_code=main_department_code,
                    child_status="Closed",
                ),
            )
        },
    )
    assert response.status_code == 200
    assert graph_values(
        "match $registration isa hours_declaration_rha, links (booking_unit: $unit); "
        + "$unit has organizational_unit_id_ubwfris $id; select $id;",
        "id",
    ) == {department_code}
    assert graph_values(
        "match $parent isa project, has project_id_ubwfris $id; "
        + "(parent: $parent, child: $child) isa project_structure; select $id;",
        "id",
    ) == ({"P-1"} if child_project_code != "P-1" else set())
    assert graph_values(
        "match $registration isa hours_declaration_rha, links (main_department: $unit); "
        + "$unit has organizational_unit_id_ubwfris $id; select $id;",
        "id",
    ) == ({main_department_code} if main_department_code != department_code else set())
    assert graph_values(
        "given $code: string; match $project isa project, has project_id_ubwfris == $code, "
        + "has project_name $name; select $name;",
        "name",
        {"code": "P-1"},
    ) == {"Research project"}
    cursor = await postgres.execute(
        "SELECT resolution FROM ubwfris_rha_rows WHERE snapshot_id = %s",
        (response.json()["snapshot_id"],),
    )
    stored = await cursor.fetchone()
    assert stored is not None
    assert all(
        fact["type"] not in {"project_name_observation", "project_observation"}
        for fact in stored[0]["facts"]
    )
    assert graph_values(
        "match $registration isa hours_declaration_rha, has $attribute; $attribute isa! $type; "
        + "let $name = label($type); select $name;",
        "name",
    ) == {
        "registered_on",
        "registered_hours",
        "provenance_id",
    }


@pytest.mark.anyio
@pytest.mark.vcr("employee_source_name_matching.yaml", allow_playback_repeats=True)
@pytest.mark.default_cassette("me.yaml")
async def test_workbook_deletion_preserves_independent_project_facts(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
) -> None:
    synced = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    assert "event: complete" in synced.text
    ib = await api_client.post(
        "/api/v1/ubwfris/snapshots/ib",
        files={"file": ("ib.xlsx", ib_workbook("Noor Vries de"))},
    )
    assert ib.status_code == 200
    manager_ids = graph_values(
        'match $identity isa account_link_microsoft, has external_id_microsoft "employee-2"; '
        + "$identity links (microsoft_subject: $person); "
        + "$person has person_id $id; select $id;",
        "id",
    )
    assert len(manager_ids) == 1
    structure_id = stable_graph_id("project_structure", "P-1", "SP-1")
    management_id = stable_graph_id(
        "project_management", next(iter(manager_ids)), "P-1"
    )
    with (
        closing(TypeDbClient()) as typedb_client,
        typedb_client.sync_transaction(TransactionType.WRITE) as transaction,
    ):
        _ = transaction.query(
            "given $parent: string, $child: string, $manager: string, $structure_id: string, $management_id: string; "
            + "match $parent_project isa project, has project_id_ubwfris == $parent; "
            + "$identity isa account_link_microsoft, has external_id_microsoft == $manager; "
            + "$identity links (microsoft_subject: $person); "
            + "insert $child_project isa project, has project_id_ubwfris == $child, has project_name == $child; "
            + "$structure isa project_structure, has provenance_id == $structure_id, links (parent: $parent_project, child: $child_project); "
            + "$management isa project_management, has provenance_id == $management_id, links (person: $person, project: $parent_project);",
            given_rows=[
                {
                    "parent": "P-1",
                    "child": "SP-1",
                    "manager": "employee-2",
                    "structure_id": structure_id,
                    "management_id": management_id,
                }
            ],
        ).resolve()
        transaction.commit()
    await postgres.execute(
        """INSERT INTO graph_provenance
             (source_type, source_id, row_number, fact_type, fact_id)
           VALUES ('annotation', 'manual-manager', 0, 'project', 'SP-1'),
                  ('annotation', 'manual-manager', 0, 'project_structure', %s),
                  ('annotation', 'manual-manager', 0, 'project_management', %s)""",
        (structure_id, management_id),
    )
    rha = await api_client.post(
        "/api/v1/ubwfris/snapshots/rha",
        files={"file": ("rha.xlsx", rha_workbook("Noor Vries de", "Sam Vries de"))},
    )
    assert rha.status_code == 200
    deleted = await api_client.delete("/api/v1/ubwfris/snapshots/rha")
    assert deleted.status_code == 200
    assert graph_values(
        "match $fact isa hours_declaration_ib, links (project: $project); "
        + "$project has project_id_ubwfris $id; select $id;",
        "id",
    ) == {"P-1"}
    assert (
        graph_values(
            "match $fact isa hours_declaration_rha, links (project: $project); "
            + "$project has project_id_ubwfris $id; select $id;",
            "id",
        )
        == set()
    )
    assert graph_values(
        "given $fact_id: string; match $fact isa project_management, has provenance_id == $fact_id; "
        + "$fact links (project: $project); $project has project_id_ubwfris $id; select $id;",
        "id",
        {"fact_id": management_id},
    ) == {"P-1"}
    assert graph_values(
        "match (parent: $parent, child: $child) isa project_structure; "
        + "$child has project_id_ubwfris $id; select $id;",
        "id",
    ) == {"SP-1"}

    cursor = await postgres.execute(
        "SELECT COUNT(*) FROM workbook_fact_support WHERE source_type = 'ubwfris.rha'"
    )
    assert await cursor.fetchone() == (0,)
    cursor = await postgres.execute(
        "SELECT fact_id FROM graph_provenance WHERE source_type = 'annotation' AND source_id = 'manual-manager'"
    )
    assert {row[0] for row in await cursor.fetchall()} == {
        "SP-1",
        structure_id,
        management_id,
    }

    ib_deleted = await api_client.delete("/api/v1/ubwfris/snapshots/ib")
    assert ib_deleted.status_code == 200
    assert ib_deleted.json() == {"deleted": True}
    assert (
        graph_values(
            "match $fact isa hours_declaration_ib, has provenance_id $id; select $id;",
            "id",
        )
        == set()
    )
    cursor = await postgres.execute(
        "SELECT COUNT(*) FROM workbook_fact_support WHERE source_type = 'ubwfris.ib'"
    )
    assert await cursor.fetchone() == (0,)
    cursor = await postgres.execute(
        "SELECT COUNT(*) FROM ubwfris_snapshots WHERE row_type = 'ib'"
    )
    assert await cursor.fetchone() == (0,)


@pytest.mark.anyio
@pytest.mark.vcr("employee_source_name_matching.yaml", allow_playback_repeats=True)
@pytest.mark.default_cassette("me.yaml")
async def test_duplicate_workbook_import_preserves_first_family_provenance(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
) -> None:
    synced = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    assert "event: complete" in synced.text
    source = Workbook()
    initial = source.active
    assert initial is not None
    source.remove(initial)
    for sheet_name, contents in (
        ("IB", ib_workbook("Noor Vries de", project_name="IB project title")),
        ("RHA", rha_workbook("Noor Vries de", "Sam Vries de")),
    ):
        parsed = load_workbook(BytesIO(contents))
        source_sheet = parsed.active
        assert source_sheet is not None
        target = source.create_sheet(sheet_name)
        for values in source_sheet.iter_rows(values_only=True):
            target.append(values)
        parsed.close()
    output = BytesIO()
    source.save(output)
    source.close()
    contents = output.getvalue()
    ib = await api_client.post(
        "/api/v1/ubwfris/snapshots/ib", files={"file": ("mixed.xlsx", contents)}
    )
    rha = await api_client.post(
        "/api/v1/ubwfris/snapshots/rha", files={"file": ("mixed.xlsx", contents)}
    )
    assert ib.status_code == 200
    assert rha.status_code == 409
    assert rha.json()["error"]["code"] == "ubwfris.duplicate_upload"
    cursor = await postgres.execute(
        """SELECT fact_id FROM workbook_fact_support
           WHERE source_type = 'ubwfris.ib' AND source_id = %s
             AND fact_type = 'hours_declaration_ib'""",
        (ib.json()["snapshot_id"],),
    )
    assert {row[0] for row in await cursor.fetchall()} == graph_values(
        "match $fact isa hours_declaration_ib, has provenance_id $id; select $id;", "id"
    )
    cursor = await postgres.execute(
        "SELECT COUNT(*) FROM workbook_fact_support WHERE source_type = 'ubwfris.rha'"
    )
    assert await cursor.fetchone() == (0,)
    assert graph_values(
        "match $project isa project, has project_name $name; " + "select $name;",
        "name",
    ) == {"IB project title"}
    assert (
        graph_values(
            "match $fact isa hours_declaration_rha, links (project: $project); "
            + "$project has project_id_ubwfris $id; select $id;",
            "id",
        )
        == set()
    )


@pytest.mark.anyio
@pytest.mark.vcr("employee_source_name_matching.yaml", allow_playback_repeats=True)
@pytest.mark.default_cassette("me.yaml")
async def test_workbook_startup_recovers_graph_commit_before_postgres_completion(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    synced = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    assert "event: complete" in synced.text
    failed_completion = create_autospec(
        workbook_writer_module._complete_workbook,
        spec_set=True,
        side_effect=RuntimeError("Synthetic PostgreSQL finalization failure"),
    )
    with monkeypatch.context() as failure:
        failure.setattr(workbook_writer_module, "_complete_workbook", failed_completion)
        response = await api_client.post(
            "/api/v1/ubwfris/snapshots/ib",
            files={"file": ("ib.xlsx", ib_workbook("Noor Vries de"))},
        )
    assert response.status_code == 503
    assert failed_completion.await_count == 2
    snapshot_id = response.json()["snapshot_id"]
    operation_id = response.json()["operation_id"]
    declaration_ids = graph_values(
        "match $fact isa hours_declaration_ib, has provenance_id $id; select $id;", "id"
    )
    assert declaration_ids == {
        stable_graph_id("hours_declaration_ib", "ib", snapshot_id, 2)
    }
    cursor = await postgres.execute(
        "SELECT summary FROM operation_runs WHERE id = %s", (operation_id,)
    )
    pending = await cursor.fetchone()
    assert pending is not None
    summary = pending[0]
    assert summary["created_rows"] == 1
    cursor = await postgres.execute(
        "SELECT COUNT(*) FROM graph_provenance WHERE source_type = 'ubwfris.ib' AND source_id = %s",
        (snapshot_id,),
    )
    assert await cursor.fetchone() == (0,)
    cursor = await postgres.execute(
        """SELECT row_number, resolution FROM ubwfris_ib_rows
           WHERE snapshot_id = %s ORDER BY row_number""",
        (snapshot_id,),
    )
    stored_plan = await cursor.fetchall()
    assert len(stored_plan) == 1
    assert stored_plan[0][0] == 2
    assert stored_plan[0][1] is not None
    assert {"type": "hours_declaration_ib", "id": next(iter(declaration_ids))} in (
        stored_plan[0][1]["facts"]
    )

    pool = cast(AsyncConnectionPool, main.app.state.postgres_pool)
    with closing(TypeDbClient()) as typedb_client:
        directory = EmployeeDirectoryTypeDb(typedb_client, pool)
        profiles = EmployeeProfilePublicationTypeDb(typedb_client, pool, directory)
        graph = WorkbookGraphTypeDb(typedb_client, directory, profiles)
        employee_writer = EmployeeWriterTypeDb(pool, profiles)
        await workbook_writer_module.interrupt_ubwfris_imports(
            pool, graph, employee_writer.recover_publications
        )
        cursor = await postgres.execute(
            """SELECT row_number, fact_type, fact_id FROM workbook_fact_support
               WHERE source_type = 'ubwfris.ib' AND source_id = %s
               ORDER BY row_number, fact_type, fact_id""",
            (snapshot_id,),
        )
        evidence = await cursor.fetchall()
        assert len(evidence) == 4
        assert {row[1] for row in evidence} == {
            "person",
            "project",
            "cost_center",
            "hours_declaration_ib",
        }
        assert all(row[0] == 2 for row in evidence)
        assert len(evidence) == len(set(evidence))
        await workbook_writer_module.interrupt_ubwfris_imports(
            pool, graph, employee_writer.recover_publications
        )
    operation = await api_client.get(f"/api/v1/operations/{operation_id}")
    assert operation.status_code == 200
    assert operation.json()["status"] == "complete"
    assert operation.json()["failure_code"] is None
    assert operation.json()["summary"] == summary
    assert (
        graph_values(
            "match $fact isa hours_declaration_ib, has provenance_id $id; select $id;",
            "id",
        )
        == declaration_ids
    )
    cursor = await postgres.execute(
        """SELECT row_number, fact_type, fact_id FROM workbook_fact_support
           WHERE source_type = 'ubwfris.ib' AND source_id = %s
           ORDER BY row_number, fact_type, fact_id""",
        (snapshot_id,),
    )
    assert await cursor.fetchall() == evidence
    cursor = await postgres.execute(
        "SELECT status FROM ubwfris_snapshots WHERE row_type = 'ib' AND id = %s",
        (snapshot_id,),
    )
    assert await cursor.fetchone() == ("complete",)
    cursor = await postgres.execute(
        """SELECT row_number, resolution FROM ubwfris_ib_rows
           WHERE snapshot_id = %s ORDER BY row_number""",
        (snapshot_id,),
    )
    assert await cursor.fetchall() == stored_plan


def ib_workbook(employee_name: str, *, project_name: str = "Research project") -> bytes:
    return workbook(
        [
            "Project",
            "Project (T)",
            "Medewerker (T)",
            "Begrote uren",
            "Prognose uren",
            "werkelijk geboekte uren",
            "Periode",
            "Resterende uren",
            "Kpl",
        ],
        [["P-1", project_name, employee_name, 120, 100, 12, 202611, 108, "CC-1"]],
    )


def rha_workbook(
    employee_name: str,
    project_manager: str,
    *,
    project_code: str = "P-1",
    child_project_code: str = "SP-1",
    department_code: str = "T-1",
    main_department_code: str = "D-1",
    child_status: str = "Active",
) -> bytes:
    return workbook(
        [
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
            "Afdeling",
            "Afdeling Naam",
            "Team Naam",
            "Aanstellingskostenplaats,1",
        ],
        [
            [
                "E-1",
                employee_name,
                project_manager,
                project_code,
                "Active",
                "Research project",
                child_project_code,
                child_status,
                "Research subproject",
                "CC-1",
                date(2026, 11, 20),
                6.5,
                "Research",
                80,
                main_department_code,
                "Academy",
                "Research department",
                department_code,
                "Research team",
                "Research team",
                "CC-2",
            ]
        ],
    )


def workbook(headers: list[str], rows: list[list[object]]) -> bytes:
    source = Workbook()
    sheet = source.active
    assert sheet is not None
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    stream = BytesIO()
    source.save(stream)
    source.close()
    return stream.getvalue()


def graph_values(
    query: str, name: str, parameters: dict[str, object] | None = None
) -> set[str]:
    with (
        closing(TypeDbClient()) as typedb_client,
        typedb_client.sync_transaction(TransactionType.READ) as transaction,
    ):
        answer = transaction.query(
            query, given_rows=[parameters] if parameters is not None else None
        ).resolve()
        rows = cast(Iterator[ConceptRow], cast(object, answer.as_concept_rows()))
        values: set[str] = set()
        for row in rows:
            concept = row.get(name)
            assert concept is not None
            value = concept.try_get_value()
            assert isinstance(value, str)
            values.add(value)
        return values
