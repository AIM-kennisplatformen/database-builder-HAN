from dataclasses import dataclass
from datetime import datetime
from typing import cast
from uuid import UUID

from domain.models.annotations.payload import AnnotationPayload
from infrastructure.shared.postgres.pool_store import PoolStorePostgres
from serialization.annotations import annotation_payload_adapter


class StandaloneAnnotationNotFound(ValueError):
    """The workspace has no annotation with this ID."""


@dataclass(frozen=True)
class StandaloneAnnotationSummary:
    id: UUID
    name: str
    edited_by: str
    edited_at: datetime
    published_at: datetime | None
    published_revision_at: datetime | None


@dataclass(frozen=True)
class StandaloneAnnotation(StandaloneAnnotationSummary):
    payload: AnnotationPayload


def _read_summary(row: tuple[object, ...]) -> StandaloneAnnotationSummary:
    return StandaloneAnnotationSummary(
        id=cast(UUID, row[0]),
        name=cast(str, row[1]),
        edited_by=cast(str, row[2]),
        edited_at=cast(datetime, row[3]),
        published_at=cast(datetime | None, row[4]),
        published_revision_at=cast(datetime | None, row[5]),
    )


def _read_annotation(row: tuple[object, ...]) -> StandaloneAnnotation:
    summary = _read_summary(row)
    return StandaloneAnnotation(
        id=summary.id,
        name=summary.name,
        edited_by=summary.edited_by,
        edited_at=summary.edited_at,
        published_at=summary.published_at,
        published_revision_at=summary.published_revision_at,
        payload=annotation_payload_adapter.validate_python(row[6]),
    )


class StandaloneAnnotationStorePostgres(PoolStorePostgres):
    async def list_annotations(self) -> list[StandaloneAnnotationSummary]:
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """SELECT draft.id, draft.name, draft.edited_by, draft.edited_at,
                          publication.published_at, publication.edited_at
                   FROM annotation_workspace_drafts AS draft
                   JOIN annotation_workspace_publications AS publication
                       ON publication.annotation_id = draft.id AND publication.edited_at = draft.edited_at
                   ORDER BY draft.edited_at DESC, draft.id"""
            )
            return [_read_summary(row) for row in await cursor.fetchall()]

    async def get_annotation(self, annotation_id: UUID) -> StandaloneAnnotation | None:
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """SELECT draft.id, draft.name, draft.edited_by, draft.edited_at,
                          publication.published_at, publication.edited_at, draft.payload
                   FROM annotation_workspace_drafts AS draft
                   JOIN annotation_workspace_publications AS publication
                       ON publication.annotation_id = draft.id AND publication.edited_at = draft.edited_at
                   WHERE draft.id = %s""",
                (annotation_id,),
            )
            row = await cursor.fetchone()
            return _read_annotation(row) if row is not None else None
