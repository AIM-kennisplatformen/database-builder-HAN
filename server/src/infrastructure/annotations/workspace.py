from dataclasses import dataclass
from datetime import datetime
from typing import cast
from uuid import UUID, uuid4

from domain.models.annotations import AnnotationPayload
from domain.use_cases.annotation_projection import validate_standalone_annotation
from infrastructure.annotations.store import serialize_annotation_payload
from infrastructure.shared.postgres.pool_store import PoolStorePostgres
from infrastructure.shared.postgres.transactions import pool_transaction


class StandaloneAnnotationNotFound(ValueError):
    """The workspace has no annotation with this ID."""


class StandaloneAnnotationChanged(ValueError):
    """The draft revision changed before this edit could be saved."""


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
        payload=AnnotationPayload.model_validate(row[6]),
    )


class StandaloneAnnotationStorePostgres(PoolStorePostgres):
    async def list_annotations(self) -> list[StandaloneAnnotationSummary]:
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """SELECT draft.id, draft.name, draft.edited_by, draft.edited_at,
                          publication.published_at, publication.edited_at
                   FROM annotation_workspace_drafts AS draft
                   LEFT JOIN annotation_workspace_publications AS publication ON publication.annotation_id = draft.id
                   ORDER BY draft.edited_at DESC, draft.id"""
            )
            return [_read_summary(row) for row in await cursor.fetchall()]

    async def get_annotation(self, annotation_id: UUID) -> StandaloneAnnotation | None:
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """SELECT draft.id, draft.name, draft.edited_by, draft.edited_at,
                          publication.published_at, publication.edited_at, draft.payload
                   FROM annotation_workspace_drafts AS draft
                   LEFT JOIN annotation_workspace_publications AS publication ON publication.annotation_id = draft.id
                   WHERE draft.id = %s""",
                (annotation_id,),
            )
            row = await cursor.fetchone()
            return _read_annotation(row) if row is not None else None

    async def create_annotation(
        self, name: str, payload: AnnotationPayload, *, edited_by: str
    ) -> StandaloneAnnotation:
        validate_standalone_annotation(payload)
        async with pool_transaction(self._pool) as connection:
            cursor = await connection.execute(
                """INSERT INTO annotation_workspace_drafts (id, name, edited_by, payload)
                   VALUES (%s, %s, %s, %s)
                   RETURNING id, name, edited_by, edited_at, NULL, NULL, payload""",
                (uuid4(), name, edited_by, serialize_annotation_payload(payload)),
            )
            row = await cursor.fetchone()
            if row is None:
                raise RuntimeError("The draft insert returned no row")
            return _read_annotation(row)

    async def save_annotation(
        self,
        annotation_id: UUID,
        name: str,
        payload: AnnotationPayload,
        *,
        edited_by: str,
        expected_edited_at: datetime,
    ) -> StandaloneAnnotation:
        validate_standalone_annotation(payload)
        async with pool_transaction(self._pool) as connection:
            cursor = await connection.execute(
                """SELECT edited_at FROM annotation_workspace_drafts WHERE id = %s FOR UPDATE""",
                (annotation_id,),
            )
            row = await cursor.fetchone()
            if row is None:
                raise StandaloneAnnotationNotFound(
                    "Standalone annotation was not found"
                )
            if row[0] != expected_edited_at:
                raise StandaloneAnnotationChanged(
                    "The draft has changed. Reopen it before saving"
                )
            cursor = await connection.execute(
                """WITH changed AS (
                     UPDATE annotation_workspace_drafts
                     SET name = %s, payload = %s, edited_by = %s, edited_at = clock_timestamp()
                     WHERE id = %s RETURNING *
                   )
                   SELECT changed.id, changed.name, changed.edited_by, changed.edited_at,
                          publication.published_at, publication.edited_at, changed.payload
                   FROM changed LEFT JOIN annotation_workspace_publications AS publication
                       ON publication.annotation_id = changed.id""",
                (name, serialize_annotation_payload(payload), edited_by, annotation_id),
            )
            updated = await cursor.fetchone()
            if updated is None:
                raise RuntimeError("The draft update returned no row")
            return _read_annotation(updated)
