"""Keep accepted workbook rows and their resolved graph identities together."""

from alembic import op

revision = "014_workbook_resolution"
down_revision = "013_graph_provenance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    for row_type in ("ib", "rha"):
        connection.exec_driver_sql(
            f"ALTER TABLE ubwfris_{row_type}_rows ADD COLUMN resolution JSONB"
        )
        connection.exec_driver_sql(f"DROP TABLE ubwfris_{row_type}_rows_staging")
    connection.exec_driver_sql("DROP TABLE graph_publication_intents")
    connection.exec_driver_sql(
        """ALTER TABLE ubwfris_snapshots ADD COLUMN pending_graph_profiles JSONB,
           ADD COLUMN graph_publication_id TEXT"""
    )
    connection.exec_driver_sql(
        """CREATE VIEW workbook_fact_support AS
           SELECT 'ubwfris.ib'::TEXT AS source_type, source.snapshot_id AS source_id,
                  source.row_number, fact->>'type' AS fact_type, fact->>'id' AS fact_id,
                  snapshot.status AS snapshot_status
           FROM ubwfris_ib_rows AS source
           JOIN ubwfris_snapshots AS snapshot ON snapshot.id = source.snapshot_id
             AND snapshot.row_type = 'ib'
           CROSS JOIN LATERAL jsonb_array_elements(source.resolution->'facts') AS fact
           UNION ALL
           SELECT 'ubwfris.rha'::TEXT, source.snapshot_id, source.row_number,
                  fact->>'type', fact->>'id', snapshot.status
           FROM ubwfris_rha_rows AS source
           JOIN ubwfris_snapshots AS snapshot ON snapshot.id = source.snapshot_id
             AND snapshot.row_type = 'rha'
           CROSS JOIN LATERAL jsonb_array_elements(source.resolution->'facts') AS fact"""
    )


def downgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql("DROP VIEW workbook_fact_support")
    connection.exec_driver_sql(
        "ALTER TABLE ubwfris_snapshots DROP COLUMN pending_graph_profiles, DROP COLUMN graph_publication_id"
    )
    for row_type in ("ib", "rha"):
        connection.exec_driver_sql(
            f"ALTER TABLE ubwfris_{row_type}_rows DROP COLUMN resolution"
        )
        connection.exec_driver_sql(
            f"""CREATE TABLE ubwfris_{row_type}_rows_staging (
                 LIKE ubwfris_{row_type}_rows INCLUDING DEFAULTS
                   INCLUDING CONSTRAINTS INCLUDING INDEXES)"""
        )
        connection.exec_driver_sql(
            f"""ALTER TABLE ubwfris_{row_type}_rows_staging
               ADD FOREIGN KEY (snapshot_id, row_type)
               REFERENCES ubwfris_snapshots (id, row_type)"""
        )
    connection.exec_driver_sql(
        """CREATE TABLE graph_publication_intents (
             source_type TEXT NOT NULL, source_id TEXT NOT NULL,
             records JSONB NOT NULL, PRIMARY KEY (source_type, source_id))"""
    )
