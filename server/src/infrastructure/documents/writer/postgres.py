"""Persist one document ingestion lifecycle and its durable checkpoints."""

from collections.abc import Mapping
from typing import cast, override
from uuid import UUID, uuid4

import anyio
from psycopg import AsyncConnection
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from domain.models.documents.ingestion.models import (
    DocumentFileIngestSelection,
    ProcessingOutcome,
)
from domain.models.documents.ingestion.operation import (
    DocumentDiscoverySummary,
    DocumentIngestionDomainIds,
)
from domain.ports.documents.writer import (
    DocumentFileClaim,
    DocumentInventory,
    DocumentWriter,
)
from infrastructure.documents.writer.inventory import DocumentInventoryPostgres
from infrastructure.shared.postgres.json_serialization import record_to_json
from infrastructure.shared.postgres.pool_store import PoolStorePostgres
from infrastructure.shared.postgres.transactions import pool_transaction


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


class DocumentWriterPostgres(PoolStorePostgres, DocumentWriter):
    """Commit discovery, selection, and processing outcomes transactionally."""

    def __init__(self, pool: AsyncConnectionPool) -> None:
        super().__init__(pool)
        self._inventory: DocumentInventoryPostgres = DocumentInventoryPostgres(pool)

    @property
    @override
    def inventory(self) -> DocumentInventory:
        return self._inventory

    @override
    async def begin_ingestion(self, principal_id: str, group_id: str) -> UUID:
        operation_id = uuid4()
        async with pool_transaction(self._pool) as connection:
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
        async with pool_transaction(self._pool) as connection:
            summary = await self._lock_ingestion(connection, operation_id)
            if "content_ingestion" in summary:
                raise ValueError("Document processing has already started")
            for selection in selections:
                _ = await connection.execute(
                    """INSERT INTO document_ingest_file_runs (
                         operation_id, drive_id, item_id, relative_path,
                         source_content_version, processing_policy_version,
                         statuses, selection_reasons, outcome, processing_state_recorded_at
                       ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s,
                         CASE WHEN %s THEN clock_timestamp() ELSE NULL END)""",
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
                        selection.outcome == "deferred",
                    ),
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
    async def claim_file(
        self, operation_id: UUID, drive_id: str, item_id: str
    ) -> DocumentFileClaim | None:
        """Reserve an item across operations without holding a pool connection."""
        try:
            async with pool_transaction(self._pool) as connection:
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
                candidate = await self._inventory.query_claimed_candidate(
                    connection, operation_id, drive_id, item_id
                )
        except UniqueViolation as exc:
            if exc.diag.constraint_name != "document_ingest_file_runs_one_processing":
                raise
            return None
        return DocumentFileClaim(candidate)

    @override
    async def record_file_outcome(
        self,
        operation_id: UUID,
        drive_id: str,
        item_id: str,
        outcome: ProcessingOutcome,
        *,
        generation_id: str | None = None,
        chunk_count: int | None = None,
        update_processing_state: bool = True,
        failure_stage: str | None = None,
        failure_detail: str | None = None,
        vectorization: Mapping[str, object] | None = None,
        vector_store: Mapping[str, object] | None = None,
    ) -> None:
        outcome = ProcessingOutcome(outcome)
        if chunk_count is not None and chunk_count < 0:
            raise ValueError("Document chunk count must be nonnegative")
        if (
            outcome == ProcessingOutcome.SUCCEEDED
            and update_processing_state
            and not generation_id
        ):
            raise ValueError("Successful document processing requires a generation ID")
        async with pool_transaction(self._pool) as connection:
            summary = await self._lock_ingestion(connection, operation_id)
            cursor = await connection.execute(
                """SELECT outcome, generation_id
                   FROM document_ingest_file_runs
                   WHERE operation_id = %s AND drive_id = %s AND item_id = %s
                   FOR UPDATE""",
                (operation_id, drive_id, item_id),
            )
            row = cast(tuple[str, str | None] | None, await cursor.fetchone())
            if row is None:
                raise ValueError("Document ingestion file was not selected")
            previous_outcome, previous_generation = row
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
                   SET outcome = %s, generation_id = %s, chunk_count = %s,
                     processing_state_recorded_at = CASE WHEN %s THEN clock_timestamp() ELSE NULL END,
                     updated_at = now()
                   WHERE operation_id = %s AND drive_id = %s AND item_id = %s""",
                (
                    outcome.value,
                    generation_id,
                    chunk_count,
                    update_processing_state
                    and not is_conflict
                    and failure_stage not in {"source_changed", "processing_conflict"},
                    operation_id,
                    drive_id,
                    item_id,
                ),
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

    @override
    async def is_generation_recorded(
        self, operation_id: UUID, drive_id: str, item_id: str, generation_id: str
    ) -> bool:
        async with pool_transaction(self._pool) as connection:
            # Lock by file run so an unresolved commit finishes before readback.
            cursor = await connection.execute(
                """SELECT generation_id = %s AND outcome = 'succeeded'
                          AND processing_state_recorded_at IS NOT NULL
                   FROM document_ingest_file_runs
                   WHERE operation_id = %s AND drive_id = %s AND item_id = %s
                   FOR SHARE""",
                (generation_id, operation_id, drive_id, item_id),
            )
            row = await cursor.fetchone()
            return row is not None and row[0] is True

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
        async with pool_transaction(self._pool) as connection:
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
            async with pool_transaction(self._pool) as connection:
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
        await self._inventory.abort_runs(
            connection, operation_id, operation_summary, interrupted=interrupted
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
            async with pool_transaction(self._pool) as connection:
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
                await self._inventory.interrupt_orphaned_runs(connection)
