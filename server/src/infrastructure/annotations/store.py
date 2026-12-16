from dataclasses import dataclass
from datetime import datetime
from typing import cast

from psycopg.types.json import Jsonb

from domain.models.annotations.payload import AnnotationPayload
from domain.models.annotations.publication import AnnotationPublicationConflict
from infrastructure.shared.postgres.pool_store import PoolStorePostgres
from infrastructure.shared.postgres.transactions import pool_transaction
from serialization.annotations import annotation_payload_adapter


@dataclass(frozen=True)
class SavedAnnotation:
    payload: AnnotationPayload
    edited_by: str
    edited_at: datetime


def _parse_annotation(row: tuple[object, ...]) -> SavedAnnotation:
    payload, edited_by, edited_at = row
    return SavedAnnotation(
        annotation_payload_adapter.validate_python(payload),
        cast(str, edited_by),
        cast(datetime, edited_at),
    )


def _parse_written_annotation(row: tuple[object, ...] | None) -> SavedAnnotation:
    if row is None:
        raise RuntimeError("The annotation write returned no row")
    return _parse_annotation(row)


def serialize_annotation_payload(payload: AnnotationPayload) -> Jsonb:
    data = annotation_payload_adapter.dump_python(payload, mode="json")
    _ = annotation_payload_adapter.validate_python(data)
    return Jsonb(data)


class AnnotationStorePostgres(PoolStorePostgres):
    async def get_team_defaults(self, group_id: str) -> SavedAnnotation | None:
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """SELECT payload, edited_by, edited_at
                   FROM annotation_team_defaults WHERE group_id = %s""",
                (group_id,),
            )
            row = await cursor.fetchone()
            return _parse_annotation(row) if row is not None else None

    async def save_team_defaults(
        self, group_id: str, payload: AnnotationPayload, *, edited_by: str
    ) -> SavedAnnotation:
        values = (group_id, serialize_annotation_payload(payload), edited_by)
        async with pool_transaction(self._pool) as connection:
            cursor = await connection.execute(
                """INSERT INTO annotation_team_defaults (group_id, payload, edited_by)
                   VALUES (%s, %s, %s)
                   ON CONFLICT (group_id) DO UPDATE SET
                       payload = EXCLUDED.payload,
                       edited_by = EXCLUDED.edited_by,
                       edited_at = clock_timestamp()
                   RETURNING payload, edited_by, edited_at""",
                values,
            )
            return _parse_written_annotation(await cursor.fetchone())

    async def get_drive_item_annotation(
        self, drive_id: str, item_id: str, *, published_only: bool = False
    ) -> SavedAnnotation | None:
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """SELECT item.payload, item.edited_by, item.edited_at
                   FROM annotation_drive_items AS item
                   WHERE item.drive_id = %s AND item.item_id = %s
                     AND (NOT %s OR EXISTS (
                       SELECT 1 FROM annotation_publications AS publication
                       WHERE (publication.drive_id, publication.item_id, publication.edited_at) =
                             (item.drive_id, item.item_id, item.edited_at)
                     ))""",
                (drive_id, item_id, published_only),
            )
            row = await cursor.fetchone()
            return _parse_annotation(row) if row is not None else None

    async def save_drive_item_annotation(
        self, drive_id: str, item_id: str, payload: AnnotationPayload, *, edited_by: str
    ) -> SavedAnnotation:
        values = (drive_id, item_id, serialize_annotation_payload(payload), edited_by)
        async with pool_transaction(self._pool) as connection:
            cursor = await connection.execute(
                """INSERT INTO annotation_drive_items (drive_id, item_id, payload, edited_by)
                   VALUES (%s, %s, %s, %s)
                   ON CONFLICT (drive_id, item_id) DO UPDATE SET
                       payload = EXCLUDED.payload,
                       edited_by = EXCLUDED.edited_by,
                       edited_at = clock_timestamp()
                   RETURNING payload, edited_by, edited_at""",
                values,
            )
            return _parse_written_annotation(await cursor.fetchone())

    async def delete_team_defaults(
        self, group_id: str, *, expected_edited_at: datetime
    ) -> None:
        async with pool_transaction(self._pool) as connection:
            cursor = await connection.execute(
                "SELECT edited_at FROM annotation_team_defaults WHERE group_id = %s FOR UPDATE",
                (group_id,),
            )
            row = await cursor.fetchone()
            if row is None:
                return
            if row[0] != expected_edited_at:
                raise AnnotationPublicationConflict(
                    "The defaults have changed. Reopen them before deleting"
                )
            _ = await connection.execute(
                "DELETE FROM annotation_team_defaults WHERE group_id = %s", (group_id,)
            )

    async def delete_folder_annotation(
        self, drive_id: str, item_id: str, *, expected_edited_at: datetime
    ) -> None:
        async with pool_transaction(self._pool) as connection:
            cursor = await connection.execute(
                """SELECT edited_at FROM annotation_drive_items
                   WHERE drive_id = %s AND item_id = %s FOR UPDATE""",
                (drive_id, item_id),
            )
            row = await cursor.fetchone()
            if row is None:
                return
            if row[0] != expected_edited_at:
                raise AnnotationPublicationConflict(
                    "The template has changed. Reopen it before deleting"
                )
            _ = await connection.execute(
                "DELETE FROM annotation_drive_items WHERE drive_id = %s AND item_id = %s",
                (drive_id, item_id),
            )
