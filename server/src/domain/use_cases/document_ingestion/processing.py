"""Download, prepare, embed, and publish one document generation."""

from uuid import uuid4

import anyio

from domain.exceptions.document_ingest_errors import (
    DocumentStageFailure,
    EmbeddingRequestFailure,
    QdrantUploadFailure,
)
from domain.exceptions.metadata_ingest_errors import MetadataSourceError
from domain.models.documents.content_preparation import (
    EmbeddedChunk,
    IngestedDocument,
    PreparedChunk,
    PublishedDocumentGeneration,
)
from domain.models.documents.document_ingestion import DocumentProcessingCandidate
from domain.ports.documents.content_processor import ContentProcessor
from domain.ports.documents.document_content_source import DocumentContentSource
from domain.ports.documents.document_vector_store import (
    DocumentVectorStore,
    IngestedDocumentStore,
)
from domain.ports.documents.document_vectorizer import DocumentVectorizer

_MAX_EMBEDDING_BATCH_CHUNKS = 64
_MAX_EMBEDDING_BATCH_TOKENS = 50_000


async def verify_content_version(
    candidate: DocumentProcessingCandidate, source: DocumentContentSource
) -> None:
    """Refuse to publish a known source version that Graph no longer reports."""
    if candidate.content_version is None:
        return
    try:
        current = await source.get_content_version(
            candidate.drive_id, candidate.item_id
        )
    except MetadataSourceError as exc:
        if exc.status_code not in (403, 404):
            raise
        raise DocumentStageFailure("source_changed", exc) from exc
    if current != candidate.content_version:
        raise DocumentStageFailure(
            "source_changed", ValueError("Document content changed after discovery")
        )


async def process_document(
    user_id: str,
    candidate: DocumentProcessingCandidate,
    source: DocumentContentSource,
    processor: ContentProcessor,
    vectorizer: DocumentVectorizer,
    vector_store: DocumentVectorStore,
    ingested_store: IngestedDocumentStore,
    *,
    max_tokens: int,
    processing_policy_version: str,
) -> PublishedDocumentGeneration:
    """Publish a complete document generation and return its identity and source versions."""
    try:
        source_file = await source.download(
            user_id, candidate.drive_id, candidate.item_id, candidate.name
        )
    except Exception as exc:
        raise DocumentStageFailure("download", exc) from exc
    try:
        processed = await processor.process(source_file, max_tokens)
        chunks = processed.chunks
    except Exception as exc:
        raise DocumentStageFailure("chunking", exc) from exc
    usable_chunks = tuple(chunk for chunk in chunks if chunk.markdown.strip())
    if not usable_chunks:
        raise DocumentStageFailure(
            "chunking", ValueError("No readable text was produced for this document")
        )
    texts = tuple(chunk.markdown for chunk in usable_chunks)
    vectors = await _vectorize_chunks(usable_chunks, vectorizer)
    generation_id = str(uuid4())
    embedded = tuple(
        EmbeddedChunk(
            index=index,
            text=text,
            vector=vector,
            page_number=usable_chunks[index].page_number,
            sheet_name=usable_chunks[index].sheet_name,
        )
        for index, (text, vector) in enumerate(zip(texts, vectors, strict=True))
    )
    document = IngestedDocument(
        drive_id=candidate.drive_id,
        item_id=candidate.item_id,
        title=candidate.name,
        generation_id=generation_id,
        chunks=embedded,
        content_version=candidate.content_version,
        processing_policy_version=processing_policy_version,
    )
    await verify_content_version(candidate, source)
    await _publish_document_generation(
        candidate, document, generation_id, vector_store, ingested_store
    )
    return PublishedDocumentGeneration(
        generation_id,
        candidate.content_version,
        processing_policy_version,
        len(embedded),
    )


async def _publish_document_generation(
    candidate: DocumentProcessingCandidate,
    document: IngestedDocument,
    generation_id: str,
    vector_store: DocumentVectorStore,
    ingested_store: IngestedDocumentStore,
) -> None:
    try:
        await vector_store.publish(document)
        await anyio.lowlevel.checkpoint()
    except BaseException as exc:
        await _discard_failed_generation(exc, candidate, generation_id, vector_store)
        if not isinstance(exc, Exception):
            raise
        diagnostics = exc.diagnostics if isinstance(exc, QdrantUploadFailure) else None
        raise DocumentStageFailure(
            "vector_store", exc, vector_store=diagnostics
        ) from exc
    try:
        with anyio.CancelScope(shield=True):
            await ingested_store.mark_ingested(document)
    except BaseException as exc:
        confirmed = await _verify_document_activation(
            exc, candidate, generation_id, vector_store, ingested_store
        )
        if confirmed and isinstance(exc, Exception):
            return
        if not isinstance(exc, Exception):
            raise
        raise DocumentStageFailure("typedb", exc) from exc


async def _verify_document_activation(
    exc: BaseException,
    candidate: DocumentProcessingCandidate,
    generation_id: str,
    vector_store: DocumentVectorStore,
    ingested_store: IngestedDocumentStore,
) -> bool:
    """Keep potentially active points when activation cannot be verified."""
    active = None
    try:
        with anyio.CancelScope(shield=True):
            active = await ingested_store.get_active_generation(
                candidate.drive_id, candidate.item_id
            )
    except Exception as lookup_error:  # noqa: BLE001 - activation may have committed
        exc.add_note(f"Could not verify TypeDB activation: {lookup_error}")
        return False
    if active is not None and active.generation_id == generation_id:
        return True
    await _discard_failed_generation(exc, candidate, generation_id, vector_store)
    return False


async def _discard_failed_generation(
    exc: BaseException,
    candidate: DocumentProcessingCandidate,
    generation_id: str,
    vector_store: DocumentVectorStore,
) -> None:
    try:
        with anyio.CancelScope(shield=True):
            await vector_store.discard(
                candidate.drive_id, candidate.item_id, generation_id
            )
    except Exception as discard_error:  # noqa: BLE001 - preserve original failure
        exc.add_note(f"Failed to discard incomplete Qdrant generation: {discard_error}")


async def _vectorize_chunks(
    chunks: tuple[PreparedChunk, ...], vectorizer: DocumentVectorizer
) -> list[tuple[float, ...]]:
    batches = _embedding_batches(chunks)
    vectors: list[tuple[float, ...]] = []
    for batch_index, batch in enumerate(batches, start=1):
        try:
            batch_vectors = await vectorizer.vectorize(
                tuple(chunk.markdown for chunk in batch)
            )
        except Exception as exc:
            diagnostics = None
            if isinstance(exc, EmbeddingRequestFailure):
                diagnostics = {
                    "chunk_count": len(chunks),
                    "estimated_input_tokens": sum(
                        chunk.token_count for chunk in chunks
                    ),
                    "batch_count": len(batches),
                    "failed_batch_index": batch_index,
                    "failed_batch_chunk_count": len(batch),
                    "failed_batch_estimated_input_tokens": sum(
                        chunk.token_count for chunk in batch
                    ),
                    "completed_batches": batch_index - 1,
                    "http_status": exc.status_code,
                    "attempt_count": exc.attempt_count,
                    "rate_limit_headers": exc.rate_limit_headers,
                }
            raise DocumentStageFailure(
                "vectorization", exc, vectorization=diagnostics
            ) from exc
        if len(batch_vectors) != len(batch):
            raise DocumentStageFailure(
                "vectorization",
                ValueError(
                    "Vectorizer returned a different number of vectors than chunks"
                ),
            )
        vectors.extend(batch_vectors)
    return vectors


def _embedding_batches(
    chunks: tuple[PreparedChunk, ...],
) -> tuple[tuple[PreparedChunk, ...], ...]:
    batches: list[tuple[PreparedChunk, ...]] = []
    current: list[PreparedChunk] = []
    current_tokens = 0
    for chunk in chunks:
        if current and (
            len(current) >= _MAX_EMBEDDING_BATCH_CHUNKS
            or current_tokens + chunk.token_count > _MAX_EMBEDDING_BATCH_TOKENS
        ):
            batches.append(tuple(current))
            current = []
            current_tokens = 0
        current.append(chunk)
        current_tokens += chunk.token_count
        if len(current) >= _MAX_EMBEDDING_BATCH_CHUNKS:
            batches.append(tuple(current))
            current = []
            current_tokens = 0
    if current:
        batches.append(tuple(current))
    return tuple(batches)
