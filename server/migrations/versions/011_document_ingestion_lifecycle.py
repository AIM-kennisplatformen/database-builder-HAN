"""Consolidate document ingestion history and publication checkpoints."""

from typing import cast

from alembic import op

revision = "011_document_ingestion_lifecycle"
down_revision = "010_document_ingest_operations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql(
        "UPDATE operation_runs SET kind = 'document.ingest' WHERE kind = 'metadata.ingest'"
    )
    connection.exec_driver_sql(
        "ALTER TABLE operation_runs DROP CONSTRAINT operation_runs_kind_check"
    )
    connection.exec_driver_sql(
        """ALTER TABLE operation_runs ADD CONSTRAINT operation_runs_kind_check
           CHECK (kind IN ('employee.sync', 'document.ingest', 'ubwfris.ib', 'ubwfris.rha'))"""
    )
    connection.exec_driver_sql(
        "ALTER TABLE document_processing_state ADD COLUMN active_generation_id TEXT"
    )
    connection.exec_driver_sql(
        "ALTER TABLE document_ingest_file_runs ADD COLUMN generation_id TEXT"
    )
    connection.exec_driver_sql(
        "ALTER TABLE document_ingest_file_runs DROP CONSTRAINT document_ingest_file_runs_outcome_check"
    )
    connection.exec_driver_sql(
        """ALTER TABLE document_ingest_file_runs ADD CONSTRAINT document_ingest_file_runs_outcome_check
           CHECK (outcome IN ('selected', 'processing', 'deferred', 'failed',
                              'succeeded', 'no_usable_chunks'))"""
    )
    connection.exec_driver_sql(
        """CREATE UNIQUE INDEX document_ingest_file_runs_one_processing
           ON document_ingest_file_runs (drive_id, item_id) WHERE outcome = 'processing'"""
    )
    connection.exec_driver_sql("DROP VIEW published_document_catalog")


def downgrade() -> None:
    connection = op.get_bind()
    has_generations = cast(
        bool,
        connection.exec_driver_sql(
            """SELECT EXISTS (SELECT 1 FROM document_processing_state
                          WHERE active_generation_id IS NOT NULL)
           OR EXISTS (SELECT 1 FROM document_ingest_file_runs
                      WHERE generation_id IS NOT NULL)"""
        ).scalar_one(),
    )
    if has_generations:
        raise RuntimeError(
            "Cannot downgrade while document generation checkpoints exist"
        )
    has_claims = cast(
        bool,
        connection.exec_driver_sql(
            "SELECT EXISTS (SELECT 1 FROM document_ingest_file_runs WHERE outcome = 'processing')"
        ).scalar_one(),
    )
    if has_claims:
        raise RuntimeError("Cannot downgrade while document processing claims exist")
    connection.exec_driver_sql("DROP INDEX document_ingest_file_runs_one_processing")
    connection.exec_driver_sql(
        "ALTER TABLE document_ingest_file_runs DROP CONSTRAINT document_ingest_file_runs_outcome_check"
    )
    connection.exec_driver_sql(
        """ALTER TABLE document_ingest_file_runs ADD CONSTRAINT document_ingest_file_runs_outcome_check
           CHECK (outcome IN ('selected', 'deferred', 'failed', 'succeeded', 'no_usable_chunks'))"""
    )
    connection.exec_driver_sql(
        """CREATE VIEW published_document_catalog AS
           SELECT source.* FROM document_ms_graph_sources AS source
           WHERE EXISTS (
             SELECT 1 FROM document_metadata_observations AS observation
             WHERE observation.drive_id = source.drive_id
               AND observation.item_id = source.item_id AND observation.visible)"""
    )
    connection.exec_driver_sql(
        "ALTER TABLE document_ingest_file_runs DROP COLUMN generation_id"
    )
    connection.exec_driver_sql(
        "ALTER TABLE document_processing_state DROP COLUMN active_generation_id"
    )
    connection.exec_driver_sql(
        "ALTER TABLE operation_runs DROP CONSTRAINT operation_runs_kind_check"
    )
    connection.exec_driver_sql(
        """ALTER TABLE operation_runs ADD CONSTRAINT operation_runs_kind_check
           CHECK (kind IN ('employee.sync', 'metadata.ingest', 'document.ingest',
                           'ubwfris.ib', 'ubwfris.rha'))"""
    )
