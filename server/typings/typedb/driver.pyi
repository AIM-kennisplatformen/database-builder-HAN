from contextlib import AbstractContextManager
from enum import Enum
from typing import Protocol

class Credentials:
    def __init__(self, username: str, password: str) -> None: ...

class DriverTlsConfig:
    @staticmethod
    def disabled() -> DriverTlsConfig: ...
    @staticmethod
    def enabled_with_native_root_ca() -> DriverTlsConfig: ...

class DriverOptions:
    def __init__(
        self,
        tls_config: DriverTlsConfig,
        *,
        primary_failover_retries: int | None = ...,
        request_timeout_millis: int | None = ...,
    ) -> None: ...

class TransactionType(Enum):
    READ = 0
    WRITE = 1
    SCHEMA = 2

class QueryAnswer(Protocol):
    def resolve(self) -> object: ...

class Transaction(AbstractContextManager[Transaction]):
    def query(
        self,
        query: str,
        options: object | None = ...,
        given_rows: list[dict[str, object]] | None = ...,
    ) -> QueryAnswer: ...
    def commit(self) -> None: ...

class DatabaseManager(Protocol):
    def contains(self, database_name: str) -> bool: ...
    def create(self, database_name: str) -> None: ...

class Driver(AbstractContextManager[Driver]):
    @property
    def databases(self) -> DatabaseManager: ...
    def transaction(
        self, database_name: str, transaction_type: TransactionType
    ) -> Transaction: ...
    def close(self) -> None: ...

class TypeDB:
    @staticmethod
    def driver(
        addresses: str, credentials: Credentials, driver_options: DriverOptions
    ) -> Driver: ...
