from typing import cast
from unittest.mock import AsyncMock, MagicMock

import anyio
import pytest

from domain.exceptions.document_ingest_errors import DocumentStageFailure
from domain.models.documents.content_preparation import (
    IngestedDocument,
    PreparedChunk,
    ProcessedContent,
    ProseSection,
    PublishedDocumentGeneration,
    SourceFile,
)
from domain.models.documents.document_ingestion import DocumentProcessingCandidate
from domain.use_cases.document_ingestion.processing import process_document


def _async_method(method: object) -> AsyncMock:
    return cast(AsyncMock, method)


@pytest.mark.anyio
async def test_vectorization_batches_respect_chunk_and_token_limits_in_order(
    source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    source.download.return_value = SourceFile("file.docx", b"content")
    candidate = DocumentProcessingCandidate(
        "drive-1", "item-many", "large.docx", "General", "v1", None
    )
    chunks = tuple(
        PreparedChunk(f"chunk-{index}", 1000 if index < 64 else 100, "large.docx")
        for index in range(130)
    )
    _async_method(processor.process).return_value = ProcessedContent(
        sections=(ProseSection(filename="large.docx", markdown="Text"),), chunks=chunks
    )
    token_counts = {
        f"chunk-{index}": chunk.token_count for index, chunk in enumerate(chunks)
    }
    vector_batches: list[tuple[str, ...]] = []
    actions: list[str] = []

    async def vectorize(texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        vector_batches.append(texts)
        actions.append(f"vectorize-{len(texts)}")
        return tuple((float(int(text.removeprefix("chunk-"))),) for text in texts)

    async def publish(_document: IngestedDocument) -> None:
        actions.append("publish")

    _async_method(vectorizer.vectorize).side_effect = vectorize
    _async_method(vector_store.publish).side_effect = publish
    generation = await process_document(
        "user-1",
        candidate,
        source,
        processor,
        vectorizer,
        vector_store,
        ingested_store,
        max_tokens=128,
        processing_policy_version="policy-v1",
    )
    assert [len(batch) for batch in vector_batches] == [50, 64, 16]
    assert all(len(batch) <= 64 for batch in vector_batches)
    assert all(
        sum(token_counts[text] for text in batch) <= 50000 for batch in vector_batches
    )
    assert tuple(text for batch in vector_batches for text in batch) == tuple(
        f"chunk-{index}" for index in range(130)
    )
    assert actions == ["vectorize-50", "vectorize-64", "vectorize-16", "publish"]
    published = _async_method(vector_store.publish).await_args
    assert published is not None
    document = published.args[0]
    assert tuple(chunk.text for chunk in document.chunks) == tuple(
        f"chunk-{index}" for index in range(130)
    )
    assert tuple(chunk.vector[0] for chunk in document.chunks) == tuple(
        float(index) for index in range(130)
    )
    assert generation.chunk_count == 130


@pytest.mark.anyio
async def test_single_oversized_chunk_is_sent_alone_and_succeeds(
    source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    source.download.return_value = SourceFile("file.docx", b"content")
    candidate = DocumentProcessingCandidate(
        "drive-1", "item-large", "large.docx", "General", "v1", None
    )
    _async_method(processor.process).return_value = ProcessedContent(
        sections=(ProseSection(filename="large.docx", markdown="Text"),),
        chunks=(PreparedChunk("oversized table row", 50001, "large.docx"),),
    )
    _async_method(vectorizer.vectorize).return_value = ((0.25, 0.75),)
    generation = await process_document(
        "user-1",
        candidate,
        source,
        processor,
        vectorizer,
        vector_store,
        ingested_store,
        max_tokens=128,
        processing_policy_version="policy-v1",
    )
    _async_method(vectorizer.vectorize).assert_awaited_once_with(
        ("oversized table row",)
    )
    published = _async_method(vector_store.publish).await_args
    assert published is not None
    assert len(published.args[0].chunks) == 1
    assert published.args[0].chunks[0].text == "oversized table row"
    assert generation.chunk_count == 1


@pytest.mark.anyio
@pytest.mark.parametrize("activation_state", ["active", "missing", "unavailable"])
async def test_uncertain_activation_checks_active_generation_before_discard(
    activation_state: str,
    source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    candidate = DocumentProcessingCandidate(
        "drive-1", "item-1", "guide.docx", "", "v1", None
    )
    source.download.return_value = SourceFile("guide.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="guide.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "guide.docx"),),
    )
    vectorizer.vectorize.return_value = ((0.1, 0.2),)

    async def activate(document: IngestedDocument) -> None:
        if activation_state == "active":
            ingested_store.get_active_generation.return_value = (
                PublishedDocumentGeneration(
                    document.generation_id,
                    "v1",
                    "policy-v1",
                    1,
                )
            )
        elif activation_state == "unavailable":
            ingested_store.get_active_generation.side_effect = RuntimeError(
                "TypeDB read unavailable"
            )
        raise RuntimeError("TypeDB activation response lost")

    ingested_store.mark_ingested.side_effect = activate
    if activation_state == "active":
        generation = await process_document(
            "user-1",
            candidate,
            source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
            processing_policy_version="policy-v1",
        )
        assert (
            generation.generation_id
            == vector_store.publish.await_args.args[0].generation_id
        )
    else:
        with pytest.raises(DocumentStageFailure) as failure:
            await process_document(
                "user-1",
                candidate,
                source,
                processor,
                vectorizer,
                vector_store,
                ingested_store,
                max_tokens=128,
                processing_policy_version="policy-v1",
            )
        assert failure.value.stage == "typedb"
    ingested_store.get_active_generation.assert_awaited_once_with("drive-1", "item-1")
    vector_store.publish.assert_awaited_once()
    if activation_state == "missing":
        vector_store.discard.assert_awaited_once_with(
            "drive-1",
            "item-1",
            vector_store.publish.await_args.args[0].generation_id,
        )
    else:
        vector_store.discard.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("boundary", ["vectorization", "before_activation"])
async def test_cancellation_before_activation_cleans_only_uploaded_generation(
    boundary: str,
    source: MagicMock,
    processor: MagicMock,
    vectorizer: MagicMock,
    vector_store: MagicMock,
    ingested_store: MagicMock,
) -> None:
    candidate = DocumentProcessingCandidate(
        "drive-1", "item-1", "guide.docx", "", "v1", None
    )
    source.download.return_value = SourceFile("guide.docx", b"content")
    processor.process.return_value = ProcessedContent(
        sections=(ProseSection(filename="guide.docx", markdown="Text"),),
        chunks=(PreparedChunk("Text", 1, "guide.docx"),),
    )

    async def vectorize(_texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        if boundary == "vectorization":
            cancellation.cancel()
            await anyio.lowlevel.checkpoint()
        return ((0.1, 0.2),)

    async def publish(_document: IngestedDocument) -> None:
        cancellation.cancel()

    vectorizer.vectorize.side_effect = vectorize
    vector_store.publish.side_effect = publish
    with anyio.CancelScope() as cancellation:
        await process_document(
            "user-1",
            candidate,
            source,
            processor,
            vectorizer,
            vector_store,
            ingested_store,
            max_tokens=128,
            processing_policy_version="policy-v1",
        )
    assert cancellation.cancelled_caught
    ingested_store.mark_ingested.assert_not_awaited()
    if boundary == "vectorization":
        vector_store.publish.assert_not_awaited()
        vector_store.discard.assert_not_awaited()
    else:
        vector_store.publish.assert_awaited_once()
        vector_store.discard.assert_awaited_once_with(
            "drive-1",
            "item-1",
            vector_store.publish.await_args.args[0].generation_id,
        )
