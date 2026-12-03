"""Interface for embedding a batch of document passages."""

from typing import Protocol


class DocumentVectorizer(Protocol):
    async def vectorize(
        self, texts: tuple[str, ...]
    ) -> tuple[tuple[float, ...], ...]: ...

    async def aclose(self) -> None: ...
