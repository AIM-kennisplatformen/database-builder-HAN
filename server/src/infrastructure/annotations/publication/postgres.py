from collections.abc import Sequence
from datetime import datetime
from typing import cast
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from domain.models.annotations.publication import (
    AnnotationGraphChange,
    AnnotationGraphEntity,
    AnnotationGraphFact,
    AnnotationPublication,
    AnnotationPublicationFile,
)
from infrastructure.annotations.publication.intent import AnnotationPublicationIntent
from infrastructure.shared.postgres.graph_provenance import (
    GraphProvenanceRecord,
    add_records,
)
from serialization.annotations import (
    annotation_graph_fact_adapter,
    annotation_payload_adapter,
)

_CLEAR_PUBLICATION_INTENT = "DELETE FROM annotation_publication_pending"


async def save_pending_intent(
    connection: AsyncConnection, intent: AnnotationPublicationIntent
) -> None:
    _ = await connection.execute(
        "INSERT INTO annotation_publication_pending (intent) VALUES (%s)",
        (Jsonb(intent.model_dump(mode="json")),),
    )


async def read_pending_intent(
    connection: AsyncConnection,
) -> AnnotationPublicationIntent | None:
    cursor = await connection.execute(
        "SELECT intent FROM annotation_publication_pending"
    )
    row = await cursor.fetchone()
    return (
        AnnotationPublicationIntent.model_validate(row[0]) if row is not None else None
    )


async def clear_pending_intent(connection: AsyncConnection) -> None:
    _ = await connection.execute(_CLEAR_PUBLICATION_INTENT)


async def read_published_file(
    connection: AsyncConnection, drive_id: str, item_id: str
) -> tuple[object, ...] | None:
    cursor = await connection.execute(
        """SELECT item.payload, item.edited_at, item.edited_by
           FROM annotation_drive_items AS item
           JOIN annotation_publications AS publication
             ON (item.drive_id, item.item_id, item.edited_at) =
                (publication.drive_id, publication.item_id, publication.edited_at)
           WHERE item.drive_id = %s AND item.item_id = %s""",
        (drive_id, item_id),
    )
    return await cursor.fetchone()


async def read_published_standalone(
    connection: AsyncConnection, annotation_id: UUID
) -> tuple[object, ...] | None:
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
    return await cursor.fetchone()


async def read_file_revision(
    connection: AsyncConnection, drive_id: str, item_id: str
) -> tuple[object, ...] | None:
    cursor = await connection.execute(
        "SELECT edited_at FROM annotation_drive_items WHERE drive_id = %s AND item_id = %s",
        (drive_id, item_id),
    )
    return await cursor.fetchone()


async def read_standalone_revision(
    connection: AsyncConnection, annotation_id: UUID
) -> tuple[object, ...] | None:
    cursor = await connection.execute(
        "SELECT edited_at FROM annotation_workspace_drafts WHERE id = %s",
        (annotation_id,),
    )
    return await cursor.fetchone()


async def read_revision_timestamp(connection: AsyncConnection) -> datetime:
    clock = await connection.execute("SELECT clock_timestamp()")
    clock_row = await clock.fetchone()
    if clock_row is None:
        raise RuntimeError("The annotation revision clock returned no row")
    return cast(datetime, clock_row[0])


async def load_referenced_card_fields(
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


async def load_retired_facts(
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


async def record_publication(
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


async def record_deletion(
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
