from asyncio import run, to_thread
from hmac import compare_digest
from threading import Lock
from time import time
from typing import Annotated

from azure.identity import InteractiveBrowserCredential
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from msgraph import GraphServiceClient
from pydantic import BaseModel, Field

from config import config

router = APIRouter(prefix="/api/v1/studio/auth", tags=["Studio authentication"])
_sign_in_lock = Lock()
_token_lifetime = 3600
_studio_bearer = HTTPBearer(scheme_name="StudioServiceKey", auto_error=False)


class StudioIdentityResponse(BaseModel):
    user_id: str


class StudioSignInResponse(StudioIdentityResponse):
    identity_token: str
    expires_at: int


class StudioIdentityResolveRequestBody(BaseModel):
    identity_token: str = Field(min_length=1, max_length=2048)


async def get_studio_token_cipher(
    authorization: Annotated[
        HTTPAuthorizationCredentials | None, Depends(_studio_bearer)
    ],
) -> Fernet:
    settings = config.studio_auth
    if settings.service_key is None or settings.encryption_key is None:
        raise HTTPException(status_code=404)
    if authorization is None or not compare_digest(
        authorization.credentials.encode(),
        settings.service_key.get_secret_value().encode(),
    ):
        raise HTTPException(status_code=401, detail="Invalid Studio service credential")
    try:
        return Fernet(settings.encryption_key.get_secret_value().encode())
    except ValueError as exc:
        raise HTTPException(
            status_code=503, detail="Invalid HAN encryption configuration"
        ) from exc


StudioTokenCipher = Annotated[Fernet, Depends(get_studio_token_cipher)]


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
        expires_at=issued_at + _token_lifetime,
    )


@router.post("/resolve")
async def resolve_studio_identity(
    body: StudioIdentityResolveRequestBody,
    cipher: StudioTokenCipher,
    response: Response,
) -> StudioIdentityResponse:
    try:
        user_id = cipher.decrypt(body.identity_token, ttl=_token_lifetime).decode()
    except (InvalidToken, ValueError) as exc:
        raise HTTPException(
            status_code=401, detail="Invalid or expired Studio identity token"
        ) from exc
    response.headers["Cache-Control"] = "no-store"
    return StudioIdentityResponse(user_id=user_id)
