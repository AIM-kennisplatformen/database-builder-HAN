"""Persist editor annotations independently of graph publication."""

from alembic import op

revision = "019_annotations"
down_revision = "018_document_chunk_count"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql(
        """CREATE TABLE annotation_team_defaults (
               group_id TEXT PRIMARY KEY CHECK (group_id <> ''),
               payload JSONB NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
               edited_by TEXT NOT NULL CHECK (edited_by <> ''),
               edited_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
           )"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE annotation_drive_items (
               drive_id TEXT NOT NULL CHECK (drive_id <> ''),
               item_id TEXT NOT NULL CHECK (item_id <> ''),
               payload JSONB NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
               edited_by TEXT NOT NULL CHECK (edited_by <> ''),
               edited_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
               PRIMARY KEY (drive_id, item_id)
           )"""
    )


def downgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql("DROP TABLE annotation_drive_items")
    connection.exec_driver_sql("DROP TABLE annotation_team_defaults")
