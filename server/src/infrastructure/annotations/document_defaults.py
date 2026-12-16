from dataclasses import dataclass
from datetime import datetime
from typing import cast

from psycopg.types.json import Jsonb

from domain.models.annotations.document_defaults import DocumentDefaultsPayload
from domain.models.annotations.publication import AnnotationPublicationConflict
from infrastructure.shared.postgres.pool_store import PoolStorePostgres
from infrastructure.shared.postgres.transactions import pool_transaction
from serialization.annotations import document_defaults_adapter


@dataclass(frozen=True)
class SavedDocumentDefaults:
    payload: DocumentDefaultsPayload
    edited_by: str
    edited_at: datetime


def _parse_defaults(row: tuple[object, ...]) -> SavedDocumentDefaults:
    payload, edited_by, edited_at = row
    return SavedDocumentDefaults(
        document_defaults_adapter.validate_python(payload),
        cast(str, edited_by),
        cast(datetime, edited_at),
    )


class DocumentDefaultsStorePostgres(PoolStorePostgres):
    async def get_defaults(
        self, drive_id: str, folder_ids: list[str]
    ) -> dict[str, SavedDocumentDefaults]:
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """SELECT folder_id, payload, edited_by, edited_at
                   FROM annotation_document_defaults
                   WHERE drive_id = %s AND folder_id = ANY(%s)""",
                (drive_id, folder_ids),
            )
            return {
                cast(str, row[0]): _parse_defaults(row[1:])
                for row in await cursor.fetchall()
            }

    async def save_defaults(
        self,
        drive_id: str,
        folder_id: str,
        payload: DocumentDefaultsPayload,
        *,
        edited_by: str,
        expected_edited_at: datetime | None,
    ) -> SavedDocumentDefaults:
        data = Jsonb(
            document_defaults_adapter.dump_python(
                payload.assign_entity_ids(), mode="json"
            )
        )
        async with pool_transaction(self._pool) as connection:
            if expected_edited_at is None:
                cursor = await connection.execute(
                    """INSERT INTO annotation_document_defaults
                           (drive_id, folder_id, payload, edited_by)
                       VALUES (%s, %s, %s, %s)
                       ON CONFLICT DO NOTHING
                       RETURNING payload, edited_by, edited_at""",
                    (drive_id, folder_id, data, edited_by),
                )
            else:
                cursor = await connection.execute(
                    """UPDATE annotation_document_defaults
                       SET payload = %s, edited_by = %s, edited_at = clock_timestamp()
                       WHERE drive_id = %s AND folder_id = %s AND edited_at = %s
                       RETURNING payload, edited_by, edited_at""",
                    (data, edited_by, drive_id, folder_id, expected_edited_at),
                )
            row = await cursor.fetchone()
            if row is None:
                raise AnnotationPublicationConflict(
                    "The defaults changed. Reopen them and retry"
                )
            return _parse_defaults(row)

    async def delete_defaults(
        self, drive_id: str, folder_id: str, *, expected_edited_at: datetime
    ) -> None:
        async with pool_transaction(self._pool) as connection:
            deleted = await connection.execute(
                """DELETE FROM annotation_document_defaults
                   WHERE drive_id = %s AND folder_id = %s AND edited_at = %s""",
                (drive_id, folder_id, expected_edited_at),
            )
            if deleted.rowcount > 0:
                return
            current = await connection.execute(
                """SELECT 1 FROM annotation_document_defaults
                   WHERE drive_id = %s AND folder_id = %s""",
                (drive_id, folder_id),
            )
            if await current.fetchone() is not None:
                raise AnnotationPublicationConflict(
                    "The defaults changed. Reopen them and retry"
                )
