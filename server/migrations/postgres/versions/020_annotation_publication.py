"""Track published file annotation provenance and interrupted publication."""

from alembic import op

revision = "020_annotation_publication"
down_revision = "019_annotations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql(
        """CREATE TABLE annotation_publications (
            drive_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            edited_at TIMESTAMPTZ NOT NULL,
            published_at TIMESTAMPTZ NOT NULL,
            published_by TEXT NOT NULL,
            PRIMARY KEY (drive_id, item_id),
            FOREIGN KEY (drive_id, item_id) REFERENCES annotation_drive_items
        )"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE annotation_graph_facts (
            fact_id TEXT PRIMARY KEY,
            fact JSONB NOT NULL,
            created_by_annotation BOOLEAN NOT NULL
        )"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE annotation_graph_support (
            drive_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            fact_id TEXT NOT NULL REFERENCES annotation_graph_facts,
            PRIMARY KEY (drive_id, item_id, fact_id),
            FOREIGN KEY (drive_id, item_id) REFERENCES annotation_publications
        )"""
    )
    connection.exec_driver_sql(
        "CREATE INDEX annotation_graph_support_fact_id ON annotation_graph_support(fact_id)"
    )
    connection.exec_driver_sql(
        """CREATE TABLE annotation_publication_pending (
            id BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (id),
            intent JSONB NOT NULL
        )"""
    )


def downgrade() -> None:
    connection = op.get_bind()
    for table in (
        "annotation_publication_pending",
        "annotation_graph_support",
        "annotation_graph_facts",
        "annotation_publications",
    ):
        connection.exec_driver_sql(f"DROP TABLE {table}")
