import json
from collections.abc import Iterator
from contextlib import closing
from typing import cast
from unittest.mock import create_autospec
from uuid import UUID, uuid4

import anyio
import httpx
import pytest
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool
from typedb.api.answer.concept_row import ConceptRow
from typedb.driver import TransactionType
from vcr.cassette import Cassette

import infrastructure.employees.store.typedb as employee_writer_module
import main
from domain.models.employee import (
    Employee,
    EmployeeSelfReportedDetails,
    EmploymentDetails,
)
from infrastructure.employees.directory import EmployeeDirectoryTypeDb
from infrastructure.employees.store.profile_publication import (
    EmployeeProfilePublicationTypeDb,
)
from infrastructure.employees.store.typedb import EmployeeWriterTypeDb
from infrastructure.shared.postgres.graph_provenance import finalize_publication
from infrastructure.shared.typedb.client import TypeDbClient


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
    cursor = await postgres.execute("SELECT COUNT(*) FROM employee_sync_staging")
    assert await cursor.fetchone() == (0,)

    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr("employee_source_limit_2.yaml", allow_playback_repeats=True)
@pytest.mark.default_cassette("me.yaml")
async def test_employee_sync_preserves_unchanged_records(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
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

    provenance_query = """SELECT source_type, source_id, row_number, fact_type, fact_id
                          FROM graph_provenance ORDER BY source_type, source_id,
                            row_number, fact_type, fact_id"""
    cursor = await postgres.execute(provenance_query)
    provenance_before = await cursor.fetchall()
    assert provenance_before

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

    cursor = await postgres.execute(provenance_query)
    assert await cursor.fetchall() == provenance_before

    assert vcr.play_count == 6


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
    assert [name for name, _ in events] == [
        "started",
        "waiting",
        "waiting",
        "progress",
        "error",
    ]
    operation_id = events[0][1]["operation_id"]
    expected_wait = {
        "phase": "retrying_profiles",
        "operation_id": operation_id,
        "processed_count": 0,
        "http_statuses": [503],
        "reason": "retryable_http_status",
        "retry_delay_seconds": 21,
    }
    first_wait, second_wait = events[1][1].copy(), events[2][1].copy()
    first_retry_in = first_wait.pop("retry_in_seconds")
    second_retry_in = second_wait.pop("retry_in_seconds")
    assert first_wait == second_wait == expected_wait
    assert isinstance(first_retry_in, (float, int))
    assert isinstance(second_retry_in, (float, int))
    assert 0 < second_retry_in < first_retry_in < 21
    assert first_retry_in - second_retry_in == pytest.approx(10, abs=1)
    failure = events[-1][1]
    assert failure["context"] == {
        "operation": "employee.sync",
        "operation_id": operation_id,
        "phase": "profile_failed",
    }
    error = failure["error"]

    assert isinstance(error, dict)
    assert cast(dict[str, object], error)["code"] == "employee.source_unavailable"

    progress_data = failure["progress"]
    assert isinstance(progress_data, dict)
    progress = cast(dict[str, object], progress_data)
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
@pytest.mark.vcr("employee_source_profile_unavailable.yaml")
@pytest.mark.default_cassette("me.yaml")
async def test_employee_sync_cancels_the_graph_retry_when_the_request_is_cancelled(
    api_client: httpx.AsyncClient, postgres: AsyncConnection, vcr: Cassette
) -> None:
    async def request_sync() -> None:
        await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(request_sync)
        with anyio.fail_after(5):
            while vcr.play_count < 3:
                await anyio.sleep(0.01)
        tasks.cancel_scope.cancel()

    assert vcr.play_count == 3
    cursor = await postgres.execute(
        "SELECT status, failure_code FROM operation_runs WHERE kind = 'employee.sync'"
    )
    assert await cursor.fetchall() == [("interrupted", "request_interrupted")]


@pytest.mark.anyio
@pytest.mark.vcr
@pytest.mark.default_cassette("me.yaml")
async def test_employee_sync_rejects_invalid_limit_without_creating_run(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
) -> None:
    response = await api_client.post("/api/v1/employees/sync", json={"limit_count": 0})
    assert response.status_code == 422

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
    annotated_card_id = str(uuid4())
    annotated_contact_id = str(uuid4())
    annotation_id = str(uuid4())
    with (
        closing(TypeDbClient()) as typedb_client,
        typedb_client.sync_transaction(TransactionType.WRITE) as transaction,
    ):
        _ = transaction.query(
            "given $id: string, $mail: string, $card_id: string, $contact_id: string; insert "
            + "$person isa person, has person_id == $id; "
            + "$card isa contact_card, has provenance_id == $card_id, has mail == $mail; "
            + "$association isa contact_channel, has provenance_id == $contact_id, links (contactable: $person, information: $card);",
            given_rows=[
                {
                    "id": annotated_person_id,
                    "mail": "annotated@example.test",
                    "card_id": annotated_card_id,
                    "contact_id": annotated_contact_id,
                }
            ],
        ).resolve()
        transaction.commit()
    await postgres.execute(
        """INSERT INTO graph_provenance
             (source_type, source_id, row_number, fact_type, fact_id)
           VALUES ('annotation', %s, 0, 'person', %s),
                  ('annotation', %s, 0, 'contact_card', %s),
                  ('annotation', %s, 0, 'contact_channel', %s)""",
        (
            annotation_id,
            annotated_person_id,
            annotation_id,
            annotated_card_id,
            annotation_id,
            annotated_contact_id,
        ),
    )
    response = await api_client.delete("/api/v1/employees/sync")

    assert response.status_code == 200
    assert response.json() == {"deleted": True}
    assert await published_employees() == []
    assert graph_values(
        "match $person isa person, has person_id $id; select $id;", "id"
    ) == {annotated_person_id}
    assert graph_values(
        "given $id: string; match $person isa person, has person_id == $id; "
        + "(contactable: $person, information: $card) isa contact_channel; "
        + "$card has mail $mail; select $mail;",
        "mail",
        {"id": annotated_person_id},
    ) == {"annotated@example.test"}

    cursor = await postgres.execute(
        "SELECT COUNT(*) FROM graph_provenance WHERE source_type = 'microsoft_graph'"
    )
    assert await cursor.fetchone() == (0,)
    cursor = await postgres.execute(
        "SELECT fact_id FROM graph_provenance WHERE source_type = 'annotation' AND source_id = %s",
        (annotation_id,),
    )
    assert {row[0] for row in await cursor.fetchall()} == {
        annotated_person_id,
        annotated_card_id,
        annotated_contact_id,
    }

    cursor = await postgres.execute("SELECT COUNT(*) FROM employee_sync_staging")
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
        "SELECT status FROM operation_runs WHERE kind = 'employee.sync' AND id = %s",
        (run_id,),
    )
    assert await cursor.fetchone() == ("running",)


@pytest.mark.anyio
@pytest.mark.vcr("employee_source_limit_2.yaml", allow_playback_repeats=True)
@pytest.mark.default_cassette("me.yaml")
async def test_employee_sync_preserves_graph_after_interrupted_completion(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failed_finalize = create_autospec(
        finalize_publication,
        spec_set=True,
        side_effect=RuntimeError("Synthetic PostgreSQL finalization failure"),
    )
    with monkeypatch.context() as failure:
        failure.setattr(employee_writer_module, "finalize_publication", failed_finalize)
        response = await api_client.post(
            "/api/v1/employees/sync", json={"limit_count": 2}
        )
    assert response.status_code == 200
    events = parse_sse(response.text)
    assert events[-1][0] == "error"
    failed_finalize.assert_awaited_once()
    operation_id = UUID(str(events[0][1]["operation_id"]))
    assert cast(dict[str, object], events[-1][1]["context"])["phase"] == "publishing"
    person_ids_before = graph_values(
        "match $person isa person, has person_id $id; select $id;", "id"
    )
    assert len(person_ids_before) == 2
    fact_ids_before = graph_values(
        "match $fact has provenance_id $id; select $id;", "id"
    )
    assert fact_ids_before
    cursor = await postgres.execute(
        "SELECT publish_requested, publication_counts FROM operation_runs WHERE kind = 'employee.sync' AND id = %s",
        (operation_id,),
    )
    assert await cursor.fetchone() == (
        True,
        {"created": 2, "updated": 0, "unchanged": 0},
    )
    cursor = await postgres.execute(
        "SELECT COUNT(*) FROM graph_provenance WHERE source_type = 'microsoft_graph'"
    )
    assert await cursor.fetchone() == (0,)

    pool = cast(AsyncConnectionPool, main.app.state.postgres_pool)
    with closing(TypeDbClient()) as typedb_client:
        directory = EmployeeDirectoryTypeDb(typedb_client, pool)
        profiles = EmployeeProfilePublicationTypeDb(typedb_client, pool, directory)
        writer = EmployeeWriterTypeDb(pool, profiles)
        await writer.interrupt_employee_sync_runs()
        cursor = await postgres.execute(
            """SELECT source_id, row_number, fact_type, fact_id FROM graph_provenance
               WHERE source_type = 'microsoft_graph'
               ORDER BY source_id, row_number, fact_type, fact_id"""
        )
        evidence = await cursor.fetchall()
        assert evidence
        assert {row[0] for row in evidence} == {"employee-1", "employee-2"}
        assert all(row[1] == 0 for row in evidence)
        assert len(evidence) == len(set(evidence))
        await writer.interrupt_employee_sync_runs()
    operation = await api_client.get(f"/api/v1/operations/{operation_id}")
    assert operation.status_code == 200
    assert operation.json()["status"] == "complete"
    assert operation.json()["failure_code"] is None
    assert operation.json()["summary"] == {
        "created_count": 2,
        "updated_count": 0,
        "unchanged_count": 0,
    }
    assert await published_employees() == [
        Employee(
            id=f"employee-{index}",
            display_name=f"Redacted Employee {index}",
            given_name=f"Redacted Given Name {index}",
            surname="Redacted Surname",
            mail=f"employee-{index}@example.test",
            employment_details=EmploymentDetails(
                company_name="Redacted Company",
                department="Redacted Department",
                job_title=title,
            ),
            self_reported_details=EmployeeSelfReportedDetails(),
            account_enabled=True,
        )
        for index, title in ((1, "Redacted Role"), (2, None))
    ]
    assert (
        graph_values("match $person isa person, has person_id $id; select $id;", "id")
        == person_ids_before
    )
    assert (
        graph_values("match $fact has provenance_id $id; select $id;", "id")
        == fact_ids_before
    )
    cursor = await postgres.execute(
        """SELECT source_id, row_number, fact_type, fact_id FROM graph_provenance
           WHERE source_type = 'microsoft_graph'
           ORDER BY source_id, row_number, fact_type, fact_id"""
    )
    assert await cursor.fetchall() == evidence
    cursor = await postgres.execute(
        "SELECT status, publish_requested FROM operation_runs WHERE kind = 'employee.sync' AND id = %s",
        (operation_id,),
    )
    assert await cursor.fetchone() == ("complete", False)
    cursor = await postgres.execute(
        "SELECT COUNT(*) FROM employee_sync_staging WHERE run_id = %s", (operation_id,)
    )
    assert await cursor.fetchone() == (0,)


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
    with closing(TypeDbClient()) as typedb_client:
        directory = EmployeeDirectoryTypeDb(
            typedb_client, cast(AsyncConnectionPool, main.app.state.postgres_pool)
        )
        with typedb_client.sync_transaction(TransactionType.READ) as transaction:
            answer = transaction.query(
                "match $identity isa account_link_microsoft, has external_id_microsoft $id; select $id;"
            ).resolve()
            rows = cast(Iterator[ConceptRow], cast(object, answer.as_concept_rows()))
            identifiers: list[str] = []
            for row in rows:
                concept = row.get("id")
                assert concept is not None
                identifiers.append(concept.as_attribute().get_string())
        employees: list[Employee] = []
        for employee_id in sorted(identifiers):
            employee = await directory.get_employee(employee_id)
            assert employee is not None
            employees.append(employee)
        return employees


@pytest.mark.anyio
@pytest.mark.vcr("employee_source_topics.yaml")
@pytest.mark.default_cassette("me.yaml")
async def test_employee_sync_publishes_person_identity_contacts_and_topics(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
) -> None:
    response = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    assert parse_sse(response.text)[-1][0] == "complete"
    assert graph_values(
        "given $id: string; match $identity isa account_link_microsoft, "
        + "has external_id_microsoft == $id, has is_active true; "
        + "$identity links (microsoft_subject: $person); "
        + "$person isa person, has given_name $given, has surname $surname; "
        + "select $given;",
        "given",
        {"id": "employee-1"},
    ) == {"Noor"}
    assert graph_values(
        "given $id: string; match $identity isa account_link_microsoft, "
        + "has external_id_microsoft == $id; "
        + "$identity links (microsoft_subject: $person); "
        + "$association isa contact_channel, links (contactable: $person, information: $card); "
        + "$card isa contact_card, has mail $mail; select $mail;",
        "mail",
        {"id": "employee-1"},
    ) == {"employee-1@example.test"}
    assert graph_values(
        "given $id: string; match $identity isa account_link_microsoft, "
        + "has external_id_microsoft == $id; "
        + "$identity links (microsoft_subject: $person); "
        + "$employment isa employment, links (employee: $person, employer: $unit), has job_title $title; "
        + "$unit isa department, has organization_name $name; select $name;",
        "name",
        {"id": "employee-1"},
    ) == {"Redacted Department"}
    assert graph_values(
        "given $id: string; match $identity isa account_link_microsoft, "
        + "has external_id_microsoft == $id; "
        + "$identity links (microsoft_subject: $person); "
        + "(employee: $person, employer: $department) isa employment; "
        + "$department isa department, has organization_name $department_name; "
        + "(organization_parent: $company, organization_child: $department) isa organization_structure; "
        + "$company isa organizational_unit, has organization_name $company_name; select $company_name;",
        "company_name",
        {"id": "employee-1"},
    ) == {"Redacted Company"}
    assert graph_values(
        "given $id: string; match $identity isa account_link_microsoft, "
        + "has external_id_microsoft == $id; "
        + "$identity links (microsoft_subject: $person); "
        + "(employee: $person, employer: $department) isa employment; "
        + "$department isa department, has organization_name $name; "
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
                "given $id: string; match $identity isa account_link_microsoft, "
                + "has external_id_microsoft == $id; "
                + "$identity links (microsoft_subject: $person); "
                + f"$association isa {relation}, links (subject: $person, topic: $topic); "
                + "$topic isa topic, has topic_name $name; select $name;",
                "name",
                {"id": "employee-1"},
            )
            == expected
        )
    for relation, name in (
        ("competency", "Python"),
        ("interest", "Sustainability"),
        ("responsibility", "Project coordination"),
    ):
        assert (
            len(
                graph_values(
                    "given $name: string; match $first_identity isa account_link_microsoft, "
                    + 'has external_id_microsoft "employee-1"; '
                    + '$second_identity isa account_link_microsoft, has external_id_microsoft "employee-2"; '
                    + "$first_identity links (microsoft_subject: $first_person); "
                    + "$second_identity links (microsoft_subject: $second_person); "
                    + f"(subject: $first_person, topic: $topic) isa {relation}; "
                    + f"(subject: $second_person, topic: $topic) isa {relation}; "
                    + "$topic isa topic, has topic_name == $name, has provenance_id $id; select $id;",
                    "id",
                    {"name": name},
                )
            )
            == 1
        )
    assert graph_values(
        "match $person isa person, has $attribute; $attribute isa! $type; "
        + "let $name = label($type); select $name;",
        "name",
    ) == {"person_id", "provenance_id", "given_name", "surname", "display_name"}
    cursor = await postgres.execute(
        """SELECT fact_type FROM graph_provenance
           WHERE source_type = 'microsoft_graph' AND source_id = 'employee-1'
             AND row_number = 0"""
    )
    assert {row[0] for row in await cursor.fetchall()} >= {
        "person",
        "account_link_microsoft",
        "contact_card",
        "employment",
        "competency",
        "responsibility",
        "interest",
    }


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
