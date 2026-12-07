"""Persist canonical SharePoint document identities in TypeDB."""

import json
from typing import override

from typedb.driver import Transaction, TransactionType

from domain.models.documents.content_preparation import IngestedDocument
from domain.ports.documents.vector_store import IngestedDocumentStore
from infrastructure.shared.typedb.client import TypeDbClient


class TypeDbIngestedDocumentStore(IngestedDocumentStore):
    """Upsert document identity while preserving editor-supplied titles."""

    def __init__(self, client: TypeDbClient) -> None:
        self._client: TypeDbClient = client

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
        _ = transaction.query(
            """given $identity: string;
            put $document isa document, has document_id == $identity;""",
            given_rows=[{"identity": identity}],
        ).resolve()
        _ = transaction.query(
            """given
              $identity: string, $drive: string, $item: string, $file_name: string;
            match $document isa document, has document_id == $identity;
            update $document has drive_id == $drive,
              has item_id == $item,
              has file_name == $file_name;""",
            given_rows=[
                {
                    "identity": identity,
                    "drive": document.drive_id,
                    "item": document.item_id,
                    "file_name": document.title,
                }
            ],
        ).resolve()
        transaction.commit()
