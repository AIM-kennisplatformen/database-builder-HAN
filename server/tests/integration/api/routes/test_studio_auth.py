from asyncio import run, wait_for
from time import time

import pytest
from azure.core.credentials import AccessToken
from azure.identity import InteractiveBrowserCredential
from cryptography.fernet import Fernet
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, AsyncHTTPTransport, Request, Response
from pydantic import SecretStr

from api.routes import studio_auth
from config import config


def test_studio_auth_issues_and_resolves_only_server_verified_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service_key = "a" * 32
    key = Fernet.generate_key()
    monkeypatch.setattr(
        config,
        "studio_auth",
        type(config.studio_auth)(
            service_key=SecretStr(service_key),
            encryption_key=SecretStr(key.decode()),
            redirect_uri="http://localhost:8101",
        ),
    )
    credentials: list[InteractiveBrowserCredential] = []

    def complete_microsoft_sign_in(
        credential: InteractiveBrowserCredential, *_scopes: str, **_kwargs: object
    ) -> AccessToken:
        credentials.append(credential)
        return AccessToken("delegated-graph-token", int(time()) + 600)

    async def respond_to_graph(
        _transport: AsyncHTTPTransport, request: Request
    ) -> Response:
        assert request.method == "GET"
        assert str(request.url) == "https://graph.microsoft.com/v1.0/me"
        assert request.headers["Authorization"] == "Bearer delegated-graph-token"
        return Response(200, json={"id": "graph-user-id"})

    monkeypatch.setattr(
        InteractiveBrowserCredential, "get_token", complete_microsoft_sign_in
    )
    monkeypatch.setattr(AsyncHTTPTransport, "handle_async_request", respond_to_graph)

    app = FastAPI()
    app.include_router(studio_auth.router)

    async def exercise() -> None:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            path = "/api/v1/studio/auth"
            assert (await client.post(f"{path}/token")).status_code == 401
            assert credentials == []

            headers = {"Authorization": f"Bearer {service_key}"}
            reply = await wait_for(
                client.post(
                    f"{path}/token", headers=headers, json={"user_id": "spoof"}
                ),
                timeout=5,
            )
            assert reply.status_code == 200
            assert reply.headers["Cache-Control"] == "no-store"
            data = reply.json()
            token = data["identity_token"]
            assert data["user_id"] == "graph-user-id"
            assert "graph-user-id" not in token
            assert len(credentials) == 1

            reply = await client.post(
                f"{path}/resolve", headers=headers, json={"identity_token": token}
            )
            assert reply.json() == {"user_id": "graph-user-id"}
            expired = (
                Fernet(key)
                .encrypt_at_time(b"graph-user-id", int(time()) - 3601)
                .decode()
            )
            for invalid in ("invalid-token", expired):
                reply = await client.post(
                    f"{path}/resolve", headers=headers, json={"identity_token": invalid}
                )
                assert reply.status_code == 401
            assert len(credentials) == 1

    run(exercise())
