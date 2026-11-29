from typing import Self

from httpx import Response
from kiota_abstractions.base_request_configuration import RequestConfiguration

class DeltaRequestBuilder:
    async def get(
        self, request_configuration: RequestConfiguration[object] | None = ...
    ) -> object | Response | None: ...
    def with_url(self, raw_url: str) -> Self: ...
