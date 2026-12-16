"""Dependencies for the FastMCP tools."""

from typing import Annotated

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.security.utils import get_authorization_scheme_param
from fastmcp.dependencies import CurrentRequest, Depends
from fastmcp.exceptions import ToolError
from starlette.middleware.base import RequestResponseEndpoint

from dependencies.studio_auth import decrypt_studio_identity, get_studio_token_cipher
from domain.ports.expertise.search import ExpertiseSearch
from state import get_application_state

_mcp_request = CurrentRequest()


async def authenticate_mcp_request(
    http_request: Request, call_next: RequestResponseEndpoint
) -> Response:
    headers = http_request.headers
    identity_token = headers.get("X-HAN-Identity-Token", "")
    scheme, credential = get_authorization_scheme_param(headers.get("Authorization"))
    if (
        scheme.lower() != "bearer"
        or not credential
        or not 1 <= len(identity_token) <= 2048
    ):
        return JSONResponse({"detail": "HAN sign-in required"}, status_code=401)
    try:
        cipher = await get_studio_token_cipher(
            HTTPAuthorizationCredentials(scheme=scheme, credentials=credential)
        )
        http_request.state.han_reader_id = decrypt_studio_identity(
            identity_token, cipher
        )
    except HTTPException as exc:
        if exc.status_code == 404:
            return JSONResponse(
                {"detail": "HAN MCP authentication is not configured"},
                status_code=503,
            )
        return JSONResponse(
            {"detail": "Unable to authenticate the HAN reader"},
            status_code=exc.status_code,
        )
    return await call_next(http_request)


def get_reader_id(http_request: Request = _mcp_request) -> str:
    reader_id = getattr(http_request.state, "han_reader_id", None)
    if not isinstance(reader_id, str) or not reader_id:
        raise ToolError("HAN sign-in required")
    return reader_id


def get_expertise_search(
    _reader_id: Annotated[str, Depends(get_reader_id)],
) -> ExpertiseSearch:
    try:
        search = get_application_state().expertise_search
    except RuntimeError as exc:
        raise ToolError("HAN expertise lookup is unavailable") from exc
    if search is None:
        raise ToolError("HAN expertise lookup is unavailable")
    return search
