"""Expose document content ingestion in operation history."""

from alembic import op

revision = "010_document_ingest_operations"
down_revision = "009_document_ingestion_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql(
        "ALTER TABLE operation_runs DROP CONSTRAINT operation_runs_kind_check"
    )
    connection.exec_driver_sql(
        """ALTER TABLE operation_runs ADD CONSTRAINT operation_runs_kind_check
           CHECK (kind IN (
             'employee.sync', 'metadata.ingest', 'ubwfris.ib', 'ubwfris.rha',
             'document.ingest'
           ))"""
    )


def downgrade() -> None:
    connection = op.get_bind()
    has_document_ingest_operations = connection.exec_driver_sql(
        "SELECT EXISTS (SELECT 1 FROM operation_runs WHERE kind = 'document.ingest')"
    ).scalar_one()
    if has_document_ingest_operations:
        raise RuntimeError(
            "Cannot downgrade while document ingestion operation history exists"
        )
    connection.exec_driver_sql(
        "ALTER TABLE operation_runs DROP CONSTRAINT operation_runs_kind_check"
    )
    connection.exec_driver_sql(
        """ALTER TABLE operation_runs ADD CONSTRAINT operation_runs_kind_check
           CHECK (kind IN (
             'employee.sync', 'metadata.ingest', 'ubwfris.ib', 'ubwfris.rha'
           ))"""
    )
