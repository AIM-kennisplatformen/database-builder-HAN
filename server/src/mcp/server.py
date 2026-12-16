"""Mount HAN tools on the Streamable HTTP MCP application."""

from fastmcp import FastMCP
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware

from dependencies.mcp import authenticate_mcp_request
from src.mcp.tools.expertise import mcp as expertise_mcp

mcp = FastMCP("HAN")
mcp.mount(expertise_mcp)

mcp_app = mcp.http_app(
    path="/",
    transport="streamable-http",
    stateless_http=True,
    json_response=True,
    allowed_hosts=["han-backend"],
    middleware=[Middleware(BaseHTTPMiddleware, dispatch=authenticate_mcp_request)],
)
