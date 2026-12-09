"""Persist standalone drafts and share graph fact ownership across annotation sources."""

from alembic import op

revision = "021_annotation_workspace"
down_revision = "020_annotation_publication"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql(
        """CREATE TABLE annotation_workspace_drafts (
            id UUID PRIMARY KEY,
            name TEXT NOT NULL CHECK (btrim(name) <> ''),
            payload JSONB NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
            edited_by TEXT NOT NULL CHECK (edited_by <> ''),
            edited_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
        )"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE annotation_workspace_publications (
            annotation_id UUID PRIMARY KEY REFERENCES annotation_workspace_drafts,
            edited_at TIMESTAMPTZ NOT NULL,
            published_at TIMESTAMPTZ NOT NULL,
            published_by TEXT NOT NULL
        )"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE annotation_workspace_support (
            annotation_id UUID NOT NULL REFERENCES annotation_workspace_publications,
            fact_id TEXT NOT NULL REFERENCES annotation_graph_facts,
            PRIMARY KEY (annotation_id, fact_id)
        )"""
    )
    connection.exec_driver_sql(
        "CREATE INDEX annotation_workspace_support_fact_id ON annotation_workspace_support(fact_id)"
    )
    connection.exec_driver_sql(
        """CREATE VIEW annotation_fact_sources AS
               SELECT fact_id, drive_id, item_id, NULL::uuid AS standalone_id FROM annotation_graph_support
               UNION ALL
               SELECT fact_id, NULL::text, NULL::text, annotation_id FROM annotation_workspace_support"""
    )


def downgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql("DROP VIEW annotation_fact_sources")
    connection.exec_driver_sql("DROP TABLE annotation_workspace_support")
    connection.exec_driver_sql("DROP TABLE annotation_workspace_publications")
    connection.exec_driver_sql("DROP TABLE annotation_workspace_drafts")
