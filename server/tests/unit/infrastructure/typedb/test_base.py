from unittest.mock import Mock

import pytest
from typedb.driver import TransactionType

from config import config
from infrastructure.typedb.base import TypeDbBase


def test_base_connects_and_creates_database_when_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = Mock()
    driver.databases.contains.return_value = False
    create_driver = Mock(return_value=driver)
    monkeypatch.setattr("infrastructure.typedb.base.TypeDB.driver", create_driver)
    monkeypatch.setattr(config.typedb, "host", "typedb.example")
    monkeypatch.setattr(config.typedb, "port_rpc", 1730)
    monkeypatch.setattr(config.typedb, "database", "documents")
    monkeypatch.setattr(config.typedb, "username", "typedb-user")
    monkeypatch.setattr(config.typedb, "password", "typedb-password")

    base = TypeDbBase()

    assert create_driver.call_args.args[0] == "typedb.example:1730"
    driver.databases.contains.assert_called_once_with("documents")
    driver.databases.create.assert_called_once_with("documents")
    base.close()
    driver.close.assert_called_once_with()


def test_transaction_yields_sdk_transaction_and_closes_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = Mock()
    driver.databases.contains.return_value = True
    transaction = Mock()
    context = Mock()
    context.__enter__ = Mock(return_value=transaction)
    context.__exit__ = Mock(return_value=False)
    driver.transaction.return_value = context
    monkeypatch.setattr(
        "infrastructure.typedb.base.TypeDB.driver", Mock(return_value=driver)
    )
    monkeypatch.setattr(config.typedb, "username", "typedb-user")
    monkeypatch.setattr(config.typedb, "password", "typedb-password")
    base = TypeDbBase()

    with base.transaction(TransactionType.WRITE) as yielded:
        assert yielded is transaction

    driver.transaction.assert_called_once_with(
        config.typedb.database, TransactionType.WRITE
    )
    context.__exit__.assert_called_once_with(None, None, None)


def test_base_closes_driver_when_database_initialization_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = Mock()
    driver.databases.contains.side_effect = RuntimeError("database unavailable")
    monkeypatch.setattr(
        "infrastructure.typedb.base.TypeDB.driver", Mock(return_value=driver)
    )
    monkeypatch.setattr(config.typedb, "username", "typedb-user")
    monkeypatch.setattr(config.typedb, "password", "typedb-password")

    with pytest.raises(RuntimeError, match="database unavailable"):
        TypeDbBase()

    driver.close.assert_called_once_with()
