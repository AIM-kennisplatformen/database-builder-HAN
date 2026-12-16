"""Search for expertise visible to the authenticated reader."""

from typing import Protocol

from domain.models.expertise import ExpertiseSearchRequest, ExpertiseSearchResult


class ExpertiseSearch(Protocol):
    async def find(
        self, request: ExpertiseSearchRequest, user_id: str
    ) -> ExpertiseSearchResult: ...
