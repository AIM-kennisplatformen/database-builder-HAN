import json
from uuid import uuid4

import httpx
import pytest
from psycopg import AsyncConnection
from vcr.cassette import Cassette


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

    cursor = await postgres.execute(
        """
        SELECT id, display_name, mail, job_title
        FROM user_ms_graph_sources
        WHERE upper_inf(valid_at) AND is_present
        ORDER BY id
        """
    )
    assert await cursor.fetchall() == [
        (
            "employee-1",
            "Redacted Employee 1",
            "employee-1@example.test",
            "Redacted Role",
        ),
        (
            "employee-2",
            "Redacted Employee 2",
            "employee-2@example.test",
            None,
        ),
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

    cursor = await postgres.execute(
        """
        SELECT id, valid_at, display_name, job_title
        FROM user_ms_graph_sources
        ORDER BY id, valid_at
        """
    )
    records_before = await cursor.fetchall()
    
    second = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    assert second.status_code == 200
    
    second_result = parse_sse(second.text)[-1][1]
    assert second_result["created_count"] == 0
    assert second_result["updated_count"] == 0
    assert second_result["unchanged_count"] == 2

    cursor = await postgres.execute(
        """
        SELECT id, valid_at, display_name, job_title
        FROM user_ms_graph_sources
        ORDER BY id, valid_at
        """
    )
    records_after = await cursor.fetchall()
    assert records_after == records_before
    assert len(records_after) == 2
    
    employee_one, employee_two = records_after
    
    assert employee_one[0] == "employee-1"
    assert employee_one[1].upper is None
    assert employee_two[0] == "employee-2"
    assert employee_two[1].upper is None
    
    assert vcr.play_count == 8


@pytest.mark.anyio
@pytest.mark.vcr("employee_source_limit_2.yaml", "employee_source_changed.yaml")
@pytest.mark.default_cassette("me.yaml")
async def test_employee_sync_updates_changed_records(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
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

    cursor = await postgres.execute(
        """
        SELECT id, lower(valid_at), upper(valid_at), display_name, job_title, is_present
        FROM user_ms_graph_sources
        ORDER BY id, lower(valid_at)
        """
    )
    versions = await cursor.fetchall()
    assert len(versions) == 3
    old, updated, unchanged = versions
    
    assert old[0] == updated[0] == "employee-1"
    assert old[1] < old[2]
    assert old[2] == updated[1]
    assert old[3:] == ("Redacted Employee 1", "Redacted Role", True)
    
    assert updated[2] is None
    assert updated[3:] == ("Redacted Employee 1", "Updated Role", True)
    
    assert unchanged[0] == "employee-2"
    assert unchanged[2] is None
    assert unchanged[3:] == ("Redacted Employee 2", None, True)
    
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
    
    before = await postgres.execute(
        """
        SELECT id, valid_at, is_present, display_name, given_name, surname, mail,
               company_name, department, job_title, skills, responsibilities, interests
        FROM user_ms_graph_sources
        ORDER BY id, lower(valid_at)
        """
    )
    published_before = await before.fetchall()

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

    after = await postgres.execute(
        """
        SELECT id, valid_at, is_present, display_name, given_name, surname, mail,
               company_name, department, job_title, skills, responsibilities, interests
        FROM user_ms_graph_sources
        ORDER BY id, lower(valid_at)
        """
    )
    assert await after.fetchall() == published_before
    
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

    response = await api_client.delete("/api/v1/employees/sync")
    
    assert response.status_code == 200
    assert response.json() == {"deleted": True}
    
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
        "Employee data cannot be reset while a sync is active or overrides exist"
    )
    
    cursor = await postgres.execute(
        "SELECT status FROM employee_sync_runs WHERE id = %s",
        (run_id,),
    )
    assert await cursor.fetchone() == ("running",)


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
