"""Persist document inventory runs, observations, and per-principal cursors."""

from dataclasses import asdict
from json import dumps
from typing import cast, override
from uuid import UUID, uuid4

import anyio
from psycopg import AsyncConnection
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import TypeAdapter

from domain.exceptions.metadata_ingest_errors import MetadataRunAlreadyActive
from domain.models.documents.document import Document, DocumentMetadata
from domain.models.documents.document_ingestion import (
    DocumentProcessingCandidate,
    DocumentProcessingState,
    ProcessingOutcome,
)
from domain.models.documents.metadata_selection import MetadataSelection
from domain.ports.documents.document_writer import (
    DocumentInventory,
    DriveOutcome,
    MetadataDriveIngestRun,
    MetadataDriveRunPublication,
)
from infrastructure.postgres.json_serialization import record_to_json
from infrastructure.postgres.pool_store import PoolStorePostgres
from infrastructure.postgres.transactions import staging_transaction

_metadata_adapter = TypeAdapter(DocumentMetadata)


def _finish_unfinished_drive_outcomes(
    operation_summary: dict[str, object], *, interrupted: bool
) -> None:
    outcomes = dict(
        cast(dict[str, object], operation_summary.get("drive_outcomes", {}))
    )
    for drive_id, outcome in outcomes.items():
        drive_outcome = cast(dict[str, object], outcome)
        if drive_outcome.get("status") == "refreshing":
            outcomes[drive_id] = {
                **drive_outcome,
                "status": "interrupted" if interrupted else "failed",
            }
    operation_summary["drive_outcomes"] = outcomes


def _build_candidate(row: tuple[object, ...]) -> DocumentProcessingCandidate:
    (
        row_drive,
        item_id,
        name,
        relative_path,
        content_version,
        active_content,
        active_policy,
        attempt_content,
        attempt_policy,
        outcome,
        state_drive_id,
        is_deferred,
        active_generation_id,
    ) = row
    state = None
    if state_drive_id is not None:
        state = DocumentProcessingState(
            cast(str | None, active_content),
            cast(str | None, active_policy),
            cast(str | None, attempt_content),
            cast(str | None, attempt_policy),
            ProcessingOutcome(cast(str, outcome)) if outcome else None,
            bool(is_deferred),
            cast(str | None, active_generation_id),
        )
    return DocumentProcessingCandidate(
        cast(str, row_drive),
        cast(str, item_id),
        cast(str, name),
        cast(str | None, relative_path),
        cast(str | None, content_version),
        state,
    )


class DocumentInventoryPostgres(PoolStorePostgres, DocumentInventory):
    """Own discovery persistence while sharing lifecycle transactions when needed."""

    @override
    async def begin_metadata_run(
        self,
        principal_id: str,
        drive_id: str,
        selection: MetadataSelection,
        operation_id: UUID,
        *,
        root_item_id: str = "root",
    ) -> MetadataDriveIngestRun:
        """Start a per-drive run and reuse a cursor only for the same selection.

        Args:
            principal_id: User whose visibility observations the run updates.
            drive_id: Drive being scanned.
            selection: Selection whose cursor may be reused.
            operation_id: Parent ingestion operation that owns this run.
            root_item_id: Scan anchor included in the durable cursor identity.

        Returns:
            The new run ID, reusable delta cursor if the selection matches, and
            whether it matched the previous cursor selection.

        Raises:
            MetadataRunAlreadyActive: If another run is active for this principal and
                drive.
        """
        run_id = uuid4()
        serialized_selection = dumps(
            {"root_item_id": root_item_id, "selection": asdict(selection)},
            sort_keys=True,
        )
        try:
            async with staging_transaction(self._pool) as connection:
                _ = await self._lock_ingestion(
                    connection, operation_id, principal_id=principal_id
                )
                _ = await connection.execute(
                    """INSERT INTO document_metadata_runs
                       (id, principal_id, drive_id, selection, status, operation_id)
                       VALUES (%s, %s, %s, %s, 'running', %s)""",
                    (
                        run_id,
                        principal_id,
                        drive_id,
                        serialized_selection,
                        operation_id,
                    ),
                )
                cursor = await connection.execute(
                    """SELECT cursors.selection, cursors.delta_link
                       FROM document_metadata_cursors AS cursors
                       WHERE cursors.principal_id = %s AND cursors.drive_id = %s""",
                    (principal_id, drive_id),
                )
                row = await cursor.fetchone()
                if row is not None and row[0] is not None:
                    same_selection = row[0] == serialized_selection
                    delta_link = cast(str, row[1]) if same_selection else None
                    if same_selection and delta_link == "":
                        delta_link = None
                else:
                    same_selection = False
                    delta_link = None
                _ = await connection.execute(
                    """UPDATE operation_runs SET domain_ids = jsonb_set(
                         domain_ids, '{drive_run_ids}',
                         COALESCE(domain_ids->'drive_run_ids', '[]'::jsonb)
                           || jsonb_build_array(%s::text), TRUE)
                       WHERE id = %s AND status = 'running'""",
                    (str(run_id), operation_id),
                )
        except UniqueViolation as exc:
            raise MetadataRunAlreadyActive(
                "A metadata run is already active for this operator and drive"
            ) from exc
        return MetadataDriveIngestRun(
            run_id,
            delta_link,
            same_selection,
        )

    @override
    async def publish_metadata_drive(
        self,
        operation_id: UUID,
        drive_id: str,
        publication: MetadataDriveRunPublication,
        outcome: DriveOutcome,
    ) -> None:
        """Publish one drive snapshot and its parent outcome atomically.

        Raises:
            ValueError: If the run is not active or does not belong to this operation
                and drive.
        """
        async with staging_transaction(self._pool) as connection:
            _ = await self._lock_ingestion(connection, operation_id)
            cursor = await connection.execute(
                """SELECT drive_id, operation_id FROM document_metadata_runs
                   WHERE id = %s AND status = 'running' FOR UPDATE""",
                (publication.run_id,),
            )
            row = await cursor.fetchone()
            if row is None or row != (drive_id, operation_id):
                raise ValueError(
                    "Metadata run does not belong to this combined drive operation"
                )
            await self._apply_drive_publication(connection, publication)
            await self._set_drive_outcome(
                connection,
                operation_id,
                drive_id,
                outcome,
            )

    @override
    async def stage_document(self, run_id: UUID, document: Document) -> None:
        """Stage a visible document, replacing an earlier staged version of its item."""
        file = document.file_metadata
        async with staging_transaction(self._pool) as connection:
            _ = await connection.execute(
                """INSERT INTO document_metadata_staging (
                     run_id, item_id, visible, relative_path, name, mime_type, size_bytes,
                     content_version, source_url, sha1, sha256, quick_xor,
                     document_metadata
                   ) VALUES (%s, %s, TRUE, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (run_id, item_id) DO UPDATE SET
                     visible = TRUE, relative_path = EXCLUDED.relative_path,
                     name = EXCLUDED.name,
                     mime_type = EXCLUDED.mime_type, size_bytes = EXCLUDED.size_bytes,
                     content_version = EXCLUDED.content_version,
                     source_url = EXCLUDED.source_url, sha1 = EXCLUDED.sha1,
                     sha256 = EXCLUDED.sha256, quick_xor = EXCLUDED.quick_xor,
                     document_metadata = EXCLUDED.document_metadata""",
                (
                    run_id,
                    document.id.id[1],
                    file.relative_path,
                    file.name,
                    file.mime_type,
                    file.size_bytes,
                    file.content_version.version,
                    file.source_url,
                    file.hashes.sha1,
                    file.hashes.sha256,
                    file.hashes.quick_xor,
                    Jsonb(
                        _metadata_adapter.dump_python(
                            document.document_metadata, mode="json"
                        )
                    ),
                ),
            )

    @override
    async def stage_deleted_item(self, run_id: UUID, item_id: str) -> None:
        """Stage an item as invisible in the next published snapshot."""
        async with staging_transaction(self._pool) as connection:
            _ = await connection.execute(
                """INSERT INTO document_metadata_staging (run_id, item_id, visible)
                   VALUES (%s, %s, FALSE)
                   ON CONFLICT (run_id, item_id) DO UPDATE SET visible = FALSE""",
                (run_id, item_id),
            )

    async def _apply_drive_publication(
        self,
        connection: AsyncConnection[tuple[object, ...]],
        publication: MetadataDriveRunPublication,
    ) -> None:
        run_id = publication.run_id
        delta_link = publication.delta_link
        baseline = publication.baseline
        reconcile = publication.reconcile
        # The source records, observations, cursor, and run status commit together.
        cursor = await connection.execute(
            """SELECT principal_id, drive_id, selection FROM document_metadata_runs
               WHERE id = %s AND status = 'running' FOR UPDATE""",
            (run_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            raise ValueError("Metadata run is not active")
        principal_id, drive_id, selection = cast(tuple[str, str, str], row)
        _ = await connection.execute(
            """INSERT INTO document_ms_graph_sources (
                 drive_id, item_id, name, mime_type, size_bytes,
                 content_version, source_url, sha1, sha256, quick_xor,
                 document_metadata
               ) SELECT %s, item_id, name, mime_type, size_bytes,
                 content_version, source_url, sha1, sha256, quick_xor,
                 document_metadata
               FROM document_metadata_staging
               WHERE run_id = %s AND visible
               ON CONFLICT (drive_id, item_id) DO UPDATE SET
                 name = EXCLUDED.name, mime_type = EXCLUDED.mime_type,
                 size_bytes = EXCLUDED.size_bytes,
                 content_version = EXCLUDED.content_version,
                 source_url = EXCLUDED.source_url, sha1 = EXCLUDED.sha1,
                 sha256 = EXCLUDED.sha256, quick_xor = EXCLUDED.quick_xor,
                 document_metadata = EXCLUDED.document_metadata,
                 updated_at = now()""",
            (drive_id, run_id),
        )
        if baseline and reconcile:
            _ = await connection.execute(
                """UPDATE document_metadata_observations AS observation
                   SET visible = FALSE, observed_run_id = %s,
                       observed_at = now()
                   WHERE principal_id = %s AND drive_id = %s
                     AND selection = %s
                     AND visible AND NOT EXISTS (
                       SELECT 1 FROM document_metadata_staging AS staged
                       WHERE staged.run_id = %s
                         AND staged.item_id = observation.item_id
                         AND staged.visible
                     )""",
                (run_id, principal_id, drive_id, selection, run_id),
            )
        _ = await connection.execute(
            """INSERT INTO document_metadata_observations
               (principal_id, drive_id, item_id, selection, visible, observed_run_id,
                relative_path, name, content_version)
               SELECT %s, %s, item_id, %s, visible, %s, relative_path, name, content_version
               FROM document_metadata_staging WHERE run_id = %s
               ON CONFLICT (principal_id, drive_id, item_id) DO UPDATE SET
                 selection = EXCLUDED.selection,
                 visible = EXCLUDED.visible,
                 observed_run_id = EXCLUDED.observed_run_id,
                 relative_path = EXCLUDED.relative_path,
                 name = EXCLUDED.name,
                 content_version = EXCLUDED.content_version,
                 observed_at = now()""",
            (principal_id, drive_id, selection, run_id, run_id),
        )
        _ = await connection.execute(
            """INSERT INTO document_metadata_cursors
               (principal_id, drive_id, selection, delta_link, published_run_id)
               VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (principal_id, drive_id) DO UPDATE SET
                 selection = EXCLUDED.selection,
                 delta_link = EXCLUDED.delta_link,
                 published_run_id = EXCLUDED.published_run_id""",
            (principal_id, drive_id, selection, delta_link, run_id),
        )
        _ = await connection.execute(
            "UPDATE document_metadata_runs SET status = 'complete', finished_at = now() WHERE id = %s",
            (run_id,),
        )
        _ = await connection.execute(
            "DELETE FROM document_metadata_staging WHERE run_id = %s", (run_id,)
        )

    @override
    async def discard_metadata_run(self, run_id: UUID) -> None:
        """Discard provisional rows while preserving the previous durable cursor."""
        with anyio.CancelScope(shield=True):
            async with staging_transaction(self._pool) as connection:
                _ = await connection.execute(
                    "DELETE FROM document_metadata_staging WHERE run_id = %s", (run_id,)
                )
                _ = await connection.execute(
                    """UPDATE document_metadata_runs SET status = 'failed',
                       finished_at = now() WHERE id = %s AND status = 'running'""",
                    (run_id,),
                )

    async def _set_drive_outcome(
        self,
        connection: AsyncConnection[tuple[object, ...]],
        operation_id: UUID,
        drive_id: str,
        outcome: DriveOutcome,
    ) -> None:
        cursor = await connection.execute(
            """UPDATE operation_runs
               SET summary = jsonb_set(
                 jsonb_set(summary, '{drive_outcomes}',
                   COALESCE(summary->'drive_outcomes', '{}'::jsonb), TRUE),
                 ARRAY['drive_outcomes', %s],
                 CASE WHEN summary->'drive_outcomes'->%s->>'status' IN
                   ('published', 'failed', 'skipped', 'interrupted')
                   THEN summary->'drive_outcomes'->%s
                   ELSE %s::jsonb END,
                 TRUE)
               WHERE id = %s AND status = 'running'
               RETURNING id""",
            (
                drive_id,
                drive_id,
                drive_id,
                dumps(record_to_json(outcome)),
                operation_id,
            ),
        )
        if await cursor.fetchone() is None:
            raise ValueError("Combined metadata operation is not active")

    @override
    async def record_metadata_drive_outcome(
        self, operation_id: UUID, drive_id: str, outcome: DriveOutcome
    ) -> None:
        async with staging_transaction(self._pool) as connection:
            await self._set_drive_outcome(connection, operation_id, drive_id, outcome)

    @override
    async def query_visible_document_candidates(
        self, principal_id: str, drive_id: str, published_run_id: UUID
    ) -> tuple[DocumentProcessingCandidate, ...]:
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """SELECT observation.drive_id, observation.item_id, observation.name,
                          observation.relative_path, observation.content_version,
                          state.active_content_version, state.active_policy_version,
                          state.last_attempt_content_version,
                          state.last_attempt_policy_version, state.last_outcome,
                          state.drive_id,
                          COALESCE(state.deferred, FALSE), state.active_generation_id
                   FROM document_metadata_cursors AS cursor
                   JOIN document_metadata_runs AS run
                     ON run.id = cursor.published_run_id
                    AND run.principal_id = cursor.principal_id
                    AND run.drive_id = cursor.drive_id
                    AND run.selection = cursor.selection
                   JOIN document_metadata_observations AS observation
                     ON observation.principal_id = cursor.principal_id
                    AND observation.drive_id = cursor.drive_id
                    AND observation.selection = cursor.selection
                    AND observation.visible
                   JOIN document_ms_graph_sources AS source
                     ON source.drive_id = observation.drive_id
                    AND source.item_id = observation.item_id
                   LEFT JOIN document_processing_state AS state
                     ON state.drive_id = source.drive_id
                    AND state.item_id = source.item_id
                   WHERE cursor.principal_id = %s AND cursor.drive_id = %s
                     AND cursor.published_run_id = %s AND cursor.delta_link <> ''
                     AND run.status = 'complete'
                   ORDER BY observation.item_id""",
                (principal_id, drive_id, published_run_id),
            )
            rows = cast(list[tuple[object, ...]], await cursor.fetchall())
            if not rows:
                cursor = await connection.execute(
                    """SELECT EXISTS (
                           SELECT 1 FROM document_metadata_cursors AS cursor
                           JOIN document_metadata_runs AS run
                             ON run.id = cursor.published_run_id
                            AND run.principal_id = cursor.principal_id
                            AND run.drive_id = cursor.drive_id
                            AND run.selection = cursor.selection
                           WHERE cursor.principal_id = %s AND cursor.drive_id = %s
                             AND cursor.published_run_id = %s
                             AND cursor.delta_link <> '' AND run.status = 'complete'
                       )""",
                    (principal_id, drive_id, published_run_id),
                )
                validity_row = cast(tuple[bool] | None, await cursor.fetchone())
                if validity_row is None or not validity_row[0]:
                    raise ValueError("Published metadata snapshot is no longer current")
        return tuple(_build_candidate(row) for row in rows)

    async def _lock_ingestion(
        self,
        connection: AsyncConnection[tuple[object, ...]],
        operation_id: UUID,
        *,
        principal_id: str | None = None,
    ) -> None:
        cursor = await connection.execute(
            """SELECT id FROM operation_runs
               WHERE id = %s AND kind = 'document.ingest' AND status = 'running'
                 AND principal_id = COALESCE(%s, principal_id) FOR UPDATE""",
            (operation_id, principal_id),
        )
        if await cursor.fetchone() is None:
            raise ValueError("Document ingestion operation is not active")

    async def abort_runs(
        self,
        connection: AsyncConnection[tuple[object, ...]],
        operation_id: UUID,
        operation_summary: dict[str, object],
        *,
        interrupted: bool,
    ) -> None:
        """Discard unfinished inventory within the caller's lifecycle transaction."""
        _finish_unfinished_drive_outcomes(operation_summary, interrupted=interrupted)
        _ = await connection.execute(
            """DELETE FROM document_metadata_staging AS staging
               USING document_metadata_runs AS run
               WHERE staging.run_id = run.id AND run.operation_id = %s
                 AND run.status = 'running'""",
            (operation_id,),
        )
        _ = await connection.execute(
            """UPDATE document_metadata_runs SET status = %s, finished_at = now()
               WHERE operation_id = %s AND status = 'running'""",
            ("interrupted" if interrupted else "failed", operation_id),
        )

    async def interrupt_orphaned_runs(
        self, connection: AsyncConnection[tuple[object, ...]]
    ) -> None:
        """Clean legacy unowned inventory runs within startup's transaction."""
        _ = await connection.execute(
            """DELETE FROM document_metadata_staging AS staging
               USING document_metadata_runs AS run
               WHERE staging.run_id = run.id AND run.status = 'running'"""
        )
        _ = await connection.execute(
            """UPDATE document_metadata_runs SET status = 'interrupted',
               finished_at = now() WHERE status = 'running'"""
        )

    async def query_claimed_candidate(
        self,
        connection: AsyncConnection[tuple[object, ...]],
        operation_id: UUID,
        drive_id: str,
        item_id: str,
    ) -> DocumentProcessingCandidate | None:
        """Revalidate the selected source and read fresh state after its claim."""
        cursor = await connection.execute(
            """SELECT observation.drive_id, observation.item_id, observation.name,
                      observation.relative_path, observation.content_version,
                      state.active_content_version, state.active_policy_version,
                      state.last_attempt_content_version, state.last_attempt_policy_version,
                      state.last_outcome, state.drive_id,
                      COALESCE(state.deferred, FALSE), state.active_generation_id
               FROM document_ingest_file_runs AS file_run
               JOIN operation_runs AS operation ON operation.id = file_run.operation_id
               JOIN document_metadata_cursors AS cursor
                 ON cursor.principal_id = operation.principal_id
                AND cursor.drive_id = file_run.drive_id AND cursor.delta_link <> ''
               JOIN document_metadata_runs AS run ON run.id = cursor.published_run_id
                AND run.principal_id = cursor.principal_id
                AND run.drive_id = cursor.drive_id AND run.selection = cursor.selection
                AND run.status = 'complete'
               JOIN document_metadata_observations AS observation
                 ON observation.principal_id = cursor.principal_id
                AND observation.drive_id = cursor.drive_id
                AND observation.item_id = file_run.item_id
                AND observation.selection = cursor.selection AND observation.visible
                AND observation.content_version IS NOT DISTINCT FROM file_run.source_content_version
                AND observation.relative_path IS NOT DISTINCT FROM file_run.relative_path
               JOIN document_ms_graph_sources AS source
                 ON source.drive_id = observation.drive_id AND source.item_id = observation.item_id
                AND source.content_version IS NOT DISTINCT FROM file_run.source_content_version
               LEFT JOIN document_processing_state AS state
                 ON state.drive_id = file_run.drive_id AND state.item_id = file_run.item_id
               WHERE file_run.operation_id = %s AND file_run.drive_id = %s
                 AND file_run.item_id = %s AND file_run.outcome = 'processing'
                 AND EXISTS (
                   SELECT 1 FROM document_metadata_runs AS selected_run
                   WHERE selected_run.operation_id = file_run.operation_id
                     AND selected_run.drive_id = file_run.drive_id
                     AND selected_run.principal_id = operation.principal_id
                     AND selected_run.status = 'complete'
                     AND selected_run.selection = cursor.selection
                 )""",
            (operation_id, drive_id, item_id),
        )
        row = await cursor.fetchone()
        return _build_candidate(row) if row is not None else None
