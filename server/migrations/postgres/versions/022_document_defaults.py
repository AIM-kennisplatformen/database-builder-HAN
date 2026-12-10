"""Persist defaults for documents under a SharePoint folder."""

from alembic import op

revision = "022_document_defaults"
down_revision = "021_annotation_workspace"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        """CREATE TABLE annotation_document_defaults (
               drive_id TEXT NOT NULL CHECK (drive_id <> ''),
               folder_id TEXT NOT NULL CHECK (folder_id <> ''),
               payload JSONB NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
               edited_by TEXT NOT NULL CHECK (edited_by <> ''),
               edited_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
               PRIMARY KEY (drive_id, folder_id)
           )"""
    )


def downgrade() -> None:
    op.get_bind().exec_driver_sql("DROP TABLE annotation_document_defaults")
