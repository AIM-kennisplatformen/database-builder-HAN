"""Persist group and file project link decisions."""

from alembic import op

revision = "023_annotation_project_links"
down_revision = "022_document_defaults"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        """CREATE TABLE annotation_project_links (
               group_id TEXT NOT NULL CHECK (group_id <> ''),
               drive_id TEXT CHECK (drive_id <> ''),
               item_id TEXT CHECK (item_id <> ''),
               project_id TEXT CHECK (project_id <> ''),
               edited_by TEXT NOT NULL CHECK (edited_by <> ''),
               edited_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
               UNIQUE NULLS NOT DISTINCT (group_id, drive_id, item_id),
               CHECK ((drive_id IS NULL) = (item_id IS NULL)),
               CHECK (drive_id IS NOT NULL OR project_id IS NOT NULL)
           )"""
    )


def downgrade() -> None:
    op.get_bind().exec_driver_sql("DROP TABLE annotation_project_links")
