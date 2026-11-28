"""Boundary for converting source bytes into normalized sections and chunks."""

from typing import Protocol

from domain.models.documents.content_preparation import (
    ProcessedContent,
    SourceFile,
)


class ContentProcessor(Protocol):
    async def process(
        self, source: SourceFile, max_tokens: int
    ) -> ProcessedContent: ...
