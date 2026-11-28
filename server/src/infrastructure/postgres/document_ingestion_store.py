"""Persist candidate selection and per-document processing outcomes."""

from collections.abc import Mapping
from typing import cast
from uuid import UUID

from psycopg.types.json import Jsonb

from domain.models.documents.document_ingestion import (
    DocumentFileIngestSelection,
    DocumentProcessingCandidate,
    DocumentProcessingState,
    ProcessingOutcome,
)
from infrastructure.postgres.pool_store import PoolStorePostgres
from infrastructure.postgres.transactions import staging_transaction


class DocumentIngestionStoreMethods(PoolStorePostgres):
    async def interrupt_document_ingestions(self) -> None:
        """Persist an interrupted outcome for content phases left active at startup."""
        async with staging_transaction(self._pool) as connection:
            _ = await connection.execute(
                """WITH interrupted_files AS (
                     UPDATE document_ingest_file_runs AS file_run
                   SET outcome = 'failed', updated_at = now()
                   WHERE outcome = 'selected' AND operation_id IN (
                     SELECT id FROM operation_runs
                     WHERE kind = 'document.ingest' AND status = 'running'
                     )
                     RETURNING operation_id, drive_id, item_id
                   ), interruption_failures AS (
                     SELECT operation_id, jsonb_agg(jsonb_build_object(
                       'drive_id', drive_id, 'item_id', item_id,
                       'stage', 'interrupted',
                       'detail', 'Document ingestion was interrupted'
                     )) AS failures
                     FROM interrupted_files GROUP BY operation_id
                   )
                   UPDATE operation_runs AS operation
                   SET status = 'interrupted', finished_at = now(),
                       failure_code = 'process_interrupted',
                       summary = jsonb_set(
                         operation.summary, '{content_ingestion}',
                         COALESCE(operation.summary->'content_ingestion', '{}'::jsonb)
                           || jsonb_build_object(
                             'failed_count', (
                               SELECT count(*) FROM document_ingest_file_runs
                               WHERE operation_id = operation.id
                                 AND outcome IN ('failed', 'no_usable_chunks')
                             ) + COALESCE(jsonb_array_length((
                               SELECT failures FROM interruption_failures
                               WHERE operation_id = operation.id
                             )), 0),
                             'failures', COALESCE(
                               operation.summary->'content_ingestion'->'failures',
                               '[]'::jsonb
                             ) || COALESCE((
                               SELECT failures FROM interruption_failures
                               WHERE operation_id = operation.id
                             ), '[]'::jsonb)
                           ), TRUE)
                   WHERE operation.kind = 'document.ingest'
                     AND operation.status = 'running'"""
            )

    async def begin_document_ingestion(
        self, operation_id: UUID, selected_count: int
    ) -> None:
        if selected_count < 0:
            raise ValueError("selected_count must be non-negative")
        async with staging_transaction(self._pool) as connection:
            cursor = await connection.execute(
                """UPDATE operation_runs
                   SET kind = 'document.ingest', status = 'running',
                       finished_at = NULL, failure_code = NULL,
                       summary = summary || jsonb_build_object(
                         'content_ingestion', jsonb_build_object(
                           'selected_count', %s, 'succeeded_count', 0,
                           'failed_count', 0, 'failures', '[]'::jsonb))
                   WHERE id = %s AND kind = 'metadata.ingest' AND status = 'complete'
                   RETURNING id""",
                (selected_count, operation_id),
            )
            if await cursor.fetchone() is None:
                raise ValueError("Metadata operation cannot begin document ingestion")

    async def record_document_ingest_result(
        self,
        operation_id: UUID,
        drive_id: str,
        item_id: str,
        outcome: str,
        *,
        failure_stage: str | None = None,
        failure_detail: str | None = None,
        vectorization: Mapping[str, object] | None = None,
        vector_store: Mapping[str, object] | None = None,
    ) -> None:
        if outcome not in {"succeeded", "failed", "no_usable_chunks"}:
            raise ValueError("Unsupported document ingestion outcome")
        async with staging_transaction(self._pool) as connection:
            operation = await connection.execute(
                """SELECT summary FROM operation_runs
                   WHERE id = %s AND kind = 'document.ingest' AND status = 'running'
                   FOR UPDATE""",
                (operation_id,),
            )
            operation_row = cast(
                tuple[dict[str, object]] | None, await operation.fetchone()
            )
            if operation_row is None:
                raise ValueError("Document ingestion operation is not active")
            file_run = await connection.execute(
                """UPDATE document_ingest_file_runs
                   SET outcome = %s, updated_at = now()
                   WHERE operation_id = %s AND drive_id = %s AND item_id = %s
                     AND outcome = 'selected'
                   RETURNING operation_id""",
                (outcome, operation_id, drive_id, item_id),
            )
            if await file_run.fetchone() is None:
                raise ValueError("Selected document ingestion file is not active")
            counts_cursor = await connection.execute(
                """SELECT count(*) FILTER (WHERE outcome = 'succeeded'),
                          count(*) FILTER (WHERE outcome IN ('failed', 'no_usable_chunks'))
                   FROM document_ingest_file_runs WHERE operation_id = %s""",
                (operation_id,),
            )
            counts = cast(tuple[int, int] | None, await counts_cursor.fetchone())
            if counts is None:
                raise ValueError("Document ingestion file counts are unavailable")
            summary = operation_row[0]
            content_ingestion = dict(
                cast(dict[str, object], summary.get("content_ingestion", {}))
            )
            failures = list(cast(list[object], content_ingestion.get("failures", [])))
            if outcome in {"failed", "no_usable_chunks"}:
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
            content_ingestion.update(
                {
                    "succeeded_count": counts[0],
                    "failed_count": counts[1],
                    "failures": failures,
                }
            )
            summary["content_ingestion"] = content_ingestion
            _ = await connection.execute(
                "UPDATE operation_runs SET summary = %s WHERE id = %s AND status = 'running'",
                (Jsonb(summary), operation_id),
            )

    async def finish_document_ingestion(
        self,
        operation_id: UUID,
        selected_count: int,
        succeeded_count: int,
        failed_count: int,
    ) -> None:
        if min(selected_count, succeeded_count, failed_count) < 0:
            raise ValueError("Document ingestion counts must be non-negative")
        if succeeded_count + failed_count != selected_count:
            raise ValueError("Document ingestion result counts do not match selection")
        async with staging_transaction(self._pool) as connection:
            cursor = await connection.execute(
                """UPDATE operation_runs
                   SET status = CASE WHEN %s > 0 THEN 'failed' ELSE 'complete' END,
                       finished_at = now(),
                       failure_code = CASE WHEN %s > 0
                         THEN 'document.ingestion_failed' ELSE NULL END,
                       summary = jsonb_set(
                         summary, '{content_ingestion}',
                         COALESCE(summary->'content_ingestion', '{}'::jsonb)
                           || jsonb_build_object('selected_count', %s,
                             'succeeded_count', %s, 'failed_count', %s), TRUE)
                   WHERE id = %s AND kind = 'document.ingest' AND status = 'running'
                   RETURNING id""",
                (
                    failed_count,
                    failed_count,
                    selected_count,
                    succeeded_count,
                    failed_count,
                    operation_id,
                ),
            )
            if await cursor.fetchone() is None:
                raise ValueError("Document ingestion operation is not active")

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
                          COALESCE(state.deferred, FALSE)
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

    async def record_document_ingest_selections(
        self,
        operation_id: UUID,
        selections: tuple[DocumentFileIngestSelection, ...],
    ) -> None:
        async with staging_transaction(self._pool) as connection:
            for selection in selections:
                _ = await connection.execute(
                    """INSERT INTO document_ingest_file_runs (
                         operation_id, drive_id, item_id, relative_path,
                         source_content_version, processing_policy_version,
                         statuses, selection_reasons, outcome
                       ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (operation_id, drive_id, item_id) DO UPDATE SET
                         relative_path = EXCLUDED.relative_path,
                         source_content_version = EXCLUDED.source_content_version,
                         processing_policy_version = EXCLUDED.processing_policy_version,
                         statuses = EXCLUDED.statuses,
                         selection_reasons = EXCLUDED.selection_reasons,
                         outcome = EXCLUDED.outcome, updated_at = now()""",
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

    async def record_document_processing_outcome(
        self,
        drive_id: str,
        item_id: str,
        source_content_version: str | None,
        processing_policy_version: str,
        outcome: ProcessingOutcome | str,
        *,
        is_deferred: bool = False,
        failure_stage: str | None = None,
        failure_detail: str | None = None,
    ) -> None:
        outcome_value = (
            outcome.value if isinstance(outcome, ProcessingOutcome) else outcome
        )
        if outcome_value == "deferred":
            async with self._pool.connection() as connection:
                _ = await connection.execute(
                    """INSERT INTO document_processing_state
                         (drive_id, item_id, deferred, updated_at)
                       VALUES (%s, %s, TRUE, now())
                       ON CONFLICT (drive_id, item_id) DO UPDATE SET
                         deferred = TRUE, updated_at = now()""",
                    (drive_id, item_id),
                )
            return
        if outcome_value not in {item.value for item in ProcessingOutcome}:
            raise ValueError("Unsupported document processing outcome")
        active_update = outcome_value == ProcessingOutcome.SUCCEEDED.value
        async with self._pool.connection() as connection:
            _ = await connection.execute(
                """INSERT INTO document_processing_state (
                     drive_id, item_id, active_content_version, active_policy_version,
                     last_attempt_content_version, last_attempt_policy_version,
                     last_outcome, deferred, failure_stage, failure_detail, updated_at
                   ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
                   ON CONFLICT (drive_id, item_id) DO UPDATE SET
                     active_content_version = CASE WHEN %s THEN EXCLUDED.active_content_version
                       ELSE document_processing_state.active_content_version END,
                     active_policy_version = CASE WHEN %s THEN EXCLUDED.active_policy_version
                       ELSE document_processing_state.active_policy_version END,
                     last_attempt_content_version = EXCLUDED.last_attempt_content_version,
                     last_attempt_policy_version = EXCLUDED.last_attempt_policy_version,
                     last_outcome = EXCLUDED.last_outcome,
                     deferred = %s,
                     failure_stage = EXCLUDED.failure_stage,
                     failure_detail = EXCLUDED.failure_detail,
                     updated_at = now()""",
                (
                    drive_id,
                    item_id,
                    source_content_version if active_update else None,
                    processing_policy_version if active_update else None,
                    source_content_version,
                    processing_policy_version,
                    outcome_value,
                    is_deferred,
                    failure_stage,
                    failure_detail,
                    active_update,
                    active_update,
                    is_deferred,
                ),
            )
