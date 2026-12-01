"""Retain Microsoft Graph document generation provenance in PostgreSQL."""

from alembic import op

revision = "012_document_provenance"
down_revision = "011_document_ingestion_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        """CREATE TABLE document_provenance (
             drive_id TEXT NOT NULL,
             item_id TEXT NOT NULL,
             generation_id TEXT NOT NULL,
             source_content_version TEXT,
             PRIMARY KEY (drive_id, item_id, generation_id)
           )"""
    )


def downgrade() -> None:
    op.get_bind().exec_driver_sql("DROP TABLE document_provenance")
