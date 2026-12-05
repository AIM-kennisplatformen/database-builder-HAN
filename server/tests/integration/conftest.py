import pytest
from integration.fixtures.application import (
    anonymous_graph_client,
    api_client,
    vcr_config,
)
from integration.fixtures.cassettes import vcr_cassette_dir
from integration.fixtures.document_ingestion import (
    document_ingestion_http,
    document_tokenizer_cache,
    ingested_document_store,
    offline_document_tokenizer,
    orphan_document_operation,
    pause_embedding_request,
    qdrant_base,
)
from integration.fixtures.stores import (
    migrate_postgres,
    postgres,
    postgres_conninfo,
    postgres_pool,
    reset_postgres,
    reset_qdrant,
    reset_typedb,
    verify_test_database,
)

__all__ = [
    "anonymous_graph_client",
    "api_client",
    "document_ingestion_http",
    "document_tokenizer_cache",
    "ingested_document_store",
    "migrate_postgres",
    "offline_document_tokenizer",
    "orphan_document_operation",
    "pause_embedding_request",
    "postgres",
    "postgres_conninfo",
    "postgres_pool",
    "qdrant_base",
    "reset_postgres",
    "reset_qdrant",
    "reset_typedb",
    "vcr_cassette_dir",
    "vcr_config",
    "verify_test_database",
]


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "orphan_document_operation: seed an orphan before application startup",
    )
