from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from json import dumps
from typing import cast
from uuid import UUID

import anyio
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from typedb.driver import Transaction, TransactionType

from domain.models.annotations.payload import AnnotationPayload
from domain.models.annotations.publication import (
    AnnotationGraphChange,
    AnnotationGraphEntity,
    AnnotationGraphFact,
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
from infrastructure.annotations.store import SavedAnnotation
from infrastructure.shared.postgres.graph_provenance import (
    GraphProvenanceRecord,
    add_records,
    graph_publication_connection,
)
from infrastructure.shared.typedb.client import TypeDbClient
from serialization.annotations import (
    AnnotationModel,
    AnnotationPayloadValue,
    annotation_graph_fact_adapter,
    annotation_payload_adapter,
)

_CLEAR_PUBLICATION_INTENT = "DELETE FROM annotation_publication_pending"


@dataclass(frozen=True)
class AnnotationPublication:
    edited_at: datetime
    published_at: datetime
    published_by: str


class AnnotationPublicationFact(AnnotationModel):
    fact_id: str
    fact: AnnotationGraphFact
    created_by_annotation: bool


class AnnotationPublicationIntent(AnnotationModel):
    drive_id: str | None = None
    item_id: str | None = None
    file_name: str | None = None
    standalone_id: UUID | None = None
    edited_at: datetime
    published_by: str
    changes: tuple[AnnotationGraphChange, ...]
    facts: tuple[AnnotationPublicationFact, ...]
    removals: tuple[AnnotationGraphFact, ...]
    payload: AnnotationPayloadValue
    standalone_name: str | None = None
    delete: bool = False

    @property
    def file(self) -> AnnotationPublicationFile | None:
        if self.standalone_id is not None or self.delete:
            return None
        if self.drive_id is None or self.item_id is None or self.file_name is None:
            raise RuntimeError(
                "The file publication intent is missing its SharePoint identity"
            )
        return AnnotationPublicationFile(
            drive_id=self.drive_id, item_id=self.item_id, file_name=self.file_name
        )

    @property
    def source_id(self) -> str:
        if self.standalone_id is not None:
            return str(self.standalone_id)
        return dumps(
            [self.drive_id, self.item_id], ensure_ascii=False, separators=(",", ":")
        )


def _get_fact_id(fact: AnnotationGraphFact) -> str:
    return sha256(annotation_graph_fact_adapter.dump_json(fact)).hexdigest()


async def _load_referenced_card_fields(
    connection: AsyncConnection, changes: Sequence[AnnotationGraphChange]
) -> tuple[AnnotationGraphChange, ...]:
    card_ids = [
        target.id
        for change in changes
        if not change.create
        and isinstance(target := change.fact.target, AnnotationGraphEntity)
        and target.kind == "contact_card"
    ]
    if not card_ids:
        return ()
    cursor = await connection.execute(
        """SELECT fact FROM annotation_graph_facts WHERE created_by_annotation
           AND fact #>> '{target,kind}' = 'contact_card'
           AND fact ->> 'attribute' IS NOT NULL
           AND fact #>> '{target,id}' = ANY(%s)""",
        (card_ids,),
    )
    return tuple(
        AnnotationGraphChange(
            fact=annotation_graph_fact_adapter.validate_python(row[0]), create=False
        )
        for row in await cursor.fetchall()
    )


async def _load_retired_facts(
    connection: AsyncConnection,
    file: AnnotationPublicationFile | None,
    standalone_id: UUID | None,
    keep_ids: Sequence[str],
) -> tuple[AnnotationGraphFact, ...]:
    cursor = await connection.execute(
        """SELECT fact.fact FROM annotation_graph_facts AS fact
           JOIN annotation_fact_sources AS owned USING (fact_id)
           WHERE (owned.drive_id, owned.item_id, owned.standalone_id)
                 IS NOT DISTINCT FROM (%s::text, %s::text, %s::uuid)
             AND fact.created_by_annotation AND NOT (fact.fact_id = ANY(%s))
             AND NOT EXISTS (
               SELECT 1 FROM annotation_fact_sources AS other
               WHERE other.fact_id = fact.fact_id
                 AND (other.drive_id, other.item_id, other.standalone_id)
                     IS DISTINCT FROM (owned.drive_id, owned.item_id, owned.standalone_id)
             )""",
        (
            file.drive_id if file else None,
            file.item_id if file else None,
            standalone_id,
            list(keep_ids),
        ),
    )
    return tuple(
        annotation_graph_fact_adapter.validate_python(row[0])
        for row in await cursor.fetchall()
    )


async def _record_publication(
    connection: AsyncConnection,
    intent: AnnotationPublicationIntent,
    provenance: frozenset[tuple[str, str]],
) -> AnnotationPublication:
    async with connection.transaction():
        if intent.standalone_id is None:
            _ = await connection.execute(
                """INSERT INTO annotation_drive_items
                       (drive_id, item_id, payload, edited_by, edited_at)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (drive_id, item_id) DO UPDATE SET
                       payload = EXCLUDED.payload, edited_by = EXCLUDED.edited_by,
                       edited_at = EXCLUDED.edited_at""",
                (
                    intent.drive_id,
                    intent.item_id,
                    Jsonb(
                        annotation_payload_adapter.dump_python(
                            intent.payload, mode="json"
                        )
                    ),
                    intent.published_by,
                    intent.edited_at,
                ),
            )
        else:
            if intent.standalone_name is None:
                raise RuntimeError("The standalone annotation has no name")
            _ = await connection.execute(
                """INSERT INTO annotation_workspace_drafts
                       (id, name, payload, edited_by, edited_at)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (id) DO UPDATE SET
                       name = EXCLUDED.name, payload = EXCLUDED.payload,
                       edited_by = EXCLUDED.edited_by, edited_at = EXCLUDED.edited_at""",
                (
                    intent.standalone_id,
                    intent.standalone_name,
                    Jsonb(
                        annotation_payload_adapter.dump_python(
                            intent.payload, mode="json"
                        )
                    ),
                    intent.published_by,
                    intent.edited_at,
                ),
            )
        published_at = await _record_publication_receipt(connection, intent)
        _ = await connection.execute(
            """INSERT INTO annotation_graph_facts (fact_id, fact, created_by_annotation)
               SELECT fact_id, fact, created_by_annotation
               FROM jsonb_to_recordset(%s) AS input(fact_id TEXT, fact JSONB, created_by_annotation BOOLEAN)
               ON CONFLICT (fact_id) DO NOTHING""",
            (Jsonb([fact.model_dump(mode="json") for fact in intent.facts]),),
        )
        await _replace_fact_support(connection, intent)
        _ = await connection.execute(
            """DELETE FROM annotation_graph_facts AS fact
               WHERE NOT EXISTS (SELECT 1 FROM annotation_fact_sources AS source WHERE source.fact_id = fact.fact_id)"""
        )
        _ = await connection.execute(
            "DELETE FROM graph_provenance WHERE source_type = 'annotation' AND source_id = %s",
            (intent.source_id,),
        )
        await add_records(
            connection,
            [
                GraphProvenanceRecord("annotation", intent.source_id, 0, kind, fact_id)
                for kind, fact_id in provenance
            ],
        )
        _ = await connection.execute(_CLEAR_PUBLICATION_INTENT)
    return AnnotationPublication(intent.edited_at, published_at, intent.published_by)


async def _record_deletion(
    connection: AsyncConnection, intent: AnnotationPublicationIntent
) -> AnnotationPublication:
    async with connection.transaction():
        if intent.standalone_id is None:
            parameters = (intent.drive_id, intent.item_id)
            _ = await connection.execute(
                "DELETE FROM annotation_graph_support WHERE drive_id = %s AND item_id = %s",
                parameters,
            )
            _ = await connection.execute(
                "DELETE FROM annotation_publications WHERE drive_id = %s AND item_id = %s",
                parameters,
            )
            _ = await connection.execute(
                "DELETE FROM annotation_drive_items WHERE drive_id = %s AND item_id = %s",
                parameters,
            )
        else:
            parameters = (intent.standalone_id,)
            _ = await connection.execute(
                "DELETE FROM annotation_workspace_support WHERE annotation_id = %s",
                parameters,
            )
            _ = await connection.execute(
                "DELETE FROM annotation_workspace_publications WHERE annotation_id = %s",
                parameters,
            )
            _ = await connection.execute(
                "DELETE FROM annotation_workspace_drafts WHERE id = %s", parameters
            )
        _ = await connection.execute(
            """DELETE FROM annotation_graph_facts AS fact
               WHERE NOT EXISTS (SELECT 1 FROM annotation_fact_sources AS source WHERE source.fact_id = fact.fact_id)"""
        )
        _ = await connection.execute(
            "DELETE FROM graph_provenance WHERE source_type = 'annotation' AND source_id = %s",
            (intent.source_id,),
        )
        _ = await connection.execute(_CLEAR_PUBLICATION_INTENT)
    return AnnotationPublication(
        intent.edited_at, intent.edited_at, intent.published_by
    )


async def _record_publication_receipt(
    connection: AsyncConnection, intent: AnnotationPublicationIntent
) -> datetime:
    if intent.standalone_id is None:
        cursor = await connection.execute(
            """INSERT INTO annotation_publications
                   (drive_id, item_id, edited_at, published_by, published_at)
               VALUES (%s, %s, %s, %s, clock_timestamp())
               ON CONFLICT (drive_id, item_id) DO UPDATE SET
                   edited_at = EXCLUDED.edited_at, published_by = EXCLUDED.published_by,
                   published_at = EXCLUDED.published_at
               RETURNING published_at""",
            (intent.drive_id, intent.item_id, intent.edited_at, intent.published_by),
        )
    else:
        cursor = await connection.execute(
            """INSERT INTO annotation_workspace_publications
                   (annotation_id, edited_at, published_by, published_at)
               VALUES (%s, %s, %s, clock_timestamp())
               ON CONFLICT (annotation_id) DO UPDATE SET
                   edited_at = EXCLUDED.edited_at, published_by = EXCLUDED.published_by,
                   published_at = EXCLUDED.published_at
               RETURNING published_at""",
            (intent.standalone_id, intent.edited_at, intent.published_by),
        )
    row = await cursor.fetchone()
    if row is None:
        raise RuntimeError("The annotation publication returned no row")
    return cast(datetime, row[0])


async def _replace_fact_support(
    connection: AsyncConnection, intent: AnnotationPublicationIntent
) -> None:
    fact_ids = [fact.fact_id for fact in intent.facts]
    if intent.standalone_id is None:
        _ = await connection.execute(
            "DELETE FROM annotation_graph_support WHERE drive_id = %s AND item_id = %s",
            (intent.drive_id, intent.item_id),
        )
        _ = await connection.execute(
            """INSERT INTO annotation_graph_support (drive_id, item_id, fact_id)
               SELECT %s, %s, unnest(%s::text[])""",
            (intent.drive_id, intent.item_id, fact_ids),
        )
    else:
        _ = await connection.execute(
            "DELETE FROM annotation_workspace_support WHERE annotation_id = %s",
            (intent.standalone_id,),
        )
        _ = await connection.execute(
            """INSERT INTO annotation_workspace_support (annotation_id, fact_id)
               SELECT %s, unnest(%s::text[])""",
            (intent.standalone_id, fact_ids),
        )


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
            cursor = await connection.execute(
                """SELECT item.payload, item.edited_at, item.edited_by
                   FROM annotation_drive_items AS item
                   JOIN annotation_publications AS publication
                     ON (item.drive_id, item.item_id, item.edited_at) =
                        (publication.drive_id, publication.item_id, publication.edited_at)
                   WHERE item.drive_id = %s AND item.item_id = %s""",
                (drive_id, item_id),
            )
            row = await cursor.fetchone()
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
            clock = await connection.execute("SELECT clock_timestamp()")
            clock_row = await clock.fetchone()
            if clock_row is None:
                raise RuntimeError("The annotation revision clock returned no row")
            edited_at = cast(datetime, clock_row[0])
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
            cursor = await connection.execute(
                """SELECT draft.payload, draft.edited_at, draft.name,
                          publication.published_at, publication.published_by
                   FROM annotation_workspace_drafts AS draft
                   JOIN annotation_workspace_publications AS publication
                     ON (draft.id, draft.edited_at) =
                        (publication.annotation_id, publication.edited_at)
                   WHERE draft.id = %s""",
                (annotation_id,),
            )
            row = await cursor.fetchone()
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
            clock = await connection.execute("SELECT clock_timestamp()")
            clock_row = await clock.fetchone()
            if clock_row is None:
                raise RuntimeError("The annotation revision clock returned no row")
            edited_at = cast(datetime, clock_row[0])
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
            cursor = await connection.execute(
                "SELECT edited_at FROM annotation_drive_items WHERE drive_id = %s AND item_id = %s",
                (drive_id, item_id),
            )
            row = await cursor.fetchone()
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
            cursor = await connection.execute(
                "SELECT edited_at FROM annotation_workspace_drafts WHERE id = %s",
                (annotation_id,),
            )
            row = await cursor.fetchone()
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
        removals = await _load_retired_facts(connection, file, standalone_id, ())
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
        _ = await connection.execute(
            "INSERT INTO annotation_publication_pending (intent) VALUES (%s)",
            (Jsonb(intent.model_dump(mode="json")),),
        )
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
        changes = projection + await _load_referenced_card_fields(
            connection, projection
        )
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
        removals = await _load_retired_facts(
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
        _ = await connection.execute(
            "INSERT INTO annotation_publication_pending (intent) VALUES (%s)",
            (Jsonb(intent.model_dump(mode="json")),),
        )
        return await self._apply_publication(connection, intent)

    async def _recover_publication(self, connection: AsyncConnection) -> None:
        cursor = await connection.execute(
            "SELECT intent FROM annotation_publication_pending"
        )
        row = await cursor.fetchone()
        if row is not None:
            _ = await self._apply_publication(
                connection, AnnotationPublicationIntent.model_validate(row[0])
            )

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
                _ = await connection.execute(_CLEAR_PUBLICATION_INTENT)
                raise
            if intent.delete:
                return await _record_deletion(connection, intent)
            return await _record_publication(connection, intent, provenance)
        raise RuntimeError("The annotation publication was interrupted")
