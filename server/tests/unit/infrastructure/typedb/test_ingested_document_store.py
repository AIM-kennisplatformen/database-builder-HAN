from unittest.mock import Mock

import pytest

from config import config
from domain.models.documents.content_preparation import IngestedDocument
from infrastructure.typedb.ingested_document_store import TypeDbIngestedDocumentStore


@pytest.mark.anyio
async def test_mark_ingested_binds_identity_and_content_as_rows_before_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = Mock()
    driver.databases.contains.return_value = True
    transaction = Mock()
    transaction_context = Mock()
    transaction_context.__enter__ = Mock(return_value=transaction)
    transaction_context.__exit__ = Mock(return_value=False)
    driver.transaction.return_value = transaction_context
    transaction.query.return_value.resolve.return_value = None
    monkeypatch.setattr(
        "infrastructure.typedb.ingested_document_store.TypeDB.driver",
        Mock(return_value=driver),
    )
    monkeypatch.setattr(config.typedb, "username", "typedb-user")
    monkeypatch.setattr(config.typedb, "password", "typedb-password")
    store = TypeDbIngestedDocumentStore()
    document = IngestedDocument(
        drive_id='drive"; match $x isa person;',
        item_id="item-17",
        title='Quarterly "review"; delete $document;',
        generation_id="generation-21",
        chunks=(),
    )

    await store.mark_ingested(document)

    assert transaction.query.call_count == 3
    schema_query, identity_query, update_query = transaction.query.call_args_list
    assert "define" in schema_query.args[0]
    assert identity_query.kwargs["given_rows"] == [
        {"identity": '["drive\\"; match $x isa person;","item-17"]'}
    ]
    assert update_query.kwargs["given_rows"] == [
        {
            "identity": '["drive\\"; match $x isa person;","item-17"]',
            "drive": 'drive"; match $x isa person;',
            "item": "item-17",
            "title": 'Quarterly "review"; delete $document;',
            "generation": "generation-21",
        }
    ]
    assert "Quarterly" not in update_query.args[0]
    assert "generation-21" not in update_query.args[0]
    assert transaction.commit.call_count == 2
    assert transaction_context.__exit__.call_count == 2


def test_driver_uses_typedb_host_and_rpc_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_driver = Mock()
    driver = Mock()
    driver.databases.contains.return_value = True
    schema_transaction = Mock()
    schema_context = Mock()
    schema_context.__enter__ = Mock(return_value=schema_transaction)
    schema_context.__exit__ = Mock(return_value=False)
    schema_transaction.query.return_value.resolve.return_value = None
    driver.transaction.return_value = schema_context
    create_driver.return_value = driver
    monkeypatch.setattr(config.typedb, "host", "typedb.example")
    monkeypatch.setattr(config.typedb, "port_rpc", 1730)
    monkeypatch.setattr(config.typedb, "username", "typedb-user")
    monkeypatch.setattr(config.typedb, "password", "typedb-password")
    monkeypatch.setattr(
        "infrastructure.typedb.ingested_document_store.TypeDB.driver", create_driver
    )

    TypeDbIngestedDocumentStore()

    assert create_driver.call_args.args[0] == "typedb.example:1730"
    driver.databases.contains.assert_called_once_with(config.typedb.database)
    schema_transaction.query.assert_called_once()
