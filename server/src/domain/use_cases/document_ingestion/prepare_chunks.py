"""Prepare Markdown chunks from a source document."""

from domain.models.documents.content_preparation import PreparedChunk, SourceFile
from domain.ports.documents.content_processor import ContentProcessor
from domain.ports.documents.metadata_extractor import MetadataExtractor


async def prepare_chunks(
    source: SourceFile,
    processor: ContentProcessor,
    *,
    max_tokens: int,
    metadata_extractor: MetadataExtractor | None = None,
    metadata_fields: tuple[str, ...] = (),
) -> tuple[PreparedChunk, ...]:
    """Normalize, optionally extract metadata, then chunk within the token budget.

    The caller downloads a source file through its content source before calling
    this function. Keeping that download upstream leaves normalization independent
    of Graph and other content sources. Prose chunks respect ``max_tokens``;
    table rows remain intact when an individual row is larger than that budget.
    Extracted metadata is attached to every chunk, and source location comes from
    its normalized section.
    """
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")
    processed = await processor.process(source, max_tokens)
    metadata = (
        await metadata_extractor.extract(processed.sections, metadata_fields)
        if metadata_extractor is not None and metadata_fields
        else {}
    )
    chunks = processed.chunks
    if not metadata:
        return chunks
    return tuple(
        PreparedChunk(
            markdown=chunk.markdown,
            token_count=chunk.token_count,
            filename=chunk.filename,
            page_number=chunk.page_number,
            sheet_name=chunk.sheet_name,
            metadata={**chunk.metadata, **metadata},
        )
        for chunk in chunks
    )
