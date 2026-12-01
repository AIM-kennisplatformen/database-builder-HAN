from collections.abc import Iterator
from contextlib import closing
from datetime import date
from io import BytesIO
from typing import cast

import httpx
import pytest
from openpyxl import Workbook
from psycopg import AsyncConnection
from typedb.api.answer.concept_row import ConceptRow
from typedb.driver import TransactionType
from vcr.cassette import Cassette

from infrastructure.typedb.base import TypeDbBase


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
        files={"file": ("ib.xlsx", ib_workbook("  NOOR  Vries de  "))},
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
        "match $fact isa ib_hours_declaration, links ($person); "
        + "$person isa person; $identity isa microsoft_identity, has microsoft_identity_id $id; (microsoft_subject: $person, microsoft_identity: $identity) isa microsoft_association; select $id;",
        "id",
    ) == {"employee-1"}
    assert graph_values(
        "match $fact isa rha_hours_declaration, links ($person); "
        + "$person isa person; $identity isa microsoft_identity, has microsoft_identity_id $id; (microsoft_subject: $person, microsoft_identity: $identity) isa microsoft_association; select $id;",
        "id",
    ) == {"employee-1"}
    assert graph_values(
        "match $fact isa project_management, links ($person); "
        + "$person isa person; $identity isa microsoft_identity, has microsoft_identity_id $id; (microsoft_subject: $person, microsoft_identity: $identity) isa microsoft_association; select $id;",
        "id",
    ) == {"employee-2"}
    assert graph_values(
        'match $identity isa microsoft_identity, has microsoft_identity_id "employee-1"; (microsoft_subject: $person, microsoft_identity: $identity) isa microsoft_association; $person isa person, '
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
    assert await cursor.fetchone() == (0,)
    cursor = await postgres.execute("SELECT COUNT(*) FROM ubwfris_rha_rows")
    assert await cursor.fetchone() == (0,)

    assert graph_values(
        "match $project isa project, has project_id_ubwfris $id; select $id;", "id"
    ) == {"P-1", "SP-1"}
    for response, declaration in (
        (ib, "ib_hours_declaration"),
        (rha, "rha_hours_declaration"),
    ):
        assert graph_values(
            "given $snapshot: string, $row: integer; match $fact isa "
            + declaration
            + ", has ubwfris_workbook_snapshot_id == $snapshot, "
            + "has ubwfris_workbook_row_number == $row; "
            + "$fact links (project: $project); $project has project_id_ubwfris $id; select $id;",
            "id",
            {"snapshot": response.json()["snapshot_id"], "row": 2},
        ) == {"P-1"}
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
    registered_person_ids = graph_values(
        "match $fact isa rha_hours_declaration, links ($person); "
        + "$person isa person, has person_id $id; select $id;",
        "id",
    )
    assert len(registered_person_ids) == 1
    assert registered_person_ids <= person_ids
    assert graph_values(
        "match $identity isa microsoft_identity, has microsoft_identity_id $id; select $id;",
        "id",
    ) == {"employee-1", "employee-2"}
    assert (
        graph_values(
            "match $identity isa microsoft_identity, has account_enabled $enabled, "
            + "has microsoft_identity_id $id; select $id;",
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
        "match $identity isa microsoft_identity, has microsoft_identity_id $id, "
        + "has account_enabled false; select $id;",
        "id",
    ) == {"inactive-1"}
    for relation in ("rha_hours_declaration", "project_management"):
        assert graph_values(
            f"match $fact isa {relation}, links ($person); "
            + "$person isa person; $identity isa microsoft_identity, has microsoft_identity_id $id; (microsoft_subject: $person, microsoft_identity: $identity) isa microsoft_association; select $id;",
            "id",
        ) == {"inactive-1"}

    second = await api_client.post(
        "/api/v1/ubwfris/snapshots/ib",
        files={"file": ("ib.xlsx", ib_workbook("Noor Vries de"))},
    )
    assert second.status_code == 200
    assert vcr.play_count == 4
    assert graph_values(
        "match $fact isa ib_hours_declaration, links ($person); "
        + "$person isa person; $identity isa microsoft_identity, has microsoft_identity_id $id; (microsoft_subject: $person, microsoft_identity: $identity) isa microsoft_association; select $id;",
        "id",
    ) == {"inactive-1"}

    synced = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    assert synced.status_code == 200
    assert "event: complete" in synced.text
    assert graph_values(
        "match $identity isa microsoft_identity, has microsoft_identity_id $id, "
        + "has account_enabled false; select $id;",
        "id",
    ) == {"inactive-1"}


@pytest.mark.anyio
@pytest.mark.vcr("employee_lookup_ambiguous.yaml")
@pytest.mark.default_cassette("me.yaml")
@pytest.mark.parametrize("employee_name", ["Unknown Person", "Noor Vries de"])
async def test_unmatched_and_ambiguous_names_preserve_workbook_facts(
    api_client: httpx.AsyncClient,
    vcr: Cassette,
    employee_name: str,
) -> None:
    response = await api_client.post(
        "/api/v1/ubwfris/snapshots/rha",
        files={"file": ("rha.xlsx", rha_workbook(employee_name, "Noor Vries de"))},
    )
    assert response.status_code == 200
    assert response.json()["created_rows"] == 1
    assert graph_values(
        "match $fact isa rha_hours_declaration, links (person: $person); "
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
            "match $identity isa microsoft_identity, has microsoft_identity_id $id; select $id;",
            "id",
        )
        == set()
    )
    assert graph_values(
        "match $identity isa ubwfris_identity, has ubwfris_person_id $id; select $id;",
        "id",
    ) == {"E-1"}
    assert vcr.play_count == 2


@pytest.mark.anyio
@pytest.mark.vcr("employee_lookup_retry.yaml")
@pytest.mark.default_cassette("me.yaml")
async def test_lookup_failure_preserves_retry_of_same_workbook(
    api_client: httpx.AsyncClient,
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
            "match $fact isa ib_hours_declaration, links (person: $person); $person has person_id $id; select $id;",
            "id",
        )
        == set()
    )

    retried = await api_client.post(
        "/api/v1/ubwfris/snapshots/ib",
        files={"file": ("ib.xlsx", contents)},
    )
    assert retried.status_code == 200
    assert retried.json()["created_rows"] == 1
    assert graph_values(
        "match $fact isa ib_hours_declaration, links ($person); "
        + "$person isa person; $identity isa microsoft_identity, has microsoft_identity_id $id; (microsoft_subject: $person, microsoft_identity: $identity) isa microsoft_association; select $id;",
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
            "given $employee_number: string; match $identity isa ubwfris_identity, "
            + "has ubwfris_person_id == $employee_number; "
            + "(ubwfris_subject: $person, ubwfris_identity: $identity) isa ubwfris_association; "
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
            "match $identity isa microsoft_identity, has microsoft_identity_id $id; select $id;",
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
        "match $registration isa rha_hours_declaration, links (booking_unit: $unit); "
        + "$unit has organizational_unit_id_ubwfris $id; select $id;",
        "id",
    ) == {department_code}
    assert graph_values(
        "match $parent isa project, has project_id_ubwfris $id; "
        + "(project_parent: $parent, project_child: $child) isa project_structure; select $id;",
        "id",
    ) == ({"P-1"} if child_project_code != "P-1" else set())
    assert graph_values(
        "match $registration isa rha_hours_declaration, links (main_department: $unit); "
        + "$unit has organizational_unit_id_ubwfris $id; select $id;",
        "id",
    ) == ({main_department_code} if main_department_code != department_code else set())
    for role, status in (("project", "Active"), ("child_project", "Closed")):
        assert graph_values(
            "given $role: string, $status: string; match $observation isa project_observation, "
            + "has reported_as == $role, has project_status == $status; "
            + "$observation links (project: $project); $project has project_id_ubwfris $id; select $id;",
            "id",
            {"role": role, "status": status},
        ) == ({"P-1"} if role == "project" else {child_project_code})
    assert graph_values(
        "match $registration isa rha_hours_declaration, has $attribute; $attribute isa! $type; "
        + "let $name = label($type); select $name;",
        "name",
    ) == {
        "registered_on",
        "registered_hours",
        "ubwfris_workbook_snapshot_id",
        "ubwfris_workbook_row_number",
    }


@pytest.mark.anyio
@pytest.mark.vcr("employee_source_name_matching.yaml", allow_playback_repeats=True)
@pytest.mark.default_cassette("me.yaml")
async def test_workbook_deletion_preserves_independent_project_facts(
    api_client: httpx.AsyncClient,
) -> None:
    synced = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    assert "event: complete" in synced.text
    ib = await api_client.post(
        "/api/v1/ubwfris/snapshots/ib",
        files={"file": ("ib.xlsx", ib_workbook("Noor Vries de"))},
    )
    assert ib.status_code == 200
    with (
        closing(TypeDbBase()) as base,
        base.transaction(TransactionType.WRITE) as transaction,
    ):
        _ = transaction.query(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            "given $parent: string, $child: string, $manager: string, $annotation: string; "
            + "match $parent_project isa project, has project_id_ubwfris == $parent; "
            + "$identity isa microsoft_identity, has microsoft_identity_id == $manager; "
            + "(microsoft_subject: $person, microsoft_identity: $identity) isa microsoft_association; "
            + "insert $child_project isa project, has project_id_ubwfris == $child, has name == $child; "
            + "(project_parent: $parent_project, project_child: $child_project) isa project_structure; "
            + "(person: $person, project: $parent_project) isa project_management, has annotation_id == $annotation;",
            given_rows=[
                {
                    "parent": "P-1",
                    "child": "SP-1",
                    "manager": "employee-2",
                    "annotation": "manual-manager",
                }
            ],
        ).resolve()
        transaction.commit()
    rha = await api_client.post(
        "/api/v1/ubwfris/snapshots/rha",
        files={"file": ("rha.xlsx", rha_workbook("Noor Vries de", "Sam Vries de"))},
    )
    assert rha.status_code == 200
    deleted = await api_client.delete("/api/v1/ubwfris/snapshots/rha")
    assert deleted.status_code == 200
    assert graph_values(
        "given $snapshot: string; match $fact isa ib_hours_declaration, "
        + "has ubwfris_workbook_snapshot_id == $snapshot; $fact links (project: $project); "
        + "$project has project_id_ubwfris $id; select $id;",
        "id",
        {"snapshot": ib.json()["snapshot_id"]},
    ) == {"P-1"}
    assert (
        graph_values(
            "match $fact isa rha_hours_declaration, links (project: $project); "
            + "$project has project_id_ubwfris $id; select $id;",
            "id",
        )
        == set()
    )
    assert graph_values(
        "given $annotation: string; match $fact isa project_management, has annotation_id == $annotation; "
        + "$fact links (project: $project); $project has project_id_ubwfris $id; select $id;",
        "id",
        {"annotation": "manual-manager"},
    ) == {"P-1"}
    assert graph_values(
        "match (project_parent: $parent, project_child: $child) isa project_structure; "
        + "$child has project_id_ubwfris $id; select $id;",
        "id",
    ) == {"SP-1"}
    assert (
        graph_values(
            "given $snapshot: string; match $observation isa project_observation, "
            + "has ubwfris_workbook_snapshot_id == $snapshot; $observation links (project: $project); "
            + "$project has project_id_ubwfris $id; select $id;",
            "id",
            {"snapshot": rha.json()["snapshot_id"]},
        )
        == set()
    )


def ib_workbook(employee_name: str) -> bytes:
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
        [["P-1", "Research project", employee_name, 120, 100, 12, 202611, 108, "CC-1"]],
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
        closing(TypeDbBase()) as base,
        base.transaction(TransactionType.READ) as transaction,
    ):
        answer = transaction.query(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            query, given_rows=[parameters] if parameters is not None else None
        ).resolve()
        rows = cast(Iterator[ConceptRow], cast(object, answer.as_concept_rows()))  # pyright: ignore[reportUnknownMemberType]
        values: set[str] = set()
        for row in rows:
            concept = row.get(name)
            assert concept is not None
            value = concept.try_get_value()
            assert isinstance(value, str)
            values.add(value)
        return values
