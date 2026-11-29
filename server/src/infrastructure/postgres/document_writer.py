"""Persist one document ingestion lifecycle and its durable checkpoints."""

from collections.abc import Mapping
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
    DocumentFileIngestSelection,
    DocumentProcessingCandidate,
    DocumentProcessingState,
    ProcessingOutcome,
)
from domain.models.documents.ingestion_operation import (
    DocumentDiscoverySummary,
    DocumentIngestionDomainIds,
)
from domain.models.documents.metadata_selection import MetadataSelection
from domain.ports.documents.document_writer import (
    DocumentWriter,
    DriveOutcome,
    MetadataDriveIngestRun,
    MetadataDriveRunPublication,
)
from infrastructure.postgres.json_serialization import record_to_json
from infrastructure.postgres.pool_store import PoolStorePostgres
from infrastructure.postgres.transactions import staging_transaction

_metadata_adapter = TypeAdapter(DocumentMetadata)


def _record_file_summary(
    summary: dict[str, object],
    drive_id: str,
    item_id: str,
    outcome: ProcessingOutcome,
    failure_stage: str | None,
    failure_detail: str | None,
    vectorization: Mapping[str, object] | None,
    vector_store: Mapping[str, object] | None,
) -> None:
    content = dict(cast(dict[str, object], summary.get("content_ingestion", {})))
    failures = list(cast(list[object], content.get("failures", [])))
    succeeded = outcome == ProcessingOutcome.SUCCEEDED
    count_key = "succeeded_count" if succeeded else "failed_count"
    content[count_key] = int(cast(int, content.get(count_key, 0))) + 1
    if not succeeded:
        failure: dict[str, object] = {
            "drive_id": drive_id,
            "item_id": item_id,
            "stage": failure_stage or "processing",
            "detail": failure_detail or "Document ingestion failed",
        }
        if vectorization is not None:
            failure["vectorization"] = dict(vectorization)
        if vector_store is not None:
            failure["vector_store"] = dict(vector_store)
        failures.append(failure)
    content["failures"] = failures
    summary["content_ingestion"] = content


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


class DocumentWriterPostgres(PoolStorePostgres, DocumentWriter):
    """Commit discovery, selection, and processing outcomes transactionally."""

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
        candidates: list[DocumentProcessingCandidate] = []
        for row in rows:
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
            candidates.append(
                DocumentProcessingCandidate(
                    cast(str, row_drive),
                    cast(str, item_id),
                    cast(str, name),
                    cast(str | None, relative_path),
                    cast(str | None, content_version),
                    state,
                )
            )
        return tuple(candidates)

    @override
    async def begin_ingestion(self, principal_id: str, group_id: str) -> UUID:
        operation_id = uuid4()
        async with staging_transaction(self._pool) as connection:
            _ = await connection.execute(
                """INSERT INTO operation_runs
                   (id, principal_id, kind, status, domain_ids)
                   VALUES (%s, %s, 'document.ingest', 'running', %s)""",
                (
                    operation_id,
                    principal_id,
                    Jsonb(record_to_json(DocumentIngestionDomainIds(group_id))),
                ),
            )
        return operation_id

    async def _lock_ingestion(
        self,
        connection: AsyncConnection[tuple[object, ...]],
        operation_id: UUID,
        *,
        principal_id: str | None = None,
    ) -> dict[str, object]:
        cursor = await connection.execute(
            """SELECT summary FROM operation_runs
               WHERE id = %s AND kind = 'document.ingest' AND status = 'running'
                 AND principal_id = COALESCE(%s, principal_id)
               FOR UPDATE""",
            (operation_id, principal_id),
        )
        row = cast(tuple[dict[str, object]] | None, await cursor.fetchone())
        if row is None:
            raise ValueError("Document ingestion operation is not active")
        return row[0]

    @override
    async def start_processing(
        self,
        operation_id: UUID,
        selections: tuple[DocumentFileIngestSelection, ...],
        discovery_summary: DocumentDiscoverySummary,
    ) -> None:
        if len({(item.drive_id, item.item_id) for item in selections}) != len(
            selections
        ):
            raise ValueError("Document selections must be unique")
        if any(item.outcome not in {"selected", "deferred"} for item in selections):
            raise ValueError("Unsupported document selection outcome")
        async with staging_transaction(self._pool) as connection:
            summary = await self._lock_ingestion(connection, operation_id)
            if "content_ingestion" in summary:
                raise ValueError("Document processing has already started")
            for selection in selections:
                _ = await connection.execute(
                    """INSERT INTO document_ingest_file_runs (
                         operation_id, drive_id, item_id, relative_path,
                         source_content_version, processing_policy_version,
                         statuses, selection_reasons, outcome
                       ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (
                        operation_id,
                        selection.drive_id,
                        selection.item_id,
                        selection.relative_path,
                        selection.source_content_version,
                        selection.processing_policy_version,
                        Jsonb([status.value for status in selection.statuses]),
                        Jsonb(list(selection.selection_reasons)),
                        selection.outcome,
                    ),
                )
                if selection.outcome == "deferred":
                    _ = await connection.execute(
                        """INSERT INTO document_processing_state
                             (drive_id, item_id, deferred) VALUES (%s, %s, TRUE)
                           ON CONFLICT (drive_id, item_id) DO UPDATE SET
                             deferred = TRUE, updated_at = now()""",
                        (selection.drive_id, selection.item_id),
                    )
            summary.update(record_to_json(discovery_summary))
            summary["content_ingestion"] = {
                "selected_count": sum(
                    item.outcome == "selected" for item in selections
                ),
                "succeeded_count": 0,
                "failed_count": 0,
                "failures": [],
            }
            _ = await connection.execute(
                "UPDATE operation_runs SET summary = %s WHERE id = %s",
                (Jsonb(summary), operation_id),
            )

    @override
    async def claim_file(self, operation_id: UUID, drive_id: str, item_id: str) -> bool:
        """Reserve an item across operations without holding a pool connection."""
        try:
            async with staging_transaction(self._pool) as connection:
                _ = await self._lock_ingestion(connection, operation_id)
                cursor = await connection.execute(
                    """UPDATE document_ingest_file_runs
                       SET outcome = 'processing', updated_at = now()
                       WHERE operation_id = %s AND drive_id = %s AND item_id = %s
                         AND outcome = 'selected' RETURNING operation_id""",
                    (operation_id, drive_id, item_id),
                )
                if await cursor.fetchone() is None:
                    raise ValueError("Selected document ingestion file is not active")
        except UniqueViolation as exc:
            if exc.diag.constraint_name != "document_ingest_file_runs_one_processing":
                raise
            return False
        return True

    @override
    async def record_file_outcome(
        self,
        operation_id: UUID,
        drive_id: str,
        item_id: str,
        outcome: ProcessingOutcome,
        *,
        generation_id: str | None = None,
        failure_stage: str | None = None,
        failure_detail: str | None = None,
        vectorization: Mapping[str, object] | None = None,
        vector_store: Mapping[str, object] | None = None,
    ) -> None:
        outcome = ProcessingOutcome(outcome)
        if outcome == ProcessingOutcome.SUCCEEDED and not generation_id:
            raise ValueError("Successful document processing requires a generation ID")
        async with staging_transaction(self._pool) as connection:
            summary = await self._lock_ingestion(connection, operation_id)
            cursor = await connection.execute(
                """SELECT source_content_version, processing_policy_version, outcome,
                          generation_id
                   FROM document_ingest_file_runs
                   WHERE operation_id = %s AND drive_id = %s AND item_id = %s
                   FOR UPDATE""",
                (operation_id, drive_id, item_id),
            )
            row = cast(
                tuple[str | None, str, str, str | None] | None, await cursor.fetchone()
            )
            if row is None:
                raise ValueError("Document ingestion file was not selected")
            content_version, policy_version, previous_outcome, previous_generation = row
            is_conflict = (
                previous_outcome == "selected"
                and outcome == ProcessingOutcome.FAILED
                and failure_stage == "processing_conflict"
            )
            if previous_outcome != "processing" and not is_conflict:
                if (
                    previous_outcome == outcome.value
                    and previous_generation == generation_id
                ):
                    return
                raise ValueError(
                    "Document ingestion file already has a different outcome"
                )
            _ = await connection.execute(
                """UPDATE document_ingest_file_runs
                   SET outcome = %s, generation_id = %s, updated_at = now()
                   WHERE operation_id = %s AND drive_id = %s AND item_id = %s""",
                (outcome.value, generation_id, operation_id, drive_id, item_id),
            )
            if not is_conflict:
                await self._record_processing_state(
                    connection,
                    drive_id,
                    item_id,
                    content_version,
                    policy_version,
                    outcome,
                    generation_id,
                    failure_stage,
                    failure_detail,
                )
            _record_file_summary(
                summary,
                drive_id,
                item_id,
                outcome,
                failure_stage,
                failure_detail,
                vectorization,
                vector_store,
            )
            _ = await connection.execute(
                "UPDATE operation_runs SET summary = %s WHERE id = %s",
                (Jsonb(summary), operation_id),
            )

    async def _record_processing_state(
        self,
        connection: AsyncConnection[tuple[object, ...]],
        drive_id: str,
        item_id: str,
        content_version: str | None,
        policy_version: str,
        outcome: ProcessingOutcome,
        generation_id: str | None,
        failure_stage: str | None,
        failure_detail: str | None,
    ) -> None:
        succeeded = outcome == ProcessingOutcome.SUCCEEDED
        _ = await connection.execute(
            """INSERT INTO document_processing_state (
                 drive_id, item_id, active_content_version, active_policy_version,
                 active_generation_id, last_attempt_content_version,
                 last_attempt_policy_version, last_outcome, deferred,
                 failure_stage, failure_detail, updated_at
               ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, FALSE, %s, %s, now())
               ON CONFLICT (drive_id, item_id) DO UPDATE SET
                 active_content_version = CASE WHEN %s THEN EXCLUDED.active_content_version
                   ELSE document_processing_state.active_content_version END,
                 active_policy_version = CASE WHEN %s THEN EXCLUDED.active_policy_version
                   ELSE document_processing_state.active_policy_version END,
                 active_generation_id = CASE WHEN %s THEN EXCLUDED.active_generation_id
                   ELSE document_processing_state.active_generation_id END,
                 last_attempt_content_version = EXCLUDED.last_attempt_content_version,
                 last_attempt_policy_version = EXCLUDED.last_attempt_policy_version,
                 last_outcome = EXCLUDED.last_outcome, deferred = FALSE,
                 failure_stage = EXCLUDED.failure_stage,
                 failure_detail = EXCLUDED.failure_detail, updated_at = now()""",
            (
                drive_id,
                item_id,
                content_version if succeeded else None,
                policy_version if succeeded else None,
                generation_id if succeeded else None,
                content_version,
                policy_version,
                outcome.value,
                failure_stage,
                failure_detail,
                succeeded,
                succeeded,
                succeeded,
            ),
        )

    @override
    async def finish_ingestion(
        self,
        operation_id: UUID,
        selected_count: int,
        succeeded_count: int,
        failed_count: int,
    ) -> None:
        if min(selected_count, succeeded_count, failed_count) < 0:
            raise ValueError("Document ingestion counts must be non-negative")
        async with staging_transaction(self._pool) as connection:
            summary = await self._lock_ingestion(connection, operation_id)
            if "content_ingestion" not in summary:
                raise ValueError("Document processing has not started")
            cursor = await connection.execute(
                """SELECT count(*) FILTER (WHERE outcome <> 'deferred'),
                          count(*) FILTER (WHERE outcome = 'succeeded'),
                          count(*) FILTER (WHERE outcome IN ('failed', 'no_usable_chunks')),
                          count(*) FILTER (WHERE outcome IN ('selected', 'processing'))
                   FROM document_ingest_file_runs WHERE operation_id = %s""",
                (operation_id,),
            )
            counts = await cursor.fetchone()
            if counts != (selected_count, succeeded_count, failed_count, 0):
                raise ValueError(
                    "Document ingestion counts do not match recorded outcomes"
                )
            content = dict(
                cast(dict[str, object], summary.get("content_ingestion", {}))
            )
            content.update(
                selected_count=selected_count,
                succeeded_count=succeeded_count,
                failed_count=failed_count,
            )
            summary["content_ingestion"] = content
            _ = await connection.execute(
                """UPDATE operation_runs SET status = %s, finished_at = now(),
                     failure_code = %s, summary = %s WHERE id = %s""",
                (
                    "failed" if failed_count else "complete",
                    "document.ingestion_failed" if failed_count else None,
                    Jsonb(summary),
                    operation_id,
                ),
            )

    @override
    async def abort_ingestion(
        self,
        operation_id: UUID,
        failure_code: str,
        *,
        interrupted: bool = False,
        summary: DocumentDiscoverySummary | None = None,
    ) -> None:
        with anyio.CancelScope(shield=True):
            async with staging_transaction(self._pool) as connection:
                await self._abort_ingestion(
                    connection,
                    operation_id,
                    failure_code,
                    interrupted=interrupted,
                    summary=summary,
                )

    async def _abort_ingestion(
        self,
        connection: AsyncConnection[tuple[object, ...]],
        operation_id: UUID,
        failure_code: str,
        *,
        interrupted: bool,
        summary: DocumentDiscoverySummary | None = None,
    ) -> None:
        cursor = await connection.execute(
            """SELECT summary FROM operation_runs WHERE id = %s
               AND kind = 'document.ingest' AND status = 'running' FOR UPDATE""",
            (operation_id,),
        )
        row = cast(tuple[dict[str, object]] | None, await cursor.fetchone())
        if row is None:
            return
        operation_summary = row[0]
        if summary is not None:
            operation_summary.update(record_to_json(summary))
        content = dict(
            cast(dict[str, object], operation_summary.get("content_ingestion", {}))
        )
        failures = list(cast(list[object], content.get("failures", [])))
        cursor = await connection.execute(
            """UPDATE document_ingest_file_runs SET outcome = 'failed', updated_at = now()
               WHERE operation_id = %s AND outcome IN ('selected', 'processing')
               RETURNING drive_id, item_id""",
            (operation_id,),
        )
        unfinished = await cursor.fetchall()
        for drive_id, item_id in unfinished:
            failures.append(
                {
                    "drive_id": drive_id,
                    "item_id": item_id,
                    "stage": "interrupted" if interrupted else "aborted",
                    "detail": "Document ingestion was interrupted"
                    if interrupted
                    else "Document ingestion was aborted",
                }
            )
        if content or unfinished:
            content["failed_count"] = cast(int, content.get("failed_count", 0)) + len(
                unfinished
            )
            content["failures"] = failures
            operation_summary["content_ingestion"] = content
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
        _ = await connection.execute(
            """UPDATE operation_runs SET status = %s, finished_at = now(),
                 failure_code = %s, summary = %s WHERE id = %s""",
            (
                "interrupted" if interrupted else "failed",
                failure_code,
                Jsonb(operation_summary),
                operation_id,
            ),
        )

    async def interrupt_ingestions(self) -> None:
        """Finish orphaned parent operations and their unfinished work at startup."""
        with anyio.CancelScope(shield=True):
            async with staging_transaction(self._pool) as connection:
                cursor = await connection.execute(
                    """SELECT id FROM operation_runs
                       WHERE kind = 'document.ingest' AND status = 'running'
                       ORDER BY id FOR UPDATE"""
                )
                for (operation_id,) in await cursor.fetchall():
                    await self._abort_ingestion(
                        connection,
                        cast(UUID, operation_id),
                        "process_interrupted",
                        interrupted=True,
                    )
                _ = await connection.execute(
                    """DELETE FROM document_metadata_staging AS staging
                       USING document_metadata_runs AS run
                       WHERE staging.run_id = run.id AND run.status = 'running'"""
                )
                _ = await connection.execute(
                    """UPDATE document_metadata_runs SET status = 'interrupted',
                       finished_at = now() WHERE status = 'running'"""
                )
