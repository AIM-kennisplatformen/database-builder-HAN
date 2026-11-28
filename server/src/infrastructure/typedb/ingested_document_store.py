"""TypeDB adapter for active ingested document identity and generation."""

import json
from collections.abc import Mapping, Sequence
from typing import Protocol, cast, override

from typedb.driver import (  # pyright: ignore[reportMissingTypeStubs]
    Credentials,
    Driver,
    DriverOptions,
    DriverTlsConfig,
    TransactionType,
    TypeDB,
)

from config import config
from domain.models.documents.content_preparation import IngestedDocument
from domain.ports.documents.document_vector_store import IngestedDocumentStore


class _TypeDbQuery(Protocol):
    def resolve(self) -> object: ...


class _TypeDbTransaction(Protocol):
    def query(
        self, query: str, *, given_rows: Sequence[Mapping[str, str]] | None = None
    ) -> _TypeDbQuery: ...

    def commit(self) -> None: ...


class _TypeDbTransactionContext(Protocol):
    def __enter__(self) -> _TypeDbTransaction: ...

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> object: ...


_SCHEMA = """
define
attribute source-file-identity, value string;
attribute source-file-drive-id, value string;
attribute source-file-item-id, value string;
attribute source-file-title, value string;
attribute source-file-active-generation, value string;
entity source-file-ingestion,
  owns source-file-identity @key,
  owns source-file-drive-id,
  owns source-file-item-id,
  owns source-file-title,
  owns source-file-active-generation;
"""


class TypeDbIngestedDocumentStore(IngestedDocumentStore):
    """Create/update TypeDB document identity after a Qdrant generation is ready."""

    def __init__(self) -> None:
        settings = config.typedb
        if not settings.username or not settings.password:
            raise RuntimeError(
                "TypeDB username and password settings are required; set "
                + "TYPEDB__USERNAME and TYPEDB__PASSWORD"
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
        self._driver: Driver = driver
        try:
            database = settings.database
            if not driver.databases.contains(database):
                driver.databases.create(database)
            transaction_context = cast(
                _TypeDbTransactionContext,
                cast(object, driver.transaction(database, TransactionType.SCHEMA)),
            )
            with transaction_context as transaction:
                _ = transaction.query(_SCHEMA).resolve()
                transaction.commit()
        except Exception:
            driver.close()
            raise

    @override
    async def mark_ingested(self, document: IngestedDocument) -> None:
        driver = self._driver
        identity = json.dumps(
            [document.drive_id, document.item_id],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        identity_rows = [{"identity": identity}]
        transaction_context = cast(
            _TypeDbTransactionContext,
            cast(
                object,
                driver.transaction(config.typedb.database, TransactionType.WRITE),
            ),
        )
        with transaction_context as transaction:
            _ = transaction.query(
                """given $identity: string;
                put $document isa source-file-ingestion,
                  has source-file-identity == $identity;""",
                given_rows=identity_rows,
            ).resolve()
            _ = transaction.query(
                """given
                  $identity: string,
                  $drive: string,
                  $item: string,
                  $title: string,
                  $generation: string;
                match $document isa source-file-ingestion,
                  has source-file-identity == $identity;
                update $document has source-file-drive-id == $drive,
                  has source-file-item-id == $item,
                  has source-file-title == $title,
                  has source-file-active-generation == $generation;""",
                given_rows=[
                    {
                        "identity": identity,
                        "drive": document.drive_id,
                        "item": document.item_id,
                        "title": document.title,
                        "generation": document.generation_id,
                    }
                ],
            ).resolve()
            transaction.commit()

    @override
    def close(self) -> None:
        self._driver.close()
