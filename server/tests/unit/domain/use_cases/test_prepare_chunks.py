from typing import cast
from unittest.mock import create_autospec

import pytest

from domain.models.documents.content_preparation import (
    PreparedChunk,
    ProcessedContent,
    ProseSection,
    SourceFile,
)
from domain.ports.documents.content_processor import ContentProcessor
from domain.ports.documents.metadata_extractor import MetadataExtractor
from domain.use_cases.document_ingestion import prepare_chunks


def _content() -> ProcessedContent:
    sections = (ProseSection(filename="guide.docx", markdown="Heading\n\nBody"),)
    chunks = (PreparedChunk("chunk", 4, "guide.docx", page_number=2),)
    return ProcessedContent(sections=sections, chunks=chunks)


@pytest.mark.anyio
async def test_domain_entrypoint_delegates_processing_and_returns_chunks() -> None:
    source = SourceFile("guide.docx", b"file bytes")
    content = _content()
    processor_mock = create_autospec(ContentProcessor, instance=True, spec_set=True)
    processor_mock.process.return_value = content
    processor = cast(ContentProcessor, processor_mock)

    chunks = await prepare_chunks(source, processor, max_tokens=128)

    processor_mock.process.assert_awaited_once_with(source, 128)
    assert chunks == content.chunks


@pytest.mark.anyio
async def test_domain_entrypoint_extracts_requested_metadata_and_attaches_it() -> None:
    content = _content()
    source = SourceFile("guide.docx", b"file bytes")
    processor_mock = create_autospec(ContentProcessor, instance=True, spec_set=True)
    processor_mock.process.return_value = content
    processor = cast(ContentProcessor, processor_mock)
    extractor_mock = create_autospec(MetadataExtractor, instance=True, spec_set=True)
    extractor_mock.extract.return_value = {"document_type": "guide", "year": 2026}
    extractor = cast(MetadataExtractor, extractor_mock)

    chunks = await prepare_chunks(
        source,
        processor,
        max_tokens=128,
        metadata_extractor=extractor,
        metadata_fields=("document_type", "year"),
    )

    extractor_mock.extract.assert_awaited_once_with(
        content.sections, ("document_type", "year")
    )
    assert chunks[0].metadata == {"document_type": "guide", "year": 2026}
    assert chunks[0].page_number == 2


@pytest.mark.anyio
async def test_domain_entrypoint_skips_metadata_when_fields_are_empty() -> None:
    content = _content()
    source = SourceFile("guide.docx", b"file bytes")
    processor_mock = create_autospec(ContentProcessor, instance=True, spec_set=True)
    processor_mock.process.return_value = content
    processor = cast(ContentProcessor, processor_mock)
    extractor_mock = create_autospec(MetadataExtractor, instance=True, spec_set=True)
    extractor_mock.extract.return_value = {"document_type": "guide"}
    extractor = cast(MetadataExtractor, extractor_mock)

    chunks = await prepare_chunks(
        source,
        processor,
        max_tokens=128,
        metadata_extractor=extractor,
    )

    extractor_mock.extract.assert_not_awaited()
    assert chunks == content.chunks


@pytest.mark.anyio
async def test_domain_entrypoint_requires_positive_token_budget() -> None:
    source = SourceFile("guide.docx", b"file bytes")
    processor_mock = create_autospec(ContentProcessor, instance=True, spec_set=True)
    processor = cast(ContentProcessor, processor_mock)

    with pytest.raises(ValueError, match="max_tokens must be positive"):
        await prepare_chunks(source, processor, max_tokens=0)

    processor_mock.process.assert_not_awaited()
