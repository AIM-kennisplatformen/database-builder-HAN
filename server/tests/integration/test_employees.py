import json
from collections.abc import Iterator
from contextlib import closing
from typing import cast
from uuid import UUID, uuid4

import httpx
import pytest
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool
from typedb.api.answer.concept_row import ConceptRow
from typedb.driver import TransactionType
from vcr.cassette import Cassette

import main
from domain.models.employee import Employee
from infrastructure.typedb.base import TypeDbBase
from infrastructure.typedb.employee_writer import EmployeeWriterTypeDb
from infrastructure.typedb.knowledge_graph import KnowledgeGraphTypeDb


@pytest.mark.anyio
@pytest.mark.vcr("employee_source_limit_2.yaml")
@pytest.mark.default_cassette("me.yaml")
async def test_employee_sync_publishes_records(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    vcr: Cassette,
) -> None:
    response = await api_client.post(
        "/api/v1/employees/sync",
        json={"limit_count": 2},
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")

    events = parse_sse(response.text)
    assert [name for name, _ in events] == [
        "started",
        "progress",
        "progress",
        "complete",
    ]

    operation_id = events[0][1]["operation_id"]

    assert all(data["operation_id"] == operation_id for _, data in events)
    assert events[-1][1] == {
        "status": "complete",
        "processed_count": 2,
        "total_count": 2,
        "available_count": 7,
        "created_count": 2,
        "updated_count": 0,
        "unchanged_count": 0,
        "operation_id": operation_id,
    }

    operation_response = await api_client.get(f"/api/v1/operations/{operation_id}")
    assert operation_response.status_code == 200
    assert operation_response.json()["status"] == "complete"
    assert operation_response.json()["summary"] == {
        "created_count": 2,
        "updated_count": 0,
        "unchanged_count": 0,
    }

    employees = await published_employees()
    assert [
        (
            employee.id,
            employee.display_name,
            employee.mail,
            employee.employment_details.job_title
            if employee.employment_details
            else None,
        )
        for employee in employees
    ] == [
        (
            "employee-1",
            "Redacted Employee 1",
            "employee-1@example.test",
            "Redacted Role",
        ),
        ("employee-2", "Redacted Employee 2", "employee-2@example.test", None),
    ]
    cursor = await postgres.execute("SELECT COUNT(*) FROM user_ms_graph_sources")
    assert await cursor.fetchone() == (0,)

    cursor = await postgres.execute("SELECT COUNT(*) FROM employee_sync_staging")
    assert await cursor.fetchone() == (0,)

    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr("employee_source_limit_2.yaml", allow_playback_repeats=True)
@pytest.mark.default_cassette("me.yaml")
async def test_employee_sync_preserves_unchanged_records(
    api_client: httpx.AsyncClient,
    vcr: Cassette,
) -> None:
    first = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    assert first.status_code == 200

    first_result = parse_sse(first.text)[-1][1]
    assert first_result["created_count"] == 2

    records_before = await published_employees()
    identifiers_before = graph_values(
        "match $person isa person, has person_id $id; select $id;", "id"
    )
    assert len(identifiers_before) == 2
    assert all(UUID(identifier) for identifier in identifiers_before)

    second = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    assert second.status_code == 200

    second_result = parse_sse(second.text)[-1][1]
    assert second_result["created_count"] == 0
    assert second_result["updated_count"] == 0
    assert second_result["unchanged_count"] == 2

    records_after = await published_employees()
    assert records_after == records_before
    assert (
        graph_values("match $person isa person, has person_id $id; select $id;", "id")
        == identifiers_before
    )
    assert [employee.id for employee in records_after] == ["employee-1", "employee-2"]

    assert vcr.play_count == 8


@pytest.mark.anyio
@pytest.mark.vcr("employee_source_limit_2.yaml", "employee_source_changed.yaml")
@pytest.mark.default_cassette("me.yaml")
async def test_employee_sync_updates_changed_records(
    api_client: httpx.AsyncClient,
    vcr: Cassette,
) -> None:
    first = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    assert first.status_code == 200

    first_events = parse_sse(first.text)
    assert first_events[-1][0] == "complete"
    assert first_events[-1][1]["created_count"] == 2

    second = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    assert second.status_code == 200

    second_events = parse_sse(second.text)
    assert second_events[-1][0] == "complete"
    assert second_events[-1][1]["created_count"] == 0
    assert second_events[-1][1]["updated_count"] == 1
    assert second_events[-1][1]["unchanged_count"] == 1

    employees = await published_employees()
    assert len(employees) == 2
    updated, unchanged = employees
    assert updated.id == "employee-1"
    assert updated.display_name == "Redacted Employee 1"
    assert updated.employment_details is not None
    assert updated.employment_details.job_title == "Updated Role"
    assert unchanged.id == "employee-2"
    assert unchanged.employment_details is not None
    assert unchanged.employment_details.job_title is None

    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr(
    "employee_source_limit_2.yaml",
    "employee_source_profile_unavailable.yaml",
    "me_operation.yaml",
)
@pytest.mark.default_cassette("me.yaml")
async def test_employee_sync_preserves_records_when_source_fails(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    vcr: Cassette,
) -> None:
    first = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    assert first.status_code == 200

    assert parse_sse(first.text)[-1][1]["created_count"] == 2

    published_before = await published_employees()

    second = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    assert second.status_code == 200

    events = parse_sse(second.text)
    assert [name for name, _ in events] == ["started", "progress", "error"]

    operation_id = events[0][1]["operation_id"]
    failure = events[-1][1]
    error = failure["error"]

    assert isinstance(error, dict)
    assert error["code"] == "employee.source_unavailable"

    progress = failure["progress"]
    assert isinstance(progress, dict)
    assert progress["processed_count"] == 1
    assert progress["created_count"] == 0
    assert progress["updated_count"] == 1
    assert progress["unchanged_count"] == 0

    operation_response = await api_client.get(f"/api/v1/operations/{operation_id}")
    assert operation_response.status_code == 200

    operation = operation_response.json()
    assert operation["status"] == "failed"
    assert operation["failure_code"] == "employee.source_unavailable"

    assert await published_employees() == published_before

    cursor = await postgres.execute("SELECT COUNT(*) FROM employee_sync_staging")
    assert await cursor.fetchone() == (0,)

    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr
@pytest.mark.default_cassette("me.yaml")
async def test_employee_sync_rejects_invalid_limit_without_creating_run(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
) -> None:
    response = await api_client.post("/api/v1/employees/sync", json={"limit_count": 0})
    assert response.status_code == 422

    cursor = await postgres.execute("SELECT COUNT(*) FROM employee_sync_runs")
    assert await cursor.fetchone() == (0,)

    cursor = await postgres.execute("SELECT COUNT(*) FROM operation_runs")
    assert await cursor.fetchone() == (0,)


@pytest.mark.anyio
@pytest.mark.vcr("employee_source_limit_2.yaml")
@pytest.mark.default_cassette("me.yaml")
async def test_employee_delete_removes_records(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
) -> None:
    sync = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})

    assert sync.status_code == 200

    events = parse_sse(sync.text)

    assert events[-1][0] == "complete"
    assert events[-1][1]["created_count"] == 2

    annotated_person_id = str(uuid4())
    with (
        closing(TypeDbBase()) as base,
        base.transaction(TransactionType.WRITE) as transaction,
    ):
        _ = transaction.query(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            "given $id: string, $mail: string; insert "
            + "$person isa person, has person_id == $id; "
            + "$card isa contact_card, has mail == $mail; "
            + "(owner: $person, contact: $card) isa contact_association;",
            given_rows=[{"id": annotated_person_id, "mail": "annotated@example.test"}],
        ).resolve()
        transaction.commit()
    response = await api_client.delete("/api/v1/employees/sync")

    assert response.status_code == 200
    assert response.json() == {"deleted": True}
    assert await published_employees() == []
    assert graph_values(
        "match $person isa person, has person_id $id; select $id;", "id"
    ) == {annotated_person_id}
    assert graph_values(
        "given $id: string; match $person isa person, has person_id == $id; "
        + "(owner: $person, contact: $card) isa contact_association; "
        + "$card has mail $mail; select $mail;",
        "mail",
        {"id": annotated_person_id},
    ) == {"annotated@example.test"}

    cursor = await postgres.execute("SELECT COUNT(*) FROM user_ms_graph_sources")
    assert await cursor.fetchone() == (0,)

    cursor = await postgres.execute("SELECT COUNT(*) FROM employee_sync_staging")
    assert await cursor.fetchone() == (0,)

    cursor = await postgres.execute("SELECT COUNT(*) FROM employee_sync_runs")
    assert await cursor.fetchone() == (0,)

    cursor = await postgres.execute(
        "SELECT COUNT(*) FROM operation_runs WHERE kind = 'employee.sync'"
    )
    assert await cursor.fetchone() == (0,)


@pytest.mark.anyio
@pytest.mark.vcr
@pytest.mark.default_cassette("me.yaml")
async def test_employee_delete_rejects_active_sync(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
) -> None:
    run_id = uuid4()
    async with postgres.transaction():
        await postgres.execute(
            "INSERT INTO employee_sync_runs (id, status) VALUES (%s, 'running')",
            (run_id,),
        )
        await postgres.execute(
            """
            INSERT INTO operation_runs (id, principal_id, kind, status)
            VALUES (%s, 'operator', 'employee.sync', 'running')
            """,
            (run_id,),
        )

    response = await api_client.delete("/api/v1/employees/sync")
    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Employee data cannot be reset while a sync is active"
    )

    cursor = await postgres.execute(
        "SELECT status FROM employee_sync_runs WHERE id = %s",
        (run_id,),
    )
    assert await cursor.fetchone() == ("running",)


@pytest.mark.anyio
@pytest.mark.vcr("employee_source_limit_2.yaml", allow_playback_repeats=True)
@pytest.mark.default_cassette("me.yaml")
async def test_employee_sync_preserves_graph_after_interrupted_completion(
    api_client: httpx.AsyncClient, postgres: AsyncConnection
) -> None:
    first = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    assert parse_sse(first.text)[-1][1]["created_count"] == 2
    completed = parse_sse(first.text)[-1][1]
    operation_id = UUID(str(completed["operation_id"]))
    employees_before = await published_employees()
    async with postgres.transaction():
        await postgres.execute(
            "UPDATE employee_sync_runs SET status = 'running', finished_at = NULL WHERE id = %s",
            (operation_id,),
        )
        await postgres.execute(
            "UPDATE operation_runs SET status = 'running', finished_at = NULL, summary = '{}'::jsonb WHERE id = %s",
            (operation_id,),
        )
    pool = cast(AsyncConnectionPool, main.app.state.postgres_pool)
    with closing(TypeDbBase()) as base:
        graph = KnowledgeGraphTypeDb(base)
        await EmployeeWriterTypeDb(pool, graph).interrupt_employee_sync_runs()
    operation = await api_client.get(f"/api/v1/operations/{operation_id}")
    assert operation.status_code == 200
    assert operation.json()["status"] == "interrupted"
    assert operation.json()["failure_code"] == "process_interrupted"
    assert operation.json()["summary"] == {}
    assert await published_employees() == employees_before

    retried = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    retried_result = parse_sse(retried.text)[-1][1]
    assert retried_result["created_count"] == 0
    assert retried_result["updated_count"] == 0
    assert retried_result["unchanged_count"] == 2
    assert await published_employees() == employees_before


def parse_sse(body: str) -> list[tuple[str, dict[str, object]]]:
    events: list[tuple[str, dict[str, object]]] = []
    for block in body.strip().split("\n\n"):
        lines = block.splitlines()
        event = next(
            line.removeprefix("event: ") for line in lines if line.startswith("event:")
        )
        data = json.loads(
            next(
                line.removeprefix("data: ")
                for line in lines
                if line.startswith("data:")
            )
        )
        events.append((event, data))
    return events


async def published_employees() -> list[Employee]:
    with closing(TypeDbBase()) as base:
        graph = KnowledgeGraphTypeDb(base)
        with base.transaction(TransactionType.READ) as transaction:
            answer = transaction.query(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
                "match $identity isa microsoft_identity, has microsoft_identity_id $id; select $id;"
            ).resolve()
            rows = cast(Iterator[ConceptRow], cast(object, answer.as_concept_rows()))  # pyright: ignore[reportUnknownMemberType]
            identifiers: list[str] = []
            for row in rows:
                concept = row.get("id")
                assert concept is not None
                identifiers.append(concept.as_attribute().get_string())
        employees: list[Employee] = []
        for employee_id in sorted(identifiers):
            employee = await graph.get_employee(employee_id)
            assert employee is not None
            employees.append(employee)
        return employees


@pytest.mark.anyio
@pytest.mark.vcr("employee_source_topics.yaml")
@pytest.mark.default_cassette("me.yaml")
async def test_employee_sync_publishes_person_identity_contacts_and_topics(
    api_client: httpx.AsyncClient,
) -> None:
    response = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    assert parse_sse(response.text)[-1][0] == "complete"
    assert graph_values(
        "given $id: string; match $identity isa microsoft_identity, "
        + "has microsoft_identity_id == $id, has account_enabled true; "
        + "(microsoft_subject: $person, microsoft_identity: $identity) isa microsoft_association; "
        + "$person isa person, has given_name $given, has surname $surname; "
        + "select $given;",
        "given",
        {"id": "employee-1"},
    ) == {"Noor"}
    assert graph_values(
        "given $id: string; match $identity isa microsoft_identity, "
        + "has microsoft_identity_id == $id; "
        + "(microsoft_subject: $person, microsoft_identity: $identity) isa microsoft_association; "
        + "(owner: $person, contact: $card) isa contact_association, has microsoft_profile_source == $id; "
        + "$card isa contact_card, has mail $mail; select $mail;",
        "mail",
        {"id": "employee-1"},
    ) == {"employee-1@example.test"}
    assert graph_values(
        "given $id: string; match $identity isa microsoft_identity, "
        + "has microsoft_identity_id == $id; "
        + "(microsoft_subject: $person, microsoft_identity: $identity) isa microsoft_association; "
        + "(employee: $person, employer: $unit) isa employment, has job_title $title, has microsoft_profile_source == $id; "
        + "$unit isa department, has name $name; select $name;",
        "name",
        {"id": "employee-1"},
    ) == {"Redacted Department"}
    assert graph_values(
        "given $id: string; match $identity isa microsoft_identity, "
        + "has microsoft_identity_id == $id; "
        + "(microsoft_subject: $person, microsoft_identity: $identity) isa microsoft_association; "
        + "(employee: $person, employer: $department) isa employment; "
        + "$department isa department, has name $department_name; "
        + "(organization_parent: $company, organization_child: $department) isa organization_structure; "
        + "$company isa organization, has name $company_name; select $company_name;",
        "company_name",
        {"id": "employee-1"},
    ) == {"Redacted Company"}
    assert graph_values(
        "given $id: string; match $identity isa microsoft_identity, "
        + "has microsoft_identity_id == $id; "
        + "(microsoft_subject: $person, microsoft_identity: $identity) isa microsoft_association; "
        + "(employee: $person, employer: $department) isa employment; "
        + "$department isa department, has name $name; "
        + "not { (organization_child: $department) isa organization_structure; }; select $name;",
        "name",
        {"id": "employee-2"},
    ) == {"Redacted Department"}
    for relation, expected in (
        ("competency", {"Python", "Research"}),
        ("interest", {"Sustainability"}),
        ("responsibility", {"Project coordination"}),
    ):
        assert (
            graph_values(
                "given $id: string; match $identity isa microsoft_identity, "
                + "has microsoft_identity_id == $id; "
                + "(microsoft_subject: $person, microsoft_identity: $identity) isa microsoft_association; "
                + f"(person: $person, topic: $topic) isa {relation}, has microsoft_profile_source == $id; "
                + "$topic isa topic, has name $name; select $name;",
                "name",
                {"id": "employee-1"},
            )
            == expected
        )
    assert graph_values(
        "match $person isa person, has $attribute; $attribute isa! $type; "
        + "let $name = label($type); select $name;",
        "name",
    ) == {"person_id", "given_name", "surname", "display_name"}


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
