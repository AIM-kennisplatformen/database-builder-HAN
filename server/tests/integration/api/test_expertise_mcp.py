import time
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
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
