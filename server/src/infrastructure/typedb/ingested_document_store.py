"""TypeDB adapter for active ingested document identity and generation."""

import json
from collections.abc import Iterator
from typing import cast, override

from typedb.api.answer.concept_row import ConceptRow
from typedb.driver import TransactionType

from domain.models.documents.content_preparation import (
    IngestedDocument,
    PublishedDocumentGeneration,
)
from domain.ports.documents.document_vector_store import IngestedDocumentStore
from infrastructure.typedb.base import TypeDbBase

_SCHEMA = """
define
attribute source-file-identity, value string;
attribute source-file-drive-id, value string;
attribute source-file-item-id, value string;
attribute source-file-title, value string;
attribute source-file-active-generation, value string;
attribute source-file-content-version, value string;
attribute source-file-processing-policy, value string;
attribute source-file-chunk-count, value integer;
entity source-file-ingestion,
  owns source-file-identity @key,
  owns source-file-drive-id,
  owns source-file-item-id,
  owns source-file-title,
  owns source-file-active-generation,
  owns source-file-content-version,
  owns source-file-processing-policy,
  owns source-file-chunk-count;
"""


class TypeDbIngestedDocumentStore(IngestedDocumentStore):
    """Create/update TypeDB document identity after a Qdrant generation is ready."""

    def __init__(self, base: TypeDbBase) -> None:
        self._base: TypeDbBase = base
        with self._base.transaction(TransactionType.SCHEMA) as transaction:
            _ = transaction.query(_SCHEMA).resolve()  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            transaction.commit()

    @override
    async def get_active_generation(
        self, drive_id: str, item_id: str
    ) -> PublishedDocumentGeneration | None:
        identity = json.dumps(
            [drive_id, item_id], ensure_ascii=False, separators=(",", ":")
        )
        with self._base.transaction(TransactionType.READ) as transaction:
            answer = transaction.query(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
                """given $identity: string;
                match $document isa source-file-ingestion,
                  has source-file-identity == $identity,
                  has source-file-active-generation $generation,
                  has source-file-content-version $content,
                  has source-file-processing-policy $policy,
                  has source-file-chunk-count $chunks;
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
            return PublishedDocumentGeneration(
                generation, content or None, policy, chunks
            )

    @override
    async def mark_ingested(self, document: IngestedDocument) -> None:
        identity = json.dumps(
            [document.drive_id, document.item_id],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        with self._base.transaction(TransactionType.WRITE) as transaction:
            _ = transaction.query(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
                """given $identity: string;
                put $document isa source-file-ingestion,
                  has source-file-identity == $identity;""",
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
                match $document isa source-file-ingestion,
                  has source-file-identity == $identity;
                update $document has source-file-drive-id == $drive,
                  has source-file-item-id == $item,
                  has source-file-title == $title,
                  has source-file-active-generation == $generation,
                  has source-file-content-version == $content,
                  has source-file-processing-policy == $policy,
                  has source-file-chunk-count == $chunks;""",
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
