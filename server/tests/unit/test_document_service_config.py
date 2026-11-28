from collections.abc import Callable
from typing import cast

import pytest

from config import Config


def _isolated_config() -> Config:
    create_config = cast(Callable[..., Config], Config)
    return create_config(_env_file=None)


def test_document_services_read_new_environment_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    values = {
        "INGESTION__MAX_TOKENS": "768",
        "OPENAI__HOST": "https://embeddings.example/v1",
        "OPENAI__API_KEY": "openai-key",
        "OPENAI__EMBEDDING_MODEL": "example-embedding-model",
        "OPENAI__EMBEDDING_DIMENSION": "1536",
        "TYPEDB__HOST": "typedb.internal",
        "TYPEDB__PORT_RPC": "1730",
        "TYPEDB__PORT_HTTP": "8001",
        "TYPEDB__TLS_ENABLED": "true",
        "TYPEDB__USERNAME": "typedb-user",
        "TYPEDB__PASSWORD": "typedb-password",
        "TYPEDB__DATABASE": "documents",
        "QDRANT__HOST": "qdrant.internal",
        "QDRANT__PORT_RPC": "6335",
        "QDRANT__PORT_HTTP": "6336",
        "QDRANT__API_KEY": "qdrant-key",
        "QDRANT__COLLECTION": "documents_v2",
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)

    settings = _isolated_config()

    assert settings.ingestion.max_tokens == 768
    assert settings.openai.host == "https://embeddings.example/v1"
    assert settings.openai.api_key == "openai-key"
    assert settings.openai.embedding_model == "example-embedding-model"
    assert settings.openai.embedding_dimension == 1536
    assert settings.typedb.host == "typedb.internal"
    assert settings.typedb.port_rpc == 1730
    assert settings.typedb.port_http == 8001
    assert settings.typedb.tls_enabled is True
    assert settings.typedb.username == "typedb-user"
    assert settings.typedb.password == "typedb-password"
    assert settings.typedb.database == "documents"
    assert settings.qdrant.host == "qdrant.internal"
    assert settings.qdrant.port_rpc == 6335
    assert settings.qdrant.port_http == 6336
    assert settings.qdrant.api_key == "qdrant-key"
    assert settings.qdrant.collection == "documents_v2"


def test_legacy_document_ingestion_environment_names_are_ignored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOCUMENT_INGESTION__MAX_TOKENS", "999")
    monkeypatch.setenv("DOCUMENT_INGESTION__NEBIUS_API_KEY", "legacy-key")

    settings = _isolated_config()

    assert settings.ingestion.max_tokens == 512
    assert settings.openai.api_key == ""


def test_default_embedding_model_is_nebius_model() -> None:
    settings = _isolated_config()

    assert settings.openai.embedding_model == "Qwen/Qwen3-Embedding-8B"
