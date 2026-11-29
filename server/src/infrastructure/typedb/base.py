"""Shared TypeDB driver, database, and transaction lifecycle."""

from collections.abc import Generator
from contextlib import contextmanager
from typing import cast

from typedb.driver import (
    Credentials,
    Driver,
    DriverOptions,
    DriverTlsConfig,
    Transaction,
    TransactionType,
    TypeDB,
)

from config import config


class TypeDbBase:
    """Own the configured TypeDB driver and database connection lifecycle."""

    def __init__(self) -> None:
        settings = config.typedb
        if not settings.username or not settings.password:
            raise RuntimeError(
                "TypeDB username and password settings are required; set TYPEDB__USERNAME and TYPEDB__PASSWORD"
            )
        tls = (
            DriverTlsConfig.enabled_with_native_root_ca()
            if settings.tls_enabled
            else DriverTlsConfig.disabled()
        )
        driver = TypeDB.driver(
            f"{settings.host}:{settings.port_rpc}",
            Credentials(settings.username, settings.password),
            DriverOptions(tls),
        )
        self._driver: Driver | None = driver
        self._database: str = settings.database
        try:
            if not driver.databases.contains(self._database):
                driver.databases.create(self._database)
        except BaseException:
            driver.close()
            self._driver = None
            raise

    @contextmanager
    def transaction(self, transaction_type: TransactionType) -> Generator[Transaction]:
        """Open a transaction against the configured database."""
        driver = self._driver
        if driver is None:
            raise RuntimeError("TypeDB driver is closed")
        with driver.transaction(self._database, transaction_type) as transaction:
            yield cast(Transaction, cast(object, transaction))

    def close(self) -> None:
        """Close the owned TypeDB driver."""
        driver = self._driver
        if driver is not None:
            driver.close()
            self._driver = None
