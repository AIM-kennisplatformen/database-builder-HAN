"""Persist project-link decisions against the catalogue's source identifiers."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, cast

from domain.models.annotations.publication import AnnotationPublicationConflict
from infrastructure.shared.postgres.pool_store import PoolStorePostgres
from infrastructure.shared.postgres.transactions import pool_transaction

type ProjectAnnotationMode = Literal["default", "override", "exclude"]
type ProjectAnnotationFile = tuple[str, str]


@dataclass(frozen=True)
class SavedProjectAnnotation:
    mode: ProjectAnnotationMode
    project_id: str | None
    edited_at: datetime


def _parse_annotation(row: tuple[object, ...]) -> SavedProjectAnnotation:
    drive_id, project_id, edited_at = row
    mode: ProjectAnnotationMode
    if drive_id is None:
        mode = "default"
    elif project_id is None:
        mode = "exclude"
    else:
        mode = "override"
    return SavedProjectAnnotation(
        mode, cast(str | None, project_id), cast(datetime, edited_at)
    )


class ProjectAnnotationStorePostgres(PoolStorePostgres):
    async def get_annotation(
        self,
        group_id: str,
        file: ProjectAnnotationFile | None = None,
        *,
        include_default: bool = False,
    ) -> SavedProjectAnnotation | None:
        drive_id, item_id = file or (None, None)
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """SELECT drive_id, project_id, edited_at
                   FROM annotation_project_links
                   WHERE group_id = %s AND (
                       (drive_id IS NOT DISTINCT FROM %s AND item_id IS NOT DISTINCT FROM %s)
                       OR (%s AND drive_id IS NULL)
                   )
                   ORDER BY drive_id NULLS LAST LIMIT 1""",
                (group_id, drive_id, item_id, include_default),
            )
            row = await cursor.fetchone()
        return _parse_annotation(row) if row is not None else None

    async def save_annotation(
        self,
        group_id: str,
        *,
        file: ProjectAnnotationFile | None = None,
        mode: ProjectAnnotationMode | None,
        project_id: str | None,
        edited_by: str,
        expected_edited_at: datetime | None,
    ) -> SavedProjectAnnotation | None:
        drive_id, item_id = file or (None, None)
        key = (group_id, drive_id, item_id)
        values = (*key, project_id, edited_by)
        async with pool_transaction(self._pool) as connection:
            if mode is None:
                removed = await connection.execute(
                    """DELETE FROM annotation_project_links
                       WHERE group_id = %s AND drive_id IS NOT DISTINCT FROM %s
                         AND item_id IS NOT DISTINCT FROM %s AND edited_at = %s""",
                    (*key, expected_edited_at),
                )
                if removed.rowcount == 0:
                    current = await connection.execute(
                        """SELECT 1 FROM annotation_project_links
                           WHERE group_id = %s AND drive_id IS NOT DISTINCT FROM %s
                             AND item_id IS NOT DISTINCT FROM %s""",
                        key,
                    )
                    if await current.fetchone() is not None:
                        raise AnnotationPublicationConflict(
                            "The project link changed. Reopen it and retry"
                        )
                return None
            if expected_edited_at is None:
                cursor = await connection.execute(
                    """INSERT INTO annotation_project_links
                           (group_id, drive_id, item_id, project_id, edited_by)
                       VALUES (%s, %s, %s, %s, %s)
                       ON CONFLICT DO NOTHING
                       RETURNING drive_id, project_id, edited_at""",
                    values,
                )
            else:
                cursor = await connection.execute(
                    """UPDATE annotation_project_links
                       SET project_id = %s, edited_by = %s, edited_at = clock_timestamp()
                       WHERE group_id = %s AND drive_id IS NOT DISTINCT FROM %s
                         AND item_id IS NOT DISTINCT FROM %s AND edited_at = %s
                       RETURNING drive_id, project_id, edited_at""",
                    (project_id, edited_by, *key, expected_edited_at),
                )
            row = await cursor.fetchone()
            if row is None:
                raise AnnotationPublicationConflict(
                    "The project link changed. Reopen it and retry"
                )
            return _parse_annotation(row)
