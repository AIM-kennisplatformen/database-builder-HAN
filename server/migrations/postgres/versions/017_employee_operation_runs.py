"""Consolidate employee publication into operations and remove unused stores."""

from pathlib import Path

from alembic import op

revision = "017_employee_operation_runs"
down_revision = "016_document_source_records"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql(
        """ALTER TABLE operation_runs
           ADD COLUMN publish_requested BOOLEAN NOT NULL DEFAULT FALSE,
           ADD COLUMN publication_counts JSONB"""
    )
    connection.exec_driver_sql(
        "ALTER TABLE employee_sync_staging DROP CONSTRAINT employee_sync_staging_run_id_fkey"
    )
    connection.exec_driver_sql(
        """ALTER TABLE employee_sync_staging
           ADD CONSTRAINT employee_sync_staging_run_id_fkey
           FOREIGN KEY (run_id) REFERENCES operation_runs(id) ON DELETE CASCADE"""
    )
    connection.exec_driver_sql("DROP TABLE employee_sync_runs")
    connection.exec_driver_sql("DROP VIEW user_ms_graph_current")
    connection.exec_driver_sql("DROP FUNCTION user_ms_graph_at(timestamptz)")
    connection.exec_driver_sql("DROP TABLE user_overrides")
    connection.exec_driver_sql("DROP TABLE user_ms_graph_sources")


def downgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql(
        """CREATE TABLE employee_sync_runs (
             id UUID PRIMARY KEY,
             status TEXT NOT NULL CHECK (
               status IN ('running', 'complete', 'failed', 'interrupted')),
             started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
             finished_at TIMESTAMPTZ,
             publish_requested BOOLEAN NOT NULL DEFAULT FALSE,
             publication_counts JSONB)"""
    )
    connection.exec_driver_sql(
        "ALTER TABLE employee_sync_staging DROP CONSTRAINT employee_sync_staging_run_id_fkey"
    )
    connection.exec_driver_sql(
        """ALTER TABLE employee_sync_staging
           ADD CONSTRAINT employee_sync_staging_run_id_fkey
           FOREIGN KEY (run_id) REFERENCES employee_sync_runs(id) ON DELETE CASCADE"""
    )
    connection.exec_driver_sql(
        "ALTER TABLE operation_runs DROP COLUMN publish_requested, DROP COLUMN publication_counts"
    )
    initial_schema = Path(__file__).with_name("001_initial.sql")
    connection.exec_driver_sql(initial_schema.read_text())
