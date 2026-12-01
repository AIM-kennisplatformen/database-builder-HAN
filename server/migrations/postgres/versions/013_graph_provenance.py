"""Retain graph source ownership and durable employee publication intent."""

from alembic import op

revision = "013_graph_provenance"
down_revision = "012_document_provenance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql(
        """CREATE TABLE graph_provenance (
             source_type TEXT NOT NULL,
             source_id TEXT NOT NULL,
             row_number INTEGER NOT NULL DEFAULT 0,
             fact_type TEXT NOT NULL,
             fact_id TEXT NOT NULL,
             PRIMARY KEY (source_type, source_id, row_number, fact_type, fact_id)
           )"""
    )
    connection.exec_driver_sql(
        "CREATE INDEX graph_provenance_fact ON graph_provenance (fact_type, fact_id)"
    )
    connection.exec_driver_sql(
        """CREATE TABLE graph_publication_intents (
             source_type TEXT NOT NULL,
             source_id TEXT NOT NULL,
             records JSONB NOT NULL,
             PRIMARY KEY (source_type, source_id)
           )"""
    )
    connection.exec_driver_sql(
        "ALTER TABLE employee_sync_runs ADD COLUMN publish_requested BOOLEAN NOT NULL DEFAULT FALSE, ADD COLUMN publication_counts JSONB"
    )
    connection.exec_driver_sql(
        "ALTER TABLE employee_sync_staging ADD COLUMN account_enabled BOOLEAN"
    )
    for table in ("ubwfris_rha_rows", "ubwfris_rha_rows_staging"):
        connection.exec_driver_sql(
            f"""ALTER TABLE {table} ADD COLUMN department TEXT NOT NULL DEFAULT '',
                ADD COLUMN department_name TEXT NOT NULL DEFAULT '',
                ADD COLUMN team_name TEXT NOT NULL DEFAULT ''"""
        )


def downgrade() -> None:
    connection = op.get_bind()
    for table in ("ubwfris_rha_rows", "ubwfris_rha_rows_staging"):
        connection.exec_driver_sql(
            f"ALTER TABLE {table} DROP COLUMN department, DROP COLUMN department_name, DROP COLUMN team_name"
        )
    connection.exec_driver_sql(
        "ALTER TABLE employee_sync_staging DROP COLUMN account_enabled"
    )
    connection.exec_driver_sql(
        "ALTER TABLE employee_sync_runs DROP COLUMN publish_requested, DROP COLUMN publication_counts"
    )
    connection.exec_driver_sql("DROP TABLE graph_provenance")
    connection.exec_driver_sql("DROP TABLE graph_publication_intents")
