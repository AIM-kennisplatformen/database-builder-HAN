from asyncio import run, to_thread
from threading import Lock
from time import time

from azure.identity import InteractiveBrowserCredential
from fastapi import APIRouter, HTTPException, Response
from msgraph import GraphServiceClient
from pydantic import BaseModel, Field

from config import config
from dependencies.studio_auth import (
    STUDIO_TOKEN_LIFETIME,
    StudioTokenCipher,
    decrypt_studio_identity,
)

router = APIRouter(prefix="/api/v1/studio/auth", tags=["Studio authentication"])
_sign_in_lock = Lock()


class StudioIdentityResponse(BaseModel):
    user_id: str


class StudioSignInResponse(StudioIdentityResponse):
    identity_token: str
    expires_at: int


class StudioIdentityResolveRequestBody(BaseModel):
    identity_token: str = Field(min_length=1, max_length=2048)


async def identify_studio_user() -> str:
    """Use a fresh browser credential for this Studio sign-in only."""
    with InteractiveBrowserCredential(
        tenant_id=config.graph.tenant_id,
        client_id=config.graph.client_id,
        redirect_uri=config.studio_auth.redirect_uri or config.graph.redirect_uri,
        timeout=120,
    ) as credential:
        client = GraphServiceClient(credentials=credential, scopes=[])
        client.request_adapter.base_url = "https://graph.microsoft.com/v1.0"
        user = await client.me.get()
        if user is None or not user.id:
            raise ValueError("Graph returned no current user ID")
        return user.id


def identify_studio_user_in_browser() -> str:
    if not _sign_in_lock.acquire(blocking=False):
        raise HTTPException(
            status_code=409, detail="A Studio sign-in is already in progress"
        )
    try:
        return run(identify_studio_user())
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Unable to sign in to HAN") from exc
    finally:
        _sign_in_lock.release()


@router.post("/token")
async def issue_studio_token(
    cipher: StudioTokenCipher, response: Response
) -> StudioSignInResponse:
    user_id = await to_thread(identify_studio_user_in_browser)

    issued_at = int(time())
    response.headers["Cache-Control"] = "no-store"
    return StudioSignInResponse(
        user_id=user_id,
        identity_token=cipher.encrypt_at_time(user_id.encode(), issued_at).decode(),
        expires_at=issued_at + STUDIO_TOKEN_LIFETIME,
    )


@router.post("/resolve")
async def resolve_studio_identity(
    body: StudioIdentityResolveRequestBody,
    cipher: StudioTokenCipher,
    response: Response,
) -> StudioIdentityResponse:
    user_id = decrypt_studio_identity(body.identity_token, cipher)
    response.headers["Cache-Control"] = "no-store"
    return StudioIdentityResponse(user_id=user_id)
