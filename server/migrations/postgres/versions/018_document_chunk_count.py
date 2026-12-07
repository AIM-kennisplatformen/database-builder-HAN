"""Keep document generation chunk counts in PostgreSQL file history."""

from alembic import op

revision = "018_document_chunk_count"
down_revision = "017_employee_operation_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql(
        "ALTER TABLE document_ingest_file_runs ADD COLUMN chunk_count INTEGER CHECK (chunk_count >= 0)"
    )
    connection.exec_driver_sql(
        """CREATE OR REPLACE VIEW document_current_processing AS
           SELECT event.drive_id, event.item_id,
                  success.source_content_version AS active_content_version,
                  success.processing_policy_version AS active_policy_version,
                  success.generation_id AS active_generation_id,
                  attempt.source_content_version AS last_attempt_content_version,
                  attempt.processing_policy_version AS last_attempt_policy_version,
                  attempt.outcome AS last_outcome,
                  event.outcome = 'deferred' AS deferred,
                  success.chunk_count AS active_chunk_count
           FROM (
             SELECT DISTINCT ON (drive_id, item_id) drive_id, item_id, outcome
             FROM document_ingest_file_runs
             WHERE processing_state_recorded_at IS NOT NULL
             ORDER BY drive_id, item_id, processing_state_recorded_at DESC, operation_id DESC
           ) AS event
           LEFT JOIN LATERAL (
             SELECT source_content_version, processing_policy_version, generation_id, chunk_count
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


def downgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql("DROP VIEW document_current_processing")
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
    connection.exec_driver_sql(
        "ALTER TABLE document_ingest_file_runs DROP COLUMN chunk_count"
    )
