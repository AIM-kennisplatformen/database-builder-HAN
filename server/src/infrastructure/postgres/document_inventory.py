"""Persist document source observations on private discovery operations."""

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
                    """INSERT INTO operation_runs (id, principal_id, kind, status, domain_ids)
                       VALUES (%s, %s, 'document.discovery', 'running', %s)""",
                    (
                        run_id,
                        principal_id,
                        Jsonb(
                            {
                                "operation_id": str(operation_id),
                                "drive_id": drive_id,
                                "selection": serialized_selection,
                            }
                        ),
                    ),
                )
                cursor = await connection.execute(
                    """SELECT cursors.selection, cursors.delta_link
                       FROM document_current_discovery AS cursors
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
            if exc.diag.constraint_name != "document_discovery_one_active_run":
                raise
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
                """SELECT domain_ids->>'drive_id', domain_ids->>'operation_id' FROM operation_runs
                   WHERE id = %s AND kind = 'document.discovery' AND status = 'running' FOR UPDATE""",
                (publication.run_id,),
            )
            row = await cursor.fetchone()
            if row is None or row != (drive_id, str(operation_id)):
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
            _ = await self._lock_discovery_run(connection, run_id)
            _ = await connection.execute(
                """INSERT INTO document_source_records (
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
            _ = await self._lock_discovery_run(connection, run_id)
            _ = await connection.execute(
                """INSERT INTO document_source_records (run_id, item_id, visible)
                   VALUES (%s, %s, FALSE)
                   ON CONFLICT (run_id, item_id) DO UPDATE SET visible = FALSE""",
                (run_id, item_id),
            )

    async def _lock_discovery_run(
        self, connection: AsyncConnection[tuple[object, ...]], run_id: UUID
    ) -> tuple[str, str, str]:
        cursor = await connection.execute(
            """SELECT principal_id, domain_ids->>'drive_id', domain_ids->>'selection'
               FROM operation_runs WHERE id = %s AND kind = 'document.discovery'
                 AND status = 'running' FOR UPDATE""",
            (run_id,),
        )
        row = cast(tuple[str, str, str] | None, await cursor.fetchone())
        if row is None:
            raise ValueError("Metadata run is not active")
        return row

    async def _apply_drive_publication(
        self,
        connection: AsyncConnection[tuple[object, ...]],
        publication: MetadataDriveRunPublication,
    ) -> None:
        run_id = publication.run_id
        principal_id, drive_id, selection = await self._lock_discovery_run(
            connection, run_id
        )
        _ = await connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            (f"document.discovery:{drive_id}",),
        )
        if publication.baseline and publication.reconcile:
            _ = await connection.execute(
                """INSERT INTO document_source_records (run_id, item_id, visible)
                   SELECT %s, observation.item_id, FALSE
                   FROM document_current_observations AS observation
                   WHERE observation.principal_id = %s AND observation.drive_id = %s
                     AND observation.selection = %s AND observation.visible
                     AND NOT EXISTS (SELECT 1 FROM document_source_records AS source
                       WHERE source.run_id = %s AND source.item_id = observation.item_id
                         AND source.visible)
                   ON CONFLICT (run_id, item_id) DO NOTHING""",
                (run_id, principal_id, drive_id, selection, run_id),
            )
        _ = await connection.execute(
            """UPDATE operation_runs SET status = 'complete', finished_at = clock_timestamp(),
                 domain_ids = jsonb_set(domain_ids, '{delta_link}', to_jsonb(%s::text), TRUE)
               WHERE id = %s AND kind = 'document.discovery' AND status = 'running'""",
            (publication.delta_link, run_id),
        )

    @override
    async def discard_metadata_run(self, run_id: UUID) -> None:
        """Discard pending records while retaining earlier discovery checkpoints."""
        with anyio.CancelScope(shield=True):
            async with staging_transaction(self._pool) as connection:
                cursor = await connection.execute(
                    """SELECT status FROM operation_runs WHERE id = %s
                       AND kind = 'document.discovery' FOR UPDATE""",
                    (run_id,),
                )
                if await cursor.fetchone() != ("running",):
                    return
                _ = await connection.execute(
                    "DELETE FROM document_source_records WHERE run_id = %s", (run_id,)
                )
                _ = await connection.execute(
                    """UPDATE operation_runs SET status = 'failed', finished_at = clock_timestamp()
                       WHERE id = %s AND kind = 'document.discovery' AND status = 'running'""",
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
                          state.last_attempt_content_version, state.last_attempt_policy_version,
                          state.last_outcome, state.drive_id,
                          COALESCE(state.deferred, FALSE), state.active_generation_id
                   FROM document_current_discovery AS cursor
                   JOIN LATERAL (
                     SELECT * FROM document_current_observations
                     WHERE principal_id = cursor.principal_id AND drive_id = cursor.drive_id
                   ) AS observation ON observation.selection = cursor.selection AND observation.visible
                   JOIN LATERAL (
                     SELECT * FROM document_current_sources
                     WHERE drive_id = observation.drive_id AND item_id = observation.item_id
                   ) AS source ON TRUE
                   LEFT JOIN LATERAL (
                     SELECT * FROM document_current_processing
                     WHERE drive_id = source.drive_id AND item_id = source.item_id
                   ) AS state ON TRUE
                   WHERE cursor.principal_id = %s AND cursor.drive_id = %s
                     AND cursor.published_run_id = %s AND cursor.delta_link <> ''
                   ORDER BY observation.item_id""",
                (principal_id, drive_id, published_run_id),
            )
            rows = cast(list[tuple[object, ...]], await cursor.fetchall())
            if not rows:
                cursor = await connection.execute(
                    """SELECT EXISTS (SELECT 1 FROM document_current_discovery
                       WHERE principal_id = %s AND drive_id = %s
                         AND published_run_id = %s AND delta_link <> '')""",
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
        """Finish pending children within their parent's lifecycle transaction."""
        _finish_unfinished_drive_outcomes(operation_summary, interrupted=interrupted)
        await self._discard_pending_runs(
            connection, operation_id, interrupted=interrupted
        )

    async def interrupt_orphaned_runs(
        self, connection: AsyncConnection[tuple[object, ...]]
    ) -> None:
        """Finish remaining private discovery runs during startup cleanup."""
        await self._discard_pending_runs(connection, None, interrupted=True)

    async def _discard_pending_runs(
        self,
        connection: AsyncConnection[tuple[object, ...]],
        operation_id: UUID | None,
        *,
        interrupted: bool,
    ) -> None:
        cursor = await connection.execute(
            """SELECT id FROM operation_runs WHERE kind = 'document.discovery'
               AND status = 'running' AND (%s::text IS NULL OR domain_ids->>'operation_id' = %s)
               FOR UPDATE""",
            (
                str(operation_id) if operation_id is not None else None,
                str(operation_id) if operation_id is not None else None,
            ),
        )
        run_ids = [
            run_id for (run_id,) in cast(list[tuple[UUID]], await cursor.fetchall())
        ]
        if not run_ids:
            return
        _ = await connection.execute(
            "DELETE FROM document_source_records WHERE run_id = ANY(%s)", (run_ids,)
        )
        _ = await connection.execute(
            """UPDATE operation_runs SET status = %s, finished_at = clock_timestamp()
               WHERE id = ANY(%s) AND kind = 'document.discovery' AND status = 'running'""",
            ("interrupted" if interrupted else "failed", run_ids),
        )

    async def query_claimed_candidate(
        self,
        connection: AsyncConnection[tuple[object, ...]],
        operation_id: UUID,
        drive_id: str,
        item_id: str,
    ) -> DocumentProcessingCandidate | None:
        """Revalidate source version, visibility, selection, and path after claim."""
        cursor = await connection.execute(
            """SELECT observation.drive_id, observation.item_id, observation.name,
                      observation.relative_path, observation.content_version,
                      state.active_content_version, state.active_policy_version,
                      state.last_attempt_content_version, state.last_attempt_policy_version,
                      state.last_outcome, state.drive_id,
                      COALESCE(state.deferred, FALSE), state.active_generation_id
               FROM document_ingest_file_runs AS file_run
               JOIN operation_runs AS operation ON operation.id = file_run.operation_id
               JOIN LATERAL (
                 SELECT * FROM document_current_discovery
                 WHERE principal_id = operation.principal_id AND drive_id = file_run.drive_id
               ) AS cursor ON cursor.delta_link <> ''
               JOIN LATERAL (
                 SELECT * FROM document_current_observations
                 WHERE principal_id = operation.principal_id
                   AND drive_id = file_run.drive_id AND item_id = file_run.item_id
               ) AS observation ON observation.selection = cursor.selection AND observation.visible
                 AND observation.content_version IS NOT DISTINCT FROM file_run.source_content_version
                 AND observation.relative_path IS NOT DISTINCT FROM file_run.relative_path
               JOIN LATERAL (
                 SELECT * FROM document_current_sources
                 WHERE drive_id = file_run.drive_id AND item_id = file_run.item_id
               ) AS source ON source.content_version IS NOT DISTINCT FROM file_run.source_content_version
               LEFT JOIN LATERAL (
                 SELECT * FROM document_current_processing
                 WHERE drive_id = file_run.drive_id AND item_id = file_run.item_id
               ) AS state ON TRUE
               WHERE file_run.operation_id = %s AND file_run.drive_id = %s
                 AND file_run.item_id = %s AND file_run.outcome = 'processing'
                 AND EXISTS (
                   SELECT 1 FROM operation_runs AS selected_run
                   WHERE selected_run.kind = 'document.discovery' AND selected_run.status = 'complete'
                     AND selected_run.principal_id = operation.principal_id
                     AND selected_run.domain_ids->>'operation_id' = file_run.operation_id::text
                     AND selected_run.domain_ids->>'drive_id' = file_run.drive_id
                     AND selected_run.domain_ids->>'selection' = cursor.selection
                 )""",
            (operation_id, drive_id, item_id),
        )
        row = await cursor.fetchone()
        return _build_candidate(row) if row is not None else None
