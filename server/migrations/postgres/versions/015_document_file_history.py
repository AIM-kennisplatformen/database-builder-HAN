"""Derive document checkpoints and generation provenance from file history."""

from alembic import op

revision = "015_document_file_history"
down_revision = "014_workbook_resolution"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql(
        "ALTER TABLE document_ingest_file_runs ADD COLUMN processing_state_recorded_at TIMESTAMPTZ"
    )
    predicates = {
        "state": "processing_state_recorded_at IS NOT NULL",
        "success": "processing_state_recorded_at IS NOT NULL AND outcome = 'succeeded' AND generation_id IS NOT NULL",
        "attempt": "processing_state_recorded_at IS NOT NULL AND outcome IN ('succeeded', 'failed', 'no_usable_chunks')",
    }
    for kind, predicate in predicates.items():
        connection.exec_driver_sql(
            f"""CREATE INDEX document_ingest_file_runs_{kind}
               ON document_ingest_file_runs
                 (drive_id, item_id, processing_state_recorded_at DESC, operation_id DESC)
               WHERE {predicate}"""
        )
    connection.exec_driver_sql(
        """CREATE VIEW document_current_processing AS
           SELECT event.drive_id, event.item_id,
                  success.source_content_version AS active_content_version,
                  success.processing_policy_version AS active_policy_version,
                  success.generation_id AS active_generation_id,
                  attempt.source_content_version AS last_attempt_content_version,
                  attempt.processing_policy_version AS last_attempt_policy_version,
                  attempt.outcome AS last_outcome,
                  event.outcome = 'deferred' AS deferred
           FROM (
             SELECT DISTINCT ON (drive_id, item_id) drive_id, item_id, outcome
             FROM document_ingest_file_runs
             WHERE processing_state_recorded_at IS NOT NULL
             ORDER BY drive_id, item_id, processing_state_recorded_at DESC, operation_id DESC
           ) AS event
           LEFT JOIN LATERAL (
             SELECT source_content_version, processing_policy_version, generation_id
             FROM document_ingest_file_runs
             WHERE drive_id = event.drive_id AND item_id = event.item_id
               AND processing_state_recorded_at IS NOT NULL
               AND outcome = 'succeeded' AND generation_id IS NOT NULL
             ORDER BY processing_state_recorded_at DESC, operation_id DESC LIMIT 1
           ) AS success ON TRUE
           LEFT JOIN LATERAL (
             SELECT source_content_version, processing_policy_version, outcome
             FROM document_ingest_file_runs
             WHERE drive_id = event.drive_id AND item_id = event.item_id
               AND processing_state_recorded_at IS NOT NULL
               AND outcome IN ('succeeded', 'failed', 'no_usable_chunks')
             ORDER BY processing_state_recorded_at DESC, operation_id DESC LIMIT 1
           ) AS attempt ON TRUE"""
    )
    connection.exec_driver_sql("DROP TABLE document_processing_state")
    connection.exec_driver_sql("DROP TABLE document_provenance")


def downgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql("DROP VIEW document_current_processing")
    for kind in ("state", "success", "attempt"):
        connection.exec_driver_sql(f"DROP INDEX document_ingest_file_runs_{kind}")
    connection.exec_driver_sql(
        "ALTER TABLE document_ingest_file_runs DROP COLUMN processing_state_recorded_at"
    )
    connection.exec_driver_sql(
        """CREATE TABLE document_processing_state (
             drive_id TEXT NOT NULL, item_id TEXT NOT NULL,
             active_content_version TEXT, active_policy_version TEXT,
             active_generation_id TEXT, last_attempt_content_version TEXT,
             last_attempt_policy_version TEXT,
             last_outcome TEXT CHECK (last_outcome IN ('succeeded', 'failed', 'no_usable_chunks')),
             deferred BOOLEAN NOT NULL DEFAULT FALSE, failure_stage TEXT, failure_detail TEXT,
             updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY (drive_id, item_id))"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE document_provenance (
             drive_id TEXT NOT NULL, item_id TEXT NOT NULL,
             generation_id TEXT NOT NULL, source_content_version TEXT,
             PRIMARY KEY (drive_id, item_id, generation_id))"""
    )
