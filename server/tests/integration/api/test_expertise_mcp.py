import time
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg import AsyncConnection
from pydantic import SecretStr

from config import config
from dependencies import mcp as mcp_dependencies
from dependencies.studio_auth import STUDIO_TOKEN_LIFETIME
from domain.ports.expertise.search import (
    ExpertiseContactChannel,
    ExpertiseEvidence,
    ExpertiseMatch,
    ExpertisePerson,
    ExpertiseSearchRequest,
    ExpertiseSearchResult,
    ExpertiseTopic,
)
from src.mcp.server import mcp_app

_ACCEPT = {"Accept": "application/json, text/event-stream"}


@pytest.fixture
def studio_headers(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    key = Fernet.generate_key()
    monkeypatch.setattr(config.studio_auth, "service_key", SecretStr("test-service"))
    monkeypatch.setattr(config.studio_auth, "encryption_key", SecretStr(key.decode()))
    return {
        **_ACCEPT,
        "Host": "han-backend",
        "Authorization": "Bearer test-service",
        "X-HAN-Identity-Token": Fernet(key).encrypt(b"operator").decode(),
    }


@pytest.mark.anyio
@pytest.mark.vcr("employee_source_topics.yaml", allow_playback_repeats=True)
@pytest.mark.default_cassette("me.yaml")
async def test_mcp_finds_experts_using_synced_employee_topics(
    studio_headers: dict[str, str],
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
) -> None:
    async def find_matches(topic: str, max_hops: int = 1) -> list[dict[str, Any]]:
        response = await api_client.post(
            "/mcp/",
            headers=studio_headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "find_experts",
                    "arguments": {"topic": topic, "max_hops": max_hops},
                },
            },
        )
        assert response.status_code == 200
        result = response.json()["result"]
        assert not result["isError"], result
        matches: list[dict[str, Any]] = result["structuredContent"]["matches"]
        return matches

    sync = await api_client.post("/api/v1/employees/sync", json={"limit_count": 2})
    assert sync.status_code == 200
    assert "event: complete" in sync.text

    for topic, relationship, score in (
        ("Python", "competency", 1.0),
        ("Sustainability", "interest", 0.6),
        ("Project coordination", "responsibility", 0.8),
    ):
        matches = await find_matches(topic.swapcase())
        assert {match["person"]["name"] for match in matches} == {
            "Noor de Vries",
            "Sam de Vries",
        }
        assert len(matches) == 2
        for match in matches:
            assert match["score"] == score
            assert match["path"] == [
                {
                    "source": {"kind": "topic", "name": topic},
                    "relationship": relationship,
                    "target": match["person"],
                }
            ]

    assert await find_matches("pyth") == []

    # Leave the TypeDB relation in place to exercise missing publication backing.
    cursor = await postgres.execute(
        """DELETE FROM graph_provenance
           WHERE source_type = 'microsoft_graph' AND source_id = 'employee-1'
             AND fact_type = 'competency'"""
    )
    assert cursor.rowcount == 2
    assert [match["person"]["name"] for match in await find_matches("Python")] == [
        "Sam de Vries"
    ]

    topic = {"kind": "topic", "source": "local", "id": "training-topic"}
    project = {"kind": "project", "source": "local", "id": "training"}
    person = {"kind": "person", "source": "local", "id": "instructor"}
    saved = await api_client.put(
        f"/api/v1/annotations/{uuid4()}",
        json={
            "name": "Python training",
            "edited_at": None,
            "payload": {
                "entities": [
                    {**topic, "topic_name": "PYTHON"},
                    {**project, "project_name": "Python training"},
                    {**person, "given_name": "Casey", "surname": "Instructor"},
                ],
                "relations": [
                    {"kind": "topic_assignment", "topic": topic, "subject": project},
                    {
                        "kind": "project_management",
                        "project": project,
                        "person": person,
                    },
                ],
            },
        },
    )
    assert saved.status_code == 200, saved.text

    direct, indirect = await find_matches("pYtHoN", max_hops=2)
    assert direct["person"]["name"] == "Sam de Vries"
    assert indirect["person"]["name"] == "Casey Instructor"
    assert direct["path"][0]["source"] == {"kind": "topic", "name": "Python"}
    assert indirect["path"][0]["source"] == {"kind": "topic", "name": "PYTHON"}
    assert [step["relationship"] for step in indirect["path"]] == [
        "topic_assignment",
        "project_management",
    ]


def test_mcp_lists_expertise_only_after_authentication(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = Fernet.generate_key()
    monkeypatch.setattr(config.studio_auth, "service_key", SecretStr("test-service"))
    monkeypatch.setattr(config.studio_auth, "encryption_key", SecretStr(key.decode()))
    app = FastAPI(lifespan=mcp_app.lifespan)
    app.mount("/mcp", mcp_app)
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    headers = {
        **_ACCEPT,
        "Authorization": "Bearer test-service",
        "X-HAN-Identity-Token": Fernet(key).encrypt(b"test-reader").decode(),
    }

    call = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "find_experts", "arguments": {"topic": "Water safety"}},
    }

    async def find(
        request: ExpertiseSearchRequest, user_id: str
    ) -> ExpertiseSearchResult:
        assert user_id == "test-reader"
        person = ExpertisePerson(
            name="Casey",
            contact_channels=(ExpertiseContactChannel(emails=("casey@example.org",)),),
        )
        return ExpertiseSearchResult(
            topic=request.topic,
            matches=[
                ExpertiseMatch(
                    person=person,
                    score=1,
                    path=(
                        ExpertiseEvidence(
                            source=ExpertiseTopic(name=request.topic),
                            relationship="competency",
                            target=person,
                        ),
                    ),
                )
            ],
        )

    with TestClient(app, base_url="http://han-backend:8001") as client:
        denied = client.post("/mcp/", json=request, headers=_ACCEPT)
        tools = client.post(
            "/mcp",
            json=request,
            headers=headers,
        )
        unavailable = client.post("/mcp/", json=call, headers=headers)
        monkeypatch.setattr(
            mcp_dependencies,
            "get_application_state",
            lambda: SimpleNamespace(expertise_search=SimpleNamespace(find=find)),
        )
        expertise = client.post("/mcp/", json=call, headers=headers)

    assert denied.status_code == 401
    assert tools.status_code == 200
    assert str(tools.url.path) == "/mcp/"
    definitions = tools.json()["result"]["tools"]
    assert [tool["name"] for tool in definitions] == ["find_experts"]
    assert definitions[0]["inputSchema"]["required"] == ["topic"]
    assert set(definitions[0]["inputSchema"]["properties"]) == {
        "topic",
        "weights",
        "max_hops",
        "limit",
    }
    assert unavailable.status_code == 200
    failure = unavailable.json()["result"]
    assert failure["isError"]
    assert "HAN expertise lookup is unavailable" in failure["content"][0]["text"]

    assert expertise.status_code == 200
    result = expertise.json()["result"]
    assert not result["isError"]
    structured = result["structuredContent"]
    match = structured["matches"][0]
    assert (
        match["person"]
        == match["path"][0]["target"]
        == {
            "kind": "person",
            "name": "Casey",
            "given_name": None,
            "surname": None,
            "contact_channels": [
                {"emails": ["casey@example.org"], "phones": [], "websites": []}
            ],
        }
    )


@pytest.mark.parametrize(
    ("token_status", "status_code"),
    [("missing", 401), ("expired", 401), ("unconfigured", 503)],
)
def test_mcp_rejects_unavailable_authentication_before_dispatch(
    monkeypatch: pytest.MonkeyPatch, token_status: str, status_code: int
) -> None:
    key = Fernet.generate_key()
    monkeypatch.setattr(config.studio_auth, "service_key", SecretStr("test-service"))
    monkeypatch.setattr(
        config.studio_auth,
        "encryption_key",
        None if token_status == "unconfigured" else SecretStr(key.decode()),
    )
    app = FastAPI(lifespan=mcp_app.lifespan)
    app.mount("/mcp", mcp_app)
    headers = {**_ACCEPT, "Authorization": "Bearer test-service"}
    if token_status != "missing":
        issued_at = int(time.time())
        if token_status == "expired":
            issued_at -= STUDIO_TOKEN_LIFETIME + 1
        headers["X-HAN-Identity-Token"] = (
            Fernet(key).encrypt_at_time(b"test-reader", issued_at).decode()
        )

    with TestClient(app, base_url="http://localhost") as client:
        response = client.post(
            "/mcp/",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "find_experts",
                    "arguments": {"topic": "Water safety"},
                },
            },
            headers=headers,
        )

    assert response.status_code == status_code
