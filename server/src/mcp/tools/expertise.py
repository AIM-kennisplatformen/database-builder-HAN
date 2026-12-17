"""MCP expertise discovery in the published HAN graph."""

import logging
from typing import Annotated

from fastmcp import FastMCP
from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field, StringConstraints

from dependencies.mcp import get_expertise_search, get_reader_id
from domain.exceptions.expertise_errors import ExpertiseReaderMismatch
from domain.models.expertise import ExpertiseWeights
from domain.ports.expertise.search import (
    ExpertiseSearch,
    ExpertiseSearchRequest,
    ExpertiseSearchResult,
)
from src.mcp.tools.expertise_weights import ExpertiseWeightsInput

_logger = logging.getLogger(__name__)
mcp = FastMCP("HAN Expertise")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
async def find_experts(
    topic: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1),
        Field(description="Full HAN topic name, matched case-insensitively."),
    ],
    weights: ExpertiseWeightsInput | None = None,
    max_hops: Annotated[
        int,
        Field(ge=1, le=8, strict=True, description="Use 1 for direct matches only."),
    ] = 3,
    limit: Annotated[int, Field(ge=1, le=50, strict=True)] = 10,
    *,
    reader_id: Annotated[str, Depends(get_reader_id)],
    search: Annotated[ExpertiseSearch, Depends(get_expertise_search)],
) -> ExpertiseSearchResult:
    """Find people connected to a HAN topic, with names, available contact channels, and their strongest evidence paths."""
    request = ExpertiseSearchRequest(
        topic=topic,
        weights=weights.to_domain() if weights is not None else ExpertiseWeights(),
        max_hops=max_hops,
        limit=limit,
    )
    try:
        return await search.find(request, reader_id)
    except ExpertiseReaderMismatch as exc:
        raise ToolError(str(exc)) from exc
    except Exception as exc:
        _logger.exception("HAN expertise lookup failed")
        raise ToolError("HAN expertise lookup is unavailable") from exc
