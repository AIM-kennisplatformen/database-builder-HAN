"""Shared Studio service credential and reader token validation."""

from hmac import compare_digest
from typing import Annotated

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from config import config

STUDIO_TOKEN_LIFETIME = 3600
_studio_bearer = HTTPBearer(scheme_name="StudioServiceKey", auto_error=False)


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


def decrypt_studio_identity(identity_token: str, cipher: Fernet) -> str:
    try:
        return cipher.decrypt(identity_token, ttl=STUDIO_TOKEN_LIFETIME).decode()
    except (InvalidToken, ValueError) as exc:
        raise HTTPException(
            status_code=401, detail="Invalid or expired Studio identity token"
        ) from exc
