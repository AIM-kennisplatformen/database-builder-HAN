"""TypeDB adapter for active ingested document identity and generation."""

import json
from collections.abc import Iterator
from typing import cast, override

from typedb.api.answer.concept_row import ConceptRow
from typedb.driver import Transaction, TransactionType

from domain.models.documents.content_preparation import (
    IngestedDocument,
    PublishedDocumentGeneration,
)
from domain.ports.documents.vector_store import IngestedDocumentStore
from infrastructure.shared.typedb.client import TypeDbClient


class TypeDbIngestedDocumentStore(IngestedDocumentStore):
    """Create/update TypeDB document identity after a Qdrant generation is ready."""

    def __init__(self, client: TypeDbClient) -> None:
        self._client: TypeDbClient = client

    @override
    async def get_active_generation(
        self, drive_id: str, item_id: str
    ) -> PublishedDocumentGeneration | None:
        return await self._client.transaction(
            TransactionType.READ,
            lambda transaction: self._get_active_generation(
                transaction, drive_id, item_id
            ),
        )

    def _get_active_generation(
        self, transaction: Transaction, drive_id: str, item_id: str
    ) -> PublishedDocumentGeneration | None:
        identity = json.dumps(
            [drive_id, item_id], ensure_ascii=False, separators=(",", ":")
        )
        answer = transaction.query(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            """given $identity: string;
            match $document isa source_file_ingestion,
              has source_file_identity == $identity,
              has source_file_active_generation $generation,
              has source_file_content_version $content,
              has source_file_processing_policy $policy,
              has source_file_chunk_count $chunks;
            select $generation, $content, $policy, $chunks;""",
            given_rows=[{"identity": identity}],
        ).resolve()
        rows = cast(Iterator[ConceptRow], cast(object, answer.as_concept_rows()))  # pyright: ignore[reportUnknownMemberType]
        row = next(rows, None)
        if row is None:
            return None
        values = tuple(
            row.get(name) for name in ("generation", "content", "policy", "chunks")
        )
        generation, content, policy, chunks = tuple(
            value.try_get_value() if value is not None else None for value in values
        )
        if (
            not isinstance(generation, str)
            or not generation
            or not isinstance(content, str)
            or not isinstance(policy, str)
            or not policy
            or not isinstance(chunks, int)
            or isinstance(chunks, bool)
            or chunks < 0
        ):
            return None
        return PublishedDocumentGeneration(generation, content or None, policy, chunks)

    @override
    async def mark_ingested(self, document: IngestedDocument) -> None:
        await self._client.transaction(
            TransactionType.WRITE,
            lambda transaction: self._mark_ingested(transaction, document),
        )

    def _mark_ingested(
        self, transaction: Transaction, document: IngestedDocument
    ) -> None:
        identity = json.dumps(
            [document.drive_id, document.item_id],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        _ = transaction.query(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            """given $identity: string;
            put $document isa source_file_ingestion,
              has source_file_identity == $identity;""",
            given_rows=[{"identity": identity}],
        ).resolve()
        _ = transaction.query(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            """given
              $identity: string,
              $drive: string,
              $item: string,
              $title: string,
              $generation: string,
              $content: string,
              $policy: string,
              $chunks: integer;
            match $document isa source_file_ingestion,
              has source_file_identity == $identity;
            update $document has source_file_drive_id == $drive,
              has source_file_item_id == $item,
              has source_file_title == $title,
              has source_file_active_generation == $generation,
              has source_file_content_version == $content,
              has source_file_processing_policy == $policy,
              has source_file_chunk_count == $chunks;""",
            given_rows=[
                {
                    "identity": identity,
                    "drive": document.drive_id,
                    "item": document.item_id,
                    "title": document.title,
                    "generation": document.generation_id,
                    "content": document.content_version or "",
                    "policy": document.processing_policy_version or "",
                    "chunks": len(document.chunks),
                }
            ],
        ).resolve()
        transaction.commit()
