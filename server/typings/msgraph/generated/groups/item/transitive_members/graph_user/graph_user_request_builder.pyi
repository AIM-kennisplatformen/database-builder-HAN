from dataclasses import dataclass
from typing import Self

from httpx import Response
from kiota_abstractions.base_request_configuration import RequestConfiguration

class GraphUserRequestBuilder:
    async def get(
        self,
        request_configuration: RequestConfiguration[
            GraphUserRequestBuilderGetQueryParameters
        ]
        | None = ...,
    ) -> object | Response | None: ...
    def with_url(self, raw_url: str) -> Self: ...
    @dataclass
    class GraphUserRequestBuilderGetQueryParameters:
        select: list[str] | None = ...
