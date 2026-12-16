import time

import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from config import config
from dependencies.studio_auth import STUDIO_TOKEN_LIFETIME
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

    with TestClient(app, base_url="http://han-backend:8001") as client:
        denied = client.post("/mcp/", json=request, headers=_ACCEPT)
        tools = client.post(
            "/mcp",
            json=request,
            headers=headers,
        )
        expertise = client.post(
            "/mcp/",
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "find_experts",
                    "arguments": {"topic": "Water safety"},
                },
            },
            headers=headers,
        )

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
    # This app mounts only the MCP endpoint. Its graph service is unavailable.
    assert expertise.status_code == 200
    result = expertise.json()["result"]
    assert result["isError"]
    assert "HAN expertise lookup is unavailable" in result["content"][0]["text"]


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
