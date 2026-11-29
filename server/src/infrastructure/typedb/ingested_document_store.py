"""TypeDB adapter for active ingested document identity and generation."""

import json
from typing import override

from typedb.driver import TransactionType

from domain.models.documents.content_preparation import IngestedDocument
from domain.ports.documents.document_vector_store import IngestedDocumentStore
from infrastructure.typedb.base import TypeDbBase

_SCHEMA = """
define
attribute source-file-identity, value string;
attribute source-file-drive-id, value string;
attribute source-file-item-id, value string;
attribute source-file-title, value string;
attribute source-file-active-generation, value string;
entity source-file-ingestion,
  owns source-file-identity @key,
  owns source-file-drive-id,
  owns source-file-item-id,
  owns source-file-title,
  owns source-file-active-generation;
"""


class TypeDbIngestedDocumentStore(IngestedDocumentStore):
    """Create/update TypeDB document identity after a Qdrant generation is ready."""

    def __init__(self, base: TypeDbBase) -> None:
        self._base: TypeDbBase = base
        with self._base.transaction(TransactionType.SCHEMA) as transaction:
            _ = transaction.query(_SCHEMA).resolve()  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            transaction.commit()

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
                  $generation: string;
                match $document isa source-file-ingestion,
                  has source-file-identity == $identity;
                update $document has source-file-drive-id == $drive,
                  has source-file-item-id == $item,
                  has source-file-title == $title,
                  has source-file-active-generation == $generation;""",
                given_rows=[
                    {
                        "identity": identity,
                        "drive": document.drive_id,
                        "item": document.item_id,
                        "title": document.title,
                        "generation": document.generation_id,
                    }
                ],
            ).resolve()
            transaction.commit()
