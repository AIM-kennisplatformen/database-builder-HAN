from collections.abc import Awaitable, Callable
from datetime import datetime
from hashlib import sha256
from typing import cast
from uuid import UUID

import anyio
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool
from typedb.driver import Transaction, TransactionType

from domain.models.annotations.payload import AnnotationPayload
from domain.models.annotations.publication import (
    AnnotationGraphChange,
    AnnotationGraphEntity,
    AnnotationGraphFact,
    AnnotationPublication,
    AnnotationPublicationConflict,
    AnnotationPublicationFile,
)
from domain.use_cases.annotation_projection import (
    build_annotation_projection,
    build_standalone_annotation_projection,
)
from infrastructure.annotations.graph import (
    apply_annotation_facts,
    find_existing_annotation_facts,
    read_annotation_provenance,
)
from infrastructure.annotations.publication.intent import (
    AnnotationPublicationFact,
    AnnotationPublicationIntent,
)
from infrastructure.annotations.publication.postgres import (
    clear_pending_intent,
    load_referenced_card_fields,
    load_retired_facts,
    read_file_revision,
    read_pending_intent,
    read_published_file,
    read_published_standalone,
    read_revision_timestamp,
    read_standalone_revision,
    record_deletion,
    record_publication,
    save_pending_intent,
)
from infrastructure.annotations.store import SavedAnnotation
from infrastructure.shared.postgres.graph_provenance import graph_publication_connection
from infrastructure.shared.typedb.client import TypeDbClient
from serialization.annotations import (
    annotation_graph_fact_adapter,
    annotation_payload_adapter,
)


def _get_fact_id(fact: AnnotationGraphFact) -> str:
    return sha256(annotation_graph_fact_adapter.dump_json(fact)).hexdigest()


def _is_document_identity(fact: AnnotationGraphFact) -> bool:
    return (
        isinstance(fact.target, AnnotationGraphEntity)
        and fact.target.kind == "document"
        and fact.attribute is None
        and fact.metadata_key is None
    )


class AnnotationPublisherPostgres:
    def __init__(self, pool: AsyncConnectionPool, typedb_client: TypeDbClient) -> None:
        self._pool = pool
        self._typedb_client = typedb_client

    async def save_file(
        self,
        drive_id: str,
        item_id: str,
        file_name: str,
        payload: AnnotationPayload,
        *,
        published_by: str,
        expected_edited_at: datetime | None,
        authorize_document: Callable[[str], Awaitable[None]],
    ) -> SavedAnnotation:
        async with graph_publication_connection(self._pool) as connection:
            await self._recover_publication(connection)
            changes = build_annotation_projection(payload, drive_id, item_id)
            for change in changes:
                target = change.fact.target
                if (
                    not change.create
                    and isinstance(target, AnnotationGraphEntity)
                    and target.kind == "document"
                ):
                    await authorize_document(target.id)
            row = await read_published_file(connection, drive_id, item_id)
            if (
                row is not None
                and annotation_payload_adapter.validate_python(row[0]) == payload
            ):
                return SavedAnnotation(
                    payload, cast(str, row[2]), cast(datetime, row[1])
                )
            current_edited_at = row[1] if row is not None else None
            if current_edited_at != expected_edited_at:
                raise AnnotationPublicationConflict(
                    "The annotation has changed. Reopen it before saving"
                )
            edited_at = await read_revision_timestamp(connection)
            _ = await self._publish_changes(
                connection,
                changes,
                edited_at=edited_at,
                published_by=published_by,
                file=AnnotationPublicationFile(
                    drive_id=drive_id, item_id=item_id, file_name=file_name
                ),
                payload=payload,
            )
            return SavedAnnotation(payload, published_by, edited_at)

    async def save_standalone(
        self,
        annotation_id: UUID,
        name: str,
        payload: AnnotationPayload,
        *,
        published_by: str,
        expected_edited_at: datetime | None,
    ) -> AnnotationPublication:
        async with graph_publication_connection(self._pool) as connection:
            await self._recover_publication(connection)
            row = await read_published_standalone(connection, annotation_id)
            if (
                row is not None
                and row[2] == name
                and annotation_payload_adapter.validate_python(row[0]) == payload
            ):
                return AnnotationPublication(
                    cast(datetime, row[1]), cast(datetime, row[3]), cast(str, row[4])
                )
            current_edited_at = row[1] if row is not None else None
            if current_edited_at != expected_edited_at:
                raise AnnotationPublicationConflict(
                    "The annotation has changed. Reopen it before saving"
                )
            edited_at = await read_revision_timestamp(connection)
            changes = build_standalone_annotation_projection(
                payload, str(annotation_id)
            )
            return await self._publish_changes(
                connection,
                changes,
                edited_at=edited_at,
                published_by=published_by,
                standalone_id=annotation_id,
                payload=payload,
                standalone_name=name,
            )

    async def delete_file(
        self,
        drive_id: str,
        item_id: str,
        file_name: str,
        *,
        published_by: str,
        expected_edited_at: datetime,
    ) -> None:
        file = AnnotationPublicationFile(
            drive_id=drive_id, item_id=item_id, file_name=file_name
        )
        async with graph_publication_connection(self._pool) as connection:
            await self._recover_publication(connection)
            row = await read_file_revision(connection, drive_id, item_id)
            if row is None:
                return
            if row[0] != expected_edited_at:
                raise AnnotationPublicationConflict(
                    "The annotation has changed. Reopen it before deleting"
                )
            await self._delete_annotation(
                connection, expected_edited_at, published_by, file=file
            )

    async def delete_standalone(
        self,
        annotation_id: UUID,
        *,
        published_by: str,
        expected_edited_at: datetime,
    ) -> None:
        async with graph_publication_connection(self._pool) as connection:
            await self._recover_publication(connection)
            row = await read_standalone_revision(connection, annotation_id)
            if row is None:
                return
            if row[0] != expected_edited_at:
                raise AnnotationPublicationConflict(
                    "The annotation has changed. Reopen it before deleting"
                )
            await self._delete_annotation(
                connection,
                expected_edited_at,
                published_by,
                standalone_id=annotation_id,
            )

    async def _delete_annotation(
        self,
        connection: AsyncConnection,
        edited_at: datetime,
        published_by: str,
        *,
        file: AnnotationPublicationFile | None = None,
        standalone_id: UUID | None = None,
    ) -> None:
        removals = await load_retired_facts(connection, file, standalone_id, ())
        intent = AnnotationPublicationIntent(
            drive_id=file.drive_id if file else None,
            item_id=file.item_id if file else None,
            file_name=file.file_name if file else None,
            standalone_id=standalone_id,
            edited_at=edited_at,
            published_by=published_by,
            changes=(),
            facts=(),
            removals=removals,
            payload=AnnotationPayload(),
            delete=True,
        )
        await save_pending_intent(connection, intent)
        _ = await self._apply_publication(connection, intent)

    async def _publish_changes(
        self,
        connection: AsyncConnection,
        projection: tuple[AnnotationGraphChange, ...],
        *,
        edited_at: datetime,
        published_by: str,
        payload: AnnotationPayload,
        file: AnnotationPublicationFile | None = None,
        standalone_id: UUID | None = None,
        standalone_name: str | None = None,
    ) -> AnnotationPublication:
        changes = projection + await load_referenced_card_fields(connection, projection)
        existing = await self._typedb_client.transaction(
            TransactionType.READ,
            lambda transaction: find_existing_annotation_facts(
                transaction, [change.fact for change in changes]
            ),
        )
        facts = tuple(
            AnnotationPublicationFact(
                fact_id=_get_fact_id(change.fact),
                fact=change.fact,
                created_by_annotation=change.create
                and change.fact not in existing
                and not _is_document_identity(change.fact),
            )
            for change in changes
        )
        removals = await load_retired_facts(
            connection, file, standalone_id, [fact.fact_id for fact in facts]
        )
        intent = AnnotationPublicationIntent(
            drive_id=file.drive_id if file else None,
            item_id=file.item_id if file else None,
            file_name=file.file_name if file else None,
            standalone_id=standalone_id,
            edited_at=edited_at,
            published_by=published_by,
            changes=changes,
            facts=facts,
            removals=removals,
            payload=payload,
            standalone_name=standalone_name,
        )
        await save_pending_intent(connection, intent)
        return await self._apply_publication(connection, intent)

    async def _recover_publication(self, connection: AsyncConnection) -> None:
        intent = await read_pending_intent(connection)
        if intent is not None:
            _ = await self._apply_publication(connection, intent)

    async def _apply_publication(
        self, connection: AsyncConnection, intent: AnnotationPublicationIntent
    ) -> AnnotationPublication:
        def publish(transaction: Transaction) -> frozenset[tuple[str, str]]:
            apply_annotation_facts(
                transaction,
                intent.changes,
                intent.removals,
                file=intent.file,
                edited_by=intent.published_by,
                edited_at=intent.edited_at,
            )
            provenance = read_annotation_provenance(transaction, intent.changes)
            transaction.commit()
            return provenance

        with anyio.CancelScope(shield=True):
            try:
                provenance = await self._typedb_client.transaction(
                    TransactionType.WRITE, publish
                )
            except AnnotationPublicationConflict:
                await clear_pending_intent(connection)
                raise
            if intent.delete:
                return await record_deletion(connection, intent)
            return await record_publication(connection, intent, provenance)
        raise RuntimeError("The annotation publication was interrupted")
