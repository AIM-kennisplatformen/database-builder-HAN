"""Keep document observations on their private discovery operations."""

from alembic import op

revision = "016_document_source_records"
down_revision = "015_document_file_history"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    for table in (
        "document_metadata_observations",
        "document_metadata_staging",
        "document_metadata_cursors",
        "document_metadata_runs",
        "document_ms_graph_sources",
    ):
        connection.exec_driver_sql(f"DROP TABLE {table}")
    connection.exec_driver_sql(
        "ALTER TABLE operation_runs DROP CONSTRAINT operation_runs_kind_check"
    )
    connection.exec_driver_sql(
        """ALTER TABLE operation_runs ADD CONSTRAINT operation_runs_kind_check
           CHECK (kind IN ('employee.sync', 'document.ingest', 'document.discovery',
                          'ubwfris.ib', 'ubwfris.rha'))"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE document_source_records (
             run_id UUID NOT NULL REFERENCES operation_runs(id) ON DELETE CASCADE,
             item_id TEXT NOT NULL, visible BOOLEAN NOT NULL,
             relative_path TEXT, name TEXT, mime_type TEXT, size_bytes BIGINT,
             content_version TEXT, source_url TEXT, sha1 TEXT, sha256 TEXT,
             quick_xor TEXT, document_metadata JSONB,
             PRIMARY KEY (run_id, item_id))"""
    )
    connection.exec_driver_sql(
        "CREATE INDEX document_source_records_item ON document_source_records (item_id, run_id)"
    )
    connection.exec_driver_sql(
        """CREATE UNIQUE INDEX document_discovery_one_active_run
           ON operation_runs (principal_id, (domain_ids->>'drive_id'))
           WHERE kind = 'document.discovery' AND status = 'running'"""
    )
    connection.exec_driver_sql(
        """CREATE INDEX document_discovery_principal_drive
           ON operation_runs (principal_id, (domain_ids->>'drive_id'), finished_at DESC, id DESC)
           WHERE kind = 'document.discovery' AND status = 'complete'"""
    )
    connection.exec_driver_sql(
        """CREATE INDEX document_discovery_drive
           ON operation_runs ((domain_ids->>'drive_id'), finished_at DESC, id DESC)
           WHERE kind = 'document.discovery' AND status = 'complete'"""
    )
    connection.exec_driver_sql(
        """CREATE INDEX document_discovery_parent ON operation_runs ((domain_ids->>'operation_id'))
           WHERE kind = 'document.discovery'"""
    )
    connection.exec_driver_sql(
        """CREATE VIEW document_current_discovery AS
           SELECT DISTINCT ON (principal_id, domain_ids->>'drive_id')
             principal_id, domain_ids->>'drive_id' AS drive_id,
             domain_ids->>'selection' AS selection, domain_ids->>'delta_link' AS delta_link,
             id AS published_run_id
           FROM operation_runs WHERE kind = 'document.discovery' AND status = 'complete'
           ORDER BY principal_id, domain_ids->>'drive_id', finished_at DESC, id DESC"""
    )
    connection.exec_driver_sql(
        """CREATE VIEW document_current_observations AS
           SELECT DISTINCT ON (run.principal_id, run.domain_ids->>'drive_id', source.item_id)
             run.principal_id, run.domain_ids->>'drive_id' AS drive_id, source.item_id,
             run.domain_ids->>'selection' AS selection, source.visible, run.id AS observed_run_id,
             source.relative_path, source.name, source.content_version
           FROM operation_runs AS run JOIN document_source_records AS source ON source.run_id = run.id
           WHERE run.kind = 'document.discovery' AND run.status = 'complete'
           ORDER BY run.principal_id, run.domain_ids->>'drive_id', source.item_id,
             run.finished_at DESC, run.id DESC"""
    )
    connection.exec_driver_sql(
        """CREATE VIEW document_current_sources AS
           SELECT DISTINCT ON (run.domain_ids->>'drive_id', source.item_id)
             run.domain_ids->>'drive_id' AS drive_id, source.item_id, source.name,
             source.mime_type, source.size_bytes, source.content_version, source.source_url,
             source.sha1, source.sha256, source.quick_xor, source.document_metadata
           FROM operation_runs AS run JOIN document_source_records AS source ON source.run_id = run.id
           WHERE run.kind = 'document.discovery' AND run.status = 'complete' AND source.visible
           ORDER BY run.domain_ids->>'drive_id', source.item_id, run.finished_at DESC, run.id DESC"""
    )


def downgrade() -> None:
    connection = op.get_bind()
    for view in (
        "document_current_sources",
        "document_current_observations",
        "document_current_discovery",
    ):
        connection.exec_driver_sql(f"DROP VIEW {view}")
    connection.exec_driver_sql("DROP TABLE document_source_records")
    for index in (
        "document_discovery_parent",
        "document_discovery_drive",
        "document_discovery_principal_drive",
        "document_discovery_one_active_run",
    ):
        connection.exec_driver_sql(f"DROP INDEX {index}")
    connection.exec_driver_sql(
        "DELETE FROM operation_runs WHERE kind = 'document.discovery'"
    )
    connection.exec_driver_sql(
        "ALTER TABLE operation_runs DROP CONSTRAINT operation_runs_kind_check"
    )
    connection.exec_driver_sql(
        """ALTER TABLE operation_runs ADD CONSTRAINT operation_runs_kind_check
           CHECK (kind IN ('employee.sync', 'document.ingest', 'ubwfris.ib', 'ubwfris.rha'))"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE document_ms_graph_sources (
             drive_id TEXT NOT NULL, item_id TEXT NOT NULL, name TEXT NOT NULL,
             mime_type TEXT, size_bytes BIGINT CHECK (size_bytes >= 0), content_version TEXT,
             source_url TEXT, sha1 TEXT, sha256 TEXT, quick_xor TEXT,
             document_metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
             created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
             PRIMARY KEY (drive_id, item_id))"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE document_metadata_runs (
             id UUID PRIMARY KEY, principal_id TEXT NOT NULL, drive_id TEXT NOT NULL,
             selection TEXT NOT NULL, status TEXT NOT NULL CHECK (status IN ('running', 'complete', 'failed', 'interrupted')),
             started_at TIMESTAMPTZ NOT NULL DEFAULT now(), finished_at TIMESTAMPTZ,
             operation_id UUID REFERENCES operation_runs(id))"""
    )
    connection.exec_driver_sql(
        "CREATE UNIQUE INDEX document_metadata_one_active_run ON document_metadata_runs (principal_id, drive_id) WHERE status = 'running'"
    )
    connection.exec_driver_sql(
        "CREATE INDEX document_metadata_runs_operation_id ON document_metadata_runs (operation_id) WHERE operation_id IS NOT NULL"
    )
    connection.exec_driver_sql(
        """CREATE TABLE document_metadata_cursors (
             principal_id TEXT NOT NULL, drive_id TEXT NOT NULL, selection TEXT NOT NULL,
             delta_link TEXT NOT NULL, published_run_id UUID NOT NULL REFERENCES document_metadata_runs(id),
             PRIMARY KEY (principal_id, drive_id))"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE document_metadata_staging (
             run_id UUID NOT NULL REFERENCES document_metadata_runs(id) ON DELETE CASCADE,
             item_id TEXT NOT NULL, visible BOOLEAN NOT NULL, relative_path TEXT,
             name TEXT, mime_type TEXT, size_bytes BIGINT, content_version TEXT,
             source_url TEXT, sha1 TEXT, sha256 TEXT, quick_xor TEXT, document_metadata JSONB,
             PRIMARY KEY (run_id, item_id))"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE document_metadata_observations (
             principal_id TEXT NOT NULL, drive_id TEXT NOT NULL, item_id TEXT NOT NULL,
             selection TEXT NOT NULL, visible BOOLEAN NOT NULL,
             observed_run_id UUID NOT NULL REFERENCES document_metadata_runs(id),
             observed_at TIMESTAMPTZ NOT NULL DEFAULT now(), relative_path TEXT,
             name TEXT, content_version TEXT, PRIMARY KEY (principal_id, drive_id, item_id))"""
    )
